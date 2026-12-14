# Operator runbook · 管理员操作步骤

[中文教程](../README_zh.md) · [English guide](../README.md) · [实测记录 / Evidence](../validation.md)

## Install and deploy · 安装与分步部署

Use the prerequisites and exports in the main guide. Choose **either** the complete Make run **or** the split run below. Use two dedicated Cube nodes and a fresh namespace. This adapter can execute commands in Pods and the node helpers access the AWV CSI socket. Restrict administrative access. Require NetworkPolicy enforcement and keep the Manager private.

按主教程设置上下文、命名空间和两个节点名。下面的分步命令与主教程全量运行二选一。适配服务可在 Pod 中执行命令，节点组件可访问 CSI socket。只在受控集群运行，确认网络策略生效，不对业务开放 Manager。

```bash
# From the repository root, once per fresh environment
make example-setup EXAMPLE=openkruise-agents-on-agc
cd examples/openkruise-agents-on-agc
export DEMO_STATE="${DEMO_STATE:-$PWD/.local/$NAMESPACE}"
bash dynamic-awv/lab.sh deploy
kubectl -n "$NAMESPACE" get sandboxset,pods,pvc,svc -o wide
```

The script seeds two new PVCs, removes the seed Pods and waits for remote readiness before starting the pool. Confirm two Ready warm Pods on the source node. Keep the state directory private. The adapter holds only the key hashes and workspace assignments. Deliver each developer's own key through a secret store.

脚本新建并预写两个测试 PVC，释放准备数据的 Pod，等待卷完成远端提交后再创建预热池。确认源节点已有两个 Ready 副本。管理密钥在 `admin-key`，业务密钥在 `keys.json`，只将对应的业务密钥私下交给使用方。适配服务加载 `owners.json` 中的摘要和归属。

## Verify · 验证

For a repeatable acceptance test, use the fresh pool before manual claims. This moves idle stock in **this test pool** to the target. Keep both nodes and both helper Pods available until readback finishes.

自动验收时不要先手动领取。验证器会调整本测试池的空闲副本位置，直到回读结束都需要两个节点及其挂载组件。查看 SDK 和适配服务的事件顺序，并再次校验回读结果。

```bash
bash dynamic-awv/lab.sh verify
jq -r '.event' "$DEMO_STATE/sdk.jsonl"
jq -r '.event' "$DEMO_STATE/adapter.jsonl"
python3 dynamic-awv/audit.py "$DEMO_STATE"
```

For a manual client after deployment, run each forward in its own terminal with the same namespace. For Agent A, set the API and sandbox URLs below, template `awv-pool`, PVC `awv-a` and its matching business key. Use the [client snippet](README.md). Stop the writers and call `kill()` before ending the forwards.

手动体验时，在两个终端分别转发端口，设置同一命名空间。A 使用模板 `awv-pool`、PVC `awv-a` 和对应业务 Key，按[客户端示例](README_zh.md)运行。完成写入并正常释放沙箱后再关闭转发。

```bash
kubectl -n "$NAMESPACE" port-forward --address 127.0.0.1 svc/awv-e2b 38281:8081
kubectl -n "$NAMESPACE" port-forward --address 127.0.0.1 svc/sandbox-gateway 37788:7788
# Client terminal
export E2B_API_URL=http://127.0.0.1:38281 E2B_SANDBOX_URL=http://127.0.0.1:37788
export E2B_TEMPLATE=awv-pool E2B_WORKSPACE_PVC=awv-a
```

## Cleanup

Stop new claims, let writers exit and release both sandboxes through the adapter. Check that no seed or readback Pod still uses the disks. Run the checks below in Bash. On error **stop** and inspect the Pod UID, Guest mount, CSI logs, lease and PV placement. Keep the adapter, node helpers and PVCs available for recovery. Never clear a lease or force an unmount to make the test pass.

阻止新领取，等写入退出，通过适配服务释放所有沙箱。确认准备和回读 Pod 已退出。以下检查失败就停止清理，保留适配服务、挂载组件、PVC 和登记信息，核对原 Pod、Guest 挂载及 CSI 日志。不要强制解挂或抹掉写入登记。

```bash
set -euo pipefail
test "$KUBE_CONTEXT" = "$(kubectl config current-context)"
k=(kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE")
"${k[@]}" get pods,pvc
"${k[@]}" logs awv-e2b | tail -20
for pvc in awv-a awv-b; do
  "${k[@]}" get pvc "$pvc" -o json | jq -e '.metadata.annotations["validation.agc.tencent.com/awv-lease"] == null'
  pv=$("${k[@]}" get pvc "$pvc" -o jsonpath='{.spec.volumeName}')
  "${k[@]}" get pv "$pv" -o json | jq -e '.metadata.annotations |
    .["agent-workspace.tke.cloud.tencent.com/placement-phase"]=="RemoteReady" and
    ((.["agent-workspace.tke.cloud.tencent.com/placement-owner-node"] // "")=="")'
  "${k[@]}" get pv "$pv" -o custom-columns=NAME:.metadata.name,RECLAIM:.spec.persistentVolumeReclaimPolicy
done
```

Once all checks pass and only idle replicas remain, remove lab compute and adapter permissions. These commands **retain the PVCs**.

全部检查通过且池中只剩空闲副本后，回收计算和授权。以下操作保留两块盘。

```bash
"${k[@]}" delete sandboxset awv-pool --cascade=foreground --wait
"${k[@]}" delete pod awv-e2b awv-node-source awv-node-target --wait
"${k[@]}" delete clusterrolebinding,clusterrole "$NAMESPACE-awv-e2b"
"${k[@]}" delete service,configmap,rolebinding,role,serviceaccount awv-e2b
```

For a disposable lab only, review [control plane cleanup](../deploy/README.md). Deleting `awv-a` or `awv-b` can delete the corresponding data. 保留原 PVC、绑定的 PV、命名空间和业务映射。仅在确认测试数据可弃用后按[公共组件清理](../deploy/README.md)操作。
