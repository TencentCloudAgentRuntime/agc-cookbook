# Operator runbook · 管理员操作步骤

Use a dedicated AGC test cluster without OpenKruise Agents already installed. Choose one Ready AMD64 Cube node with AWV CSI active. Run commands from this directory with Bash, kubectl, Helm, jq, Python, uv, and Go 1.23 or newer. Keep the local state directory private.

使用尚未安装 OpenKruise Agents 的独立验证集群，选择一个 AWV CSI 已就绪的 AMD64 Cube 节点。在本目录执行命令。集群权限需要覆盖 Chart 安装、测试命名空间、PV、节点日志与管理 Pod 的 exec。

## 1. Install and seed · 安装并准备测试盘

```bash
export KUBE_CONTEXT="$(kubectl config current-context)"
export AWV_NAMESPACE=agc-openkruise-dynamic-awv
kubectl --context "$KUBE_CONTEXT" get nodes -L kubernetes.io/hostname,kubernetes.io/arch,agc.cloud.tencent.com/cube-ready
export AWV_NODE='<hostname label of the chosen node>'
export AWV_STORAGE_CLASS=awv-btrfs

umask 077
state="$PWD/.local/$AWV_NAMESPACE"
mkdir -p "$state"
k() { kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE" "$@"; }
test "$(kubectl config current-context)" = "$KUBE_CONTEXT"
sh ../prepare.sh "$state"
sh ../install.sh "$AWV_NAMESPACE" "$state"

python3 resources.py seed | k apply -f -
k wait --for=condition=Ready pod/seed-a pod/seed-b --timeout=180s
k get pods seed-a seed-b -o custom-columns=NAME:.metadata.name,UID:.metadata.uid,NODE:.spec.nodeName
k get pvc awv-a awv-b
k delete pod seed-a seed-b --wait
```

Record both Pod UIDs and bound PV names before deletion. Wait for each matching CSI `node_unpublish_done` and PV `RemoteReady` before handing the volumes to the warm pool. The CSI DaemonSet is `agent-workspace-volume-csi-node` in `kube-system`. Use the instance on the selected node. 检查两个旧 Pod 的 UID 与卷标识均匹配解挂日志，并确认 PV 回到 `RemoteReady`。

```bash
for disk in awv-a awv-b; do
    pv="$(k get pvc "$disk" -o jsonpath='{.spec.volumeName}')"
    kubectl --context "$KUBE_CONTEXT" get pv "$pv" -o json |
      jq -e '.metadata.annotations["agent-workspace.tke.cloud.tencent.com/placement-phase"] == "RemoteReady"'
done
```

## 2. Prepare the warm pool and adapter · 启动预热池和适配服务

```bash
bash configure-runtime.sh
python3 resources.py pool | k apply -f -
k wait --for=condition=Ready pod/awv-node-operator --timeout=180s
k get sandboxset awv-pool
(cd csi-probe && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -o "$state/awv-csi" .)
k exec -i awv-node-operator -- sh -ec 'cat >/tmp/awv-csi; chmod 700 /tmp/awv-csi' < "$state/awv-csi"
```

Wait until the pool reports two available replicas. Forward the Manager API temporarily in another terminal, using the same context and namespace. 等两个预热副本均可用，再为两个测试业务创建独立 Key。

```bash
kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE" port-forward svc/sandbox-manager 18280:8080
```

```bash
python3 create_validation_keys.py "$state"
python3 deploy_gateway.py "$state/owners.json" | k apply -f -
k wait --for=jsonpath='{.status.phase}'=Running pod/awv-e2b --timeout=180s

version=v1.34.1
url="https://dl.k8s.io/release/$version/bin/linux/amd64/kubectl"
curl -fsSL "$url" -o "$state/kubectl-linux-amd64"
curl -fsSL "$url.sha256" -o "$state/kubectl.sha256"
python3 - "$state" <<'PY'
import hashlib
from pathlib import Path
import sys

state = Path(sys.argv[1])
actual = hashlib.sha256((state / "kubectl-linux-amd64").read_bytes()).hexdigest()
assert actual == (state / "kubectl.sha256").read_text().strip()
PY
k exec -i awv-e2b -- sh -ec 'cat >/tmp/kubectl; chmod 700 /tmp/kubectl' < "$state/kubectl-linux-amd64"
k wait --for=condition=Ready pod/awv-e2b --timeout=120s
k apply -f manager-network-policy.yaml
```

Stop the Manager port-forward. The adapter exposes the supported lifecycle routes. The Gateway serves the commands and files. 管理员将适配服务地址和 Gateway 地址分别交给业务方，业务 Key 只对应本 Agent 的一块测试卷。

## 3. Run the SDK verifier · 运行原版 SDK 验证

Run these forwards in separate terminals. Keep them running while executing the verifier. 两个端口分别用于生命周期和数据访问。

```bash
kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE" port-forward svc/awv-e2b 28281:8081
kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE" port-forward svc/sandbox-gateway 17788:7788
```

```bash
uv venv --python 3.12 "$state/venv"
uv pip install --system-certs --python "$state/venv/bin/python" -r ../requirements-sdk.txt
AWV_KEYS="$state/keys.json" AWV_API=http://127.0.0.1:28281 \
  "$state/venv/bin/python" verify.py | tee "$state/sdk-verification.jsonl"
k logs awv-e2b > "$state/adapter.jsonl"
```

Check both ready Pod identities before and after claim. Match the adapter's `node_publish` and `delivered` events, then compare B's write timestamps with A's `guest_unmount` and `remote_ready` events. Use synchronized clocks for the host and the test node. 核对两个原预热 Pod 的标识，确认各自先挂载、后交付，并用时间戳确认 A 解挂期间 B 仍持续写盘。

After explicit SDK release and matching CSI `node_unpublish_done` events, wait for both PVs to be `RemoteReady`, then use ordinary PVC mounts for readback. 对照验证器输出的摘要核对原盘数据和隔离结果。

```bash
python3 resources.py readback a b | k apply -f -
k wait --for=condition=Ready pod/readback-a pod/readback-b --timeout=180s
k exec readback-a -- sh -ec 'test ! -e /workspace/b-write; sha256sum /workspace/a-write'
k exec readback-b -- sh -ec 'test ! -e /workspace/a-write; sha256sum /workspace/b-write; wc -l /workspace/b-progress'
k delete pod readback-a readback-b --wait
```

## 4. Clean up · 清理

Before removal, verify all writers have exited, both volumes have returned to `RemoteReady`, and neither PVC has a `validation.agc.tencent.com/awv-lease` annotation. If a claim or release fails, inspect the adapter and AWV CSI logs and resolve the held mount and reservation before reclaiming the workspace. 先确认正常解挂和持久化。失败时保留写入登记，排查后再回收。

```bash
k delete sandboxset awv-pool --cascade=foreground
k delete pod awv-e2b awv-node-operator --wait
kubectl --context "$KUBE_CONTEXT" delete clusterrolebinding,clusterrole "$AWV_NAMESPACE-awv-e2b"
helm --kube-context "$KUBE_CONTEXT" uninstall agents-sandbox-manager -n "$AWV_NAMESPACE" --wait
helm --kube-context "$KUBE_CONTEXT" uninstall agents-sandbox-controller -n "$AWV_NAMESPACE" --wait
k get pods
kubectl --context "$KUBE_CONTEXT" delete namespace "$AWV_NAMESPACE"
```

Deleting this namespace deletes the two test PVCs and credential Secrets. Follow the [parent example's cleanup notes](../README.md#clean-up) for the retained CRDs and remove local test credentials. 删除命名空间会删除测试卷声明和凭据。按[主示例清理说明](../README_zh.md#清理)处理保留的 CRD 和本地测试凭据。
