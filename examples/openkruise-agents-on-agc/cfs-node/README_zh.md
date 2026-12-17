# 原版 E2B SDK 直连 Manager，领取预热 Cube 时选择 CFS 子目录

[English](README.md) · [返回 OpenKruise Agents](../README_zh.md) · [OpenKruise 按需挂载](https://openkruise.io/zh/kruiseagents/user-manuals/ondemand-volume-mount)

**同一个 SandboxSet 中的两个 Agent 共用一个动态供给的 RWX 卷。** 管理员创建一个 PVC，CFS CSI 自动供给存储，Kubernetes 将 PVC 绑定到生成的 PV。业务后端用原版 E2B SDK 调用 `Sandbox.create()`，每次传入同一个 PV 名和不同的 `subPath`。

| Agent | 领取时传入的 `subPath` | 沙箱内路径 | 预期读回 |
| --- | --- | --- | --- |
| A | `agents/agent-001` | `/workspace` | `A` |
| B | `agents/agent-002` | `/workspace` | `B` |

预热时，OpenKruise 注入挂载工具和 CFS Sidecar，`/workspace` 是只读空目录。领取时，Manager 将 PV 路径与 `subPath` 拼接。已有目录直接挂载。可写目录不存在时，Sidecar 自动创建后再挂载。业务容器只看到目标子目录，挂载来源和读写模式校验通过后才返回成功。

```mermaid
flowchart LR
  SDK["业务后端 · E2B SDK"] -->|"pvName + subPath"| M["原版 Manager"]
  subgraph Pod["预热 Cube"]
    CLI["envd 调用 sandbox-runtime-storage"] --> B["cfs-bridge"]
    B --> D["CFS CSI Node"]
    B -->|"传递子挂载"| W["业务容器 /workspace"]
  end
  M --> CLI
  D -->|"NFSv3 / v4"| F["CFS · agents/agent-001"]
```

## ① 确认运行环境

- 已安装 OpenKruise Agents v0.6.0、`agent-runtime:v0.3.0`，Manager 已开启认证并有权读取 PV。本例使用 envd CLI，尚未适配 Runtime TLS Storage API。已开启 Runtime TLS 的集群请保留原配置。
- 准备 Kubernetes 1.29+ 专用测试集群，启用原生 Sidecar 和 `cube` RuntimeClass。Cube 需能访问 CFS 挂载点及对应协议所需的端口。安全策略需允许下方 Sidecar 的挂载权限及 `open_tree`、`unshare`、`setns`、`move_mount` 和 `statx`。
- 集群已安装 CFS CSI 组件，负责动态供给存储。
- 确认预热池节点能拉取下方的 `sandbox-runtime-storage:v0.1.2` 镜像（`linux/amd64`），其中包含挂载工具和 `cfs-bridge`。[上游 Chart](https://openkruise.io/zh/kruiseagents/installation) 默认只有 `agent-runtime` 和 `traffic-proxy` 注入模板。第③步单独添加 `data.csi`。

管理机需要 Bash、kubectl 和 jq。以下命令和脚本使用 kubectl 当前指向的集群。按实际情况替换命名空间和 StorageClass，在同一终端逐步执行，遇错即停。本例的控制面和预热池共用一个命名空间。

```bash
export NAMESPACE=sandbox-system
export CFS_SC=cfs
export STORAGE_IMAGE=ccr.ccs.tencentyun.com/agc-cookbook/sandbox-runtime-storage:v0.1.2
demo_kubectl() { kubectl -n "$NAMESPACE" "$@"; }
demo_kubectl get runtimeclass cube
demo_kubectl get storageclass "$CFS_SC" -o yaml
demo_kubectl get deploy,svc
demo_kubectl get cm sandbox-injection-config -o json | jq '.data | keys'
demo_kubectl get deploy sandbox-manager -o json |
  jq '.spec.template.spec.containers[] | select(.name=="controller") |
      [.env[]? | select(.name=="DYNAMIC_STORAGE_DRIVER_LIST")]'
```

确认 Manager 的 `DYNAMIC_STORAGE_DRIVER_LIST` 包含 `com.tencent.cloud.csi.cfs`。若已有其他驱动，在原配置中用逗号追加并等待滚动更新。**仅当该变量未配置时**，可用以下命令添加。按实际 Deployment 名和容器名调整。

```bash
demo_kubectl set env deployment/sandbox-manager --containers=controller --overwrite=false \
  DYNAMIC_STORAGE_DRIVER_LIST=com.tencent.cloud.csi.cfs
demo_kubectl rollout status deployment/sandbox-manager
```

## ② 创建 PVC 并获取动态供给的 PV

选择支持动态供给的 [CFS StorageClass](https://cloud.tencent.com/document/product/457/44235)。可以复用已有 CFS 实例，按子目录动态供给。最终绑定的 PV 驱动须为 `com.tencent.cloud.csi.cfs`，支持 NFSv3 和 NFSv4。选用 `Immediate`，因为预热 Pod 不直接引用 PVC，无法触发 `WaitForFirstConsumer`。

**创建前确认费用和回收策略。** 新建 PVC 可能创建计费的 CFS 实例。建议使用 `Retain`。已有专用的 `cfs-shared` 时，跳过创建，直接检查绑定结果。

```bash
demo_kubectl create -f - <<EOF
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: cfs-shared
  namespace: $NAMESPACE
spec:
  storageClassName: "$CFS_SC"
  accessModes: [ReadWriteMany]
  resources:
    requests:
      storage: 10Gi
EOF
```

等待 PVC 进入 `Bound`，从 `spec.volumeName` 读取实际 PV 名。最后输出的 `export` 命令供第⑤步的业务后端使用。它包含实际挂载地址和卷标识，分享日志前请将其隐去。

```bash
demo_kubectl wait pvc/cfs-shared --for=jsonpath='{.status.phase}'=Bound --timeout=5m
CFS_PV=$(demo_kubectl get pvc cfs-shared -o jsonpath='{.spec.volumeName}')
pv=$(demo_kubectl get pv "$CFS_PV" -o json)
jq '.spec | {storageClassName, persistentVolumeReclaimPolicy,
  driver: .csi.driver, fsType: .csi.fsType, vers: .csi.volumeAttributes.vers,
  hasCustomOptions: (((.mountOptions // []) | length) > 0 or (.csi.volumeAttributes.options // "") != ""),
  hasPublishSecret: (.csi.nodePublishSecretRef != null)}' <<< "$pv"

CFS_HOST=$(jq -er '.spec.csi.volumeAttributes.host' <<< "$pv")
CFS_FSID=$(jq -er '.spec.csi.volumeAttributes |
  if .vers == "3" then (.fsid | select(length > 0)) // error("NFSv3 requires fsid")
  elif .vers == "4" then ""
  else error("expected CFS vers 3 or 4") end' <<< "$pv")
PV_ROOT=$(jq -er '.spec.csi.volumeAttributes.path // "/"' <<< "$pv")
CFS_BASE="${PV_ROOT%/}/agents"
export PV_ROOT CFS_PV CFS_HOST CFS_BASE CFS_FSID
printf 'export CFS_PV=%q CFS_HOST=%q CFS_BASE=%q CFS_FSID=%q\n' "$CFS_PV" "$CFS_HOST" "$CFS_BASE" "$CFS_FSID"
```

如 PVC 一直处于 `Pending`，用 `demo_kubectl describe pvc cfs-shared` 检查事件。绑定成功后，核对 PV 的驱动和协议，并确认以下配置。

- NFSv3 的 `vers` 为 `"3"`，`CFS_FSID` 取 PV 的 `fsid`。NFSv4 的 `vers` 为 `"4"`，`CFS_FSID` 留空。
- `host` 是单个 IPv4 地址，`fsType` 为空或 `nfs`。
- `spec.csi.nodePublishSecretRef` 为空，未设置自定义 `options` 或 `mountOptions`。

PV 未指定 `path` 时，Manager 默认从 `/` 开始拼接。例如，PV 路径为 `/team` 时，`CFS_BASE` 为 `/team/agents`，Agent A 选择 `/team/agents/agent-001`。NFSv3 的 FSID 前缀由驱动添加，勿写入 `CFS_BASE` 或 `subPath`。

**无需预建 Agent 目录。** 按沙箱来源 IP 配置 [CFS 权限组](https://cloud.tencent.com/document/product/582/10951)。CFS 必须允许 Sidecar 创建目录和设置属主。PV 根目录需归 root 所有，仅允许可信管理端和存储组件访问。即使动态供给的根目录权限为 `0777`，也只允许在该层补建固定的 `agents` 目录。`agents` 及其下各级父目录须归 root 所有，组和其他用户不可写。

第③步把 PV 根路径注入 `CFS_CREATE_ROOT`，给 Sidecar 增加 `CHOWN` 权限。仅当可写挂载明确返回目录不存在时，Sidecar 才在自己的挂载命名空间临时挂载该根路径，补齐缺失的目录。新工作目录按 `CFS_CREATE_OWNER` 设置属主（本例为 `1000:1000`），权限为 `0700`。确认临时挂载已卸载后，才挂载目标子目录。已有目录的内容和权限保持不变。只读请求不会创建目录。

## ③ 给 sandbox-injection-config 增加 csi 模板

完整的 ConfigMap 补丁见 [cfs-injection.patch.yaml](cfs-injection.patch.yaml)。使用下方脚本时无需下载或另行应用 YAML。

在本教程所在目录执行以下命令，或先将 [cfs-injection.sh](cfs-injection.sh) 保存到当前目录。脚本沿用前两步的集群、镜像和卷参数，只添加 `data.csi`。如果该键已存在，脚本会停止并保留原配置。

```bash
demo_dir=$(mktemp -d)
bash cfs-injection.sh install "$demo_dir"
```

成功后会列出 `install-cfs-cli` 和 `cfs-node` 的镜像。保存脚本打印的 `demo_dir` 路径及目录中的文件，第⑥步回滚时需要。只有新建的 Pod 会注入这两个容器。

**手动安装（可选）。** 保留上面的 `demo_dir` 创建命令，跳过安装脚本。按第②步的结果替换 YAML 中的 `CFS_HOST`、`CFS_PV` 和 `CFS_BASE`，将 `CFS_CREATE_ROOT` 设为 `PV_ROOT`（根目录保留 `/`，其他路径去掉末尾的 `/`）。NFSv3 还需在 `cfs-node.env` 中添加 `CFS_FSID`。

以下命令会替换整个 `data.csi`，请先确认该键不存在。保留 `installed.json` 供第⑥步回滚。

```bash
demo_kubectl patch cm sandbox-injection-config --type=merge \
  --patch-file cfs-injection.patch.yaml -o json > "$demo_dir/installed.json"
```

## ④ 新建两个预热副本

使用专用的 `python-sandbox` 模板，同时声明 `agent-runtime` 和 `csi`。保留 `restartPolicy: Never`，让业务进程响应 SIGTERM，给 Sidecar 留出解挂时间。

```bash
demo_kubectl create -f - -o json > "$demo_dir/pool.json" <<EOF
apiVersion: agents.kruise.io/v1alpha1
kind: SandboxSet
metadata:
  name: python-sandbox
  namespace: $NAMESPACE
spec:
  replicas: 2
  runtimes:
  - name: agent-runtime
  - name: csi
  template:
    metadata:
      labels:
        app.kubernetes.io/name: python-sandbox
    spec:
      runtimeClassName: cube
      restartPolicy: Never
      automountServiceAccountToken: false
      terminationGracePeriodSeconds: 40
      containers:
      - name: sandbox
        image: docker.io/library/python:3.12-slim
        imagePullPolicy: IfNotPresent
        command: ["python", "-c", "import signal,sys; signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); signal.pause()"]
        securityContext:
          allowPrivilegeEscalation: false
          capabilities:
            drop: ["SYS_ADMIN", "SYS_PTRACE", "NET_RAW"]
        readinessProbe:
          tcpSocket:
            port: 49983
          periodSeconds: 2
        resources:
          requests:
            cpu: "1"
            memory: 1Gi
          limits:
            cpu: "1"
            memory: 1Gi
EOF
```

```bash
demo_kubectl wait sandboxset/python-sandbox \
  --for=jsonpath='{.status.availableReplicas}'=2 --timeout=180s
demo_kubectl get pods -l agents.kruise.io/sandbox-pool=python-sandbox \
  -o custom-columns='POD:.metadata.name,UID:.metadata.uid,INIT:.spec.initContainers[*].name'
```

记录预热 Pod 的名称和 UID。在管理终端跟踪日志，从业务端领取，确认解挂后按 Ctrl+C 停止跟踪。以下命令只跟踪启动时匹配的 Pod，预热池补充的新副本需通过集群日志系统查询。

```bash
demo_kubectl logs -f -l agents.kruise.io/sandbox-pool=python-sandbox \
  -c cfs-node --prefix --tail=-1
```

## ⑤ 业务后端通过 E2B SDK 领取

在能访问 Manager 和 Gateway 的业务后端执行第②步输出的 `export` 命令，并设置以下地址。

| 环境变量 | 服务 | 示例值 |
| --- | --- | --- |
| `E2B_API_URL` | 原版 Manager | `http://sandbox-manager.sandbox-system.svc:8080` |
| `E2B_SANDBOX_URL` | Gateway | `http://sandbox-gateway.sandbox-system.svc:7788` |

**准备业务 Key。** 手工运行时，按提示输入 OpenKruise Manager 签发的业务 Key，输入不会回显。自动运行时，通过密钥管理服务注入 `E2B_API_KEY`。第②步的 `export` 只设置存储参数。

首次使用时，请管理员调用 Manager 的 [`POST /api-keys`](https://openkruise.io/zh/kruiseagents/user-manuals/api-keys-and-teams)，提交 `{"name":"cfs-demo","teamName":"sandbox-system"}`。将 `teamName` 换成 SandboxSet 所在的命名空间。使用响应中的 `key`，管理员 Key 仅留在管理端。

**仅允许可信后端领取。** 示例使用两个专用测试目录。业务接入时，后端须根据登录身份校验 Agent 归属，独占登记目录后再提交挂载请求。每次领取都要带挂载配置，禁止终端用户绕过后端直接调用 Manager。插件只限制 PV 和目录范围，不提供强租户隔离。

将示例保存为 `test-pv-inject.py`，用 `uv run test-pv-inject.py` 运行，确保使用与 Manager v0.6.0 兼容的 `e2b==2.50.0`。

```python
# /// script
# dependencies = ["e2b==2.50.0"]
# ///

import json
import os
import secrets
import sys
from contextlib import ExitStack
from getpass import getpass
from e2b import Sandbox

pv = os.environ["CFS_PV"]
fsid = os.getenv("CFS_FSID")
fs_type = "nfs" if fsid else "nfs4"
prefix = f"/{fsid}" if fsid else ""
source = f"{os.environ['CFS_HOST']}:{prefix}{os.environ['CFS_BASE']}"
folders = {"a": "agent-001", "b": "agent-002"}

api_key = os.getenv("E2B_API_KEY", "").strip()
if not api_key and sys.stdin.isatty():
    api_key = getpass("OpenKruise team API key: ").strip()
if not api_key:
    raise SystemExit("Set E2B_API_KEY to the Manager key for the SandboxSet namespace.")

def claim(agent):
    return Sandbox.create(
        template="python-sandbox",
        api_url=os.environ["E2B_API_URL"],
        sandbox_url=os.environ["E2B_SANDBOX_URL"],
        api_key=api_key,
        metadata={
            "e2b.agents.kruise.io/create-on-no-stock": "false",
            "e2b.agents.kruise.io/csi-volume-config": json.dumps([{
                "pvName": pv, "mountPath": "/workspace",
                "subPath": f"agents/{folders[agent]}", "readOnly": False,
            }]),
        },
        timeout=300, request_timeout=45,
    )

probe = "/workspace/check-" + secrets.token_hex(8)
with ExitStack() as cleanup:
    a = claim("a")
    cleanup.callback(a.kill)
    b = claim("b")
    cleanup.callback(b.kill)
    for agent, sandbox in [("a", a), ("b", b)]:
        mount = sandbox.commands.run(
            "awk '$5==\"/workspace\" && / - nfs4? / {print}' /proc/self/mountinfo"
        ).stdout.splitlines()
        if len(mount) != 1 or f" - {fs_type} {source}/{folders[agent]} " not in mount[0]:
            raise RuntimeError("unexpected CFS mount")
    for sandbox, value in [(a, "A"), (b, "B")]:
        sandbox.commands.run(f"set -C; echo {value} > {probe} && sync {probe}")
    for sandbox, value in [(a, "A"), (b, "B")]:
        result = sandbox.commands.run(f"cat {probe}").stdout.strip()
        if result != value:
            raise RuntimeError("workspace mismatch")
        print(sandbox.sandbox_id, result)
    for sandbox in (a, b):
        sandbox.commands.run(f"rm -- {probe}")
```

`pvName` 填 PVC 绑定的 PV 名，`subPath` 相对于 PV 路径。示例先核对挂载来源，再写入同名文件，应分别读到 `A` 和 `B`。库存不足时领取失败。

## ⑥ 确认释放与回滚

按 SDK 返回的沙箱 ID 定位实际领取的 Pod。短 ID 可在 Manager 日志中查到对应的 Pod 名，长 ID 格式为 `命名空间--Pod名`。逐一核对 `cfs-node` 日志中的 `published pod=<UID>` 和 `unpublished pod=<UID>`。第二次领取可能命中刚补充的副本，以实际 Pod UID 为准。

`kill()` 返回或 Pod 消失都不足以确认解挂。若缺少释放日志、Sidecar 重启或节点失联，保留目录占用，核对原写入进程和挂载后再分配。

停止新领取，确认所有实例已解挂且没有其他池依赖本模板，再清理本次新建的专用池。

```bash
(
  set -euo pipefail
  uid=$(jq -er '.metadata.uid' "$demo_dir/pool.json")
  test "$uid" = "$(demo_kubectl get sandboxset python-sandbox -o jsonpath='{.metadata.uid}')"
  demo_kubectl delete sandboxset python-sandbox --cascade=foreground --wait
)
```

确认测试池已删除，或第④步尚未创建测试池时，撤销第③步的注入配置。脚本仅在 ConfigMap UID 和 `data.csi` 与安装记录一致时移除该键，保留其他模板、PV、PVC 和业务数据。

```bash
bash cfs-injection.sh rollback "$demo_dir"
```

若仅为本次测试注册驱动，确认无其他使用方后恢复 Manager 原有环境变量。回滚后 CFS 实例仍可能计费。保留数据时请保留 PVC，另行回收前先核对 PV 的回收策略和备份。

**验证范围**　已在 Cube 上复用腾讯云 CFS 动态供给的 NFSv3 卷，验证两个预热沙箱的按需挂载、同名文件独立读写和解挂。另用 `v0.1.2` 验证缺失目录自动创建、释放后换沙箱回读原文件。NFSv4 在 K3s 默认运行时和 Cube 上使用预建 PV 和 NFS-Ganesha 测试导出验证。
