# 原版 E2B SDK 直连 Manager，领取预热 Cube 时选择 CFS 子目录

[English](README.md) · [返回 OpenKruise Agents](../README_zh.md) · [实测数据](validation.json)

**适用场景**　多个 Agent 需要共用一个 CFS 文件系统，由业务后端分配目录。若每个 Agent 使用独立持久化工作盘，首选 [AWV](../dynamic-awv/README_zh.md)，业务无需处理 `subPath`。

**一个模板、一对 RWX PV/PVC、两个独立目录。** A 和 B 共用同一个 Manager 地址，业务请求只改变 `subPath`。原版 SDK 无需改动。管理员需要部署[基于 v0.6.0 的 Manager 补丁](manager/manager.patch)和节点客户端 DaemonSet，单独安装官方 Chart 不会自动获得这项能力。

[进阶实验 · 双 Manager、目录授权和超时回收](ha/README_zh.md)。两种模式共用资源名，二选一部署。

需要 `pause()` 和 `Sandbox.connect()` 跨节点恢复时，先完成下方①至③，再转到[动态 CFS 恢复实验](vm/README_zh.md)。该模式单独部署，额外绑定一对空目录 PV/PVC。

```mermaid
flowchart LR
  SDK["E2B Python 2.50.0"] -->|"create / kill"| M["cfs-direct-manager"]
  M -->|"warm only"| P["workspace-pool"]
  M -->|"Pod UID + node + folder"| N["cfs-direct-node · DaemonSet"]
  N -->|"CSI socket"| D["AGC CFS node plugin"]
  D -->|"NFSv4 subdirectory"| V["Pod emptyDir → virtiofs → /workspace"]
  M -->|"check / detach"| H["guest-mount-admin"]
  H --> V
  SDK -->|"commands / files"| G["sandbox-gateway"]
  G --> P
```

仅限专用可信集群。Manager 根据已绑定 PV 取服务器地址，将白名单中的 `subPath` 转为 CSI 的 `path`。节点客户端可访问驱动 socket。Cube 不运行 CFS 驱动，内部辅助容器共享 PID 并有挂载管理权限。节点和辅助容器分用临时 HMAC 密钥，接口仅供内网实验，未加密。请勿开放公网或接入不可信代码。

单副本 Manager 仅接受此测试 Key 领取两个预设目录。目录互斥依赖进程内状态和 Sandbox 标签。同一把 Key 能选任一目录，目录检查不能证明租户隔离。禁止从其他 Manager 操作该池。此路径未覆盖超时回收、Manager 重启恢复、节点故障、暂停恢复或多副本协调。

## ① 管理员安装节点插件

在 AGC 控制台选目标集群，进入 **集群组件 → 存储 → CFS（腾讯云文件存储）→ 完成**。已有 CFS 时直接查就绪情况。请勿再部署第二套同名驱动。该操作只安装组件，文件系统单独准备。

使用已适配 Cube 的专用 OpenKruise Agents v0.6.0 控制面，长 ID 模式，Manager、Gateway 和 `sandbox-injection-config` 在同一命名空间。准备两台可运行 Cube 的 AMD64 节点，确保能拉取注入模板和 [预热池](manifests.py) 的镜像。管理机需 Bash、kubectl、jq、Go 1.25.9+、Python 3.12、Git、OpenSSL、split、gzip、shasum 和管理测试资源、读取 PV、执行 Pod exec 的权限。以下命令在仓库根目录开始，同一终端运行，替换示例值。

```bash
cd examples/openkruise-agents-on-agc/cfs-node
python3 -m venv .lab/venv
source .lab/venv/bin/activate
python3 -m pip install -r ../requirements-sdk.txt
export KUBE_CONTEXT=my-context NAMESPACE=sandbox-system
kubectl --context "$KUBE_CONTEXT" -n kube-system get ds csi-nodeplugin-cfsplugin
kubectl --context "$KUBE_CONTEXT" get csinode -o custom-columns='NODE:.metadata.name,DRIVERS:.spec.drivers[*].name'
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" get deploy,svc
```

## ② 管理员准备一个云端文件系统

使用[腾讯云 CFS](https://console.cloud.tencent.com/cfs) 通用标准型 NFS，挂载点与两个节点网络互通。只授权实验节点。全新专用文件系统可在完整 checkout 中按以下命令查询挂载点、初始化目录、绑定静态 RWX PV/PVC。云 API 凭证从管理机的安全环境注入，只需查询文件系统和挂载点。已有本例的卷和标记时跳过此代码块，切勿重新初始化。

```bash
export CFS_NODE=node-a CFS_TARGET_NODE=node-b
export TENCENTCLOUD_REGION=ap-singapore CFS_FS_ID=cfs-example CFS_VPC_ID=vpc-example
export CONFIRM_EMPTY_CFS=yes CONFIRM_DEDICATED_MANAGER=yes
python3 -m pip install 'tencentcloud-sdk-python-cfs==3.1.218'
bash storage/01-prepare.sh
bash storage/02-storage.sh
```

初始化通过独立 NFS 管理 Pod 创建两个 `1000:1000`、`0750` 的目录和各自的 `.workspace-id`。新建时需有创建目录和调整属主的权限。已有环境须先设置 `CFS_NODE` 和 `CFS_TARGET_NODE`，均为与节点名一致的 hostname 标签值。

## ③ 管理员逐节点检查权限

```bash
export CFS_SERVER="$(kubectl --context "$KUBE_CONTEXT" get pv pv-cfs-workspace -o jsonpath='{.spec.csi.volumeAttributes.host}')"
source env.sh
k get pvc cfs-shared
k get pv pv-cfs-workspace -o yaml
bash preflight.sh
```

核对 PV 的 `host` 与控制台挂载点 IP 一致。预检在两个节点分别以 UID 0 和 1000 通过 kubelet 只读挂载同一 PVC，读取两个目录标记。四项均通过再继续。挂载成功仍可能无法读文件。

实测一台匹配 `root_squash` 的节点，普通 PVC 以 UID 0 读取失败，UID 1000 可读。该节点的 Cube 内两种身份均读失败。请检查[权限组规则](https://cloud.tencent.com/document/product/582/10951)、实际来源 IP、属主和目录执行权限。此示例需要管理探针与工作负载均能读取，选用已具备对应权限的专用节点。不要全局放开 root 或把目录改成 0777。

## ④ 管理员部署独立 Manager、节点客户端和预热池

请在完成第③步的同一 Bash 终端执行。安全注入已有 `E2B_API_KEY`。确保原 Manager 开启认证，服务账号可以读取 Pod、Sandbox、PV 和 PVC。保留现有控制面和数据卷。脚本只适用于本例单容器 `sandbox-manager` Deployment。

```bash
export CONFIRM_DEDICATED_MANAGER=yes
export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime
test -n "${E2B_API_KEY:?}"
bash deploy.sh
k get deploy/cfs-direct-manager svc/cfs-direct-manager
k get ds cfs-direct-node
k get pod -l placement=cfs-workload -o wide
```

[构建脚本](build.sh)固定上游 `a1e0811`。可设置 `AGENTS_SRC` 指向该提交的本地 Git 仓库。[部署脚本](manager/prepare.sh)创建独立 ClusterIP Service，节点客户端只覆盖指定两台主机，沿用托管插件。脚本备份并临时修改测试控制面的共享 PID 启动钩子，切换镜像仓库时保留摘要。Manager 二进制经 SHA256 校验后放入临时卷，节点程序通过 ConfigMap 分片装载。Manager Pod 重建会丢失临时卷，请勿用于长期运行。检查 DS 为 2/2，两个预热 Pod 分布在不同节点。

## ⑤ 业务方直连 Manager

管理员提供下表中的两个地址、已有 Key、模板 `workspace-pool`、PV 名和获准目录。`run.sh` 自动建立仅本机监听的端口转发，无本机适配器。在集群内运行以下片段时将 `NS` 替换成实际命名空间。

| SDK | Cluster DNS | kubectl port-forward |
| --- | --- | --- |
| `E2B_API_URL` | `http://cfs-direct-manager.NS.svc:8080` | `http://127.0.0.1:42880` |
| `E2B_SANDBOX_URL` | `http://sandbox-gateway.NS.svc:7788` | `http://127.0.0.1:42888` |

```python
import json, os
from e2b import Sandbox

s = Sandbox.create(
    "workspace-pool", timeout=600, request_timeout=105,
    api_key=os.environ["E2B_API_KEY"],
    api_url=os.environ["E2B_API_URL"], sandbox_url=os.environ["E2B_SANDBOX_URL"],
    metadata={
        "e2b.agents.kruise.io/create-on-no-stock": "false",
        "e2b.agents.kruise.io/csi-volume-config": json.dumps([{
            "pvName": "pv-cfs-workspace", "mountPath": "/workspace",
            "subPath": "agent-a", "readOnly": False,
        }]),
    },
)
try:
    print(s.files.read("/workspace/.workspace-id"))
finally:
    s.kill()
```

B 传 `agent-b`。禁用无库存冷建。Manager 在原生领取后定位 Pod UID，调用同节点客户端，确认 Cube 内真实的 virtiofs 挂载及 `.workspace-id` 才返回。辅助容器使用 GID 1000 读取标记。写入结束后显式调用 `kill()`，先在 Cube 内普通解挂，再执行节点 `NodeUnpublishVolume`，最后释放 Sandbox。不要把 `subPath` 当作 SDK 顶层参数。

## ⑥ 管理员复测、核对和回收

```bash
bash run.sh
cat .lab/proof.json .lab/readback .lab/busy.jsonl
k get sandbox -L agents.kruise.io/sandbox-claimed
k logs deploy/cfs-direct-manager -c controller | grep 'CFS done'
```

[SDK 测试](verify.py)比较领取前后 Pod UID、容器 ID、重启次数和节点，拒绝非白名单路径及重复领取。A、B 各并发写入 24 条，检查对方文件和相对软链接不可达。[时间核对](proof.py)按 Pod UID 比对 Manager 时间和 B 的 `fsync` 返回时间，要求节点时钟同步。[独立读取](readback.py)在两边释放后通过只读 PVC 逐条比对。复测时 B 的 800 条全部一致，A 解挂窗口内完成 15 次同步，其中节点 RPC 内 10 次。次数随时序变化。

[忙挂载测试](busy.py)用进程占用工作目录，首次释放应返回 503，原沙箱仍可读。进程退出后重试成功。若遇异常，保留 `.lab`、Manager 和客户端，按 UID 核对 guest 和节点的实际挂载，停写后从原入口重试。状态不明时不要强制删除。确认所有领取均已正常解挂，再执行以下命令。脚本恢复原钩子，保留托管驱动、PV、PVC 和 CFS 数据。重新部署前另存 `.lab` 并使用干净目录。

```bash
CONFIRM_ALL_RELEASED=yes bash cleanup.sh
```

也可以在示例目录用 `make setup MODE=cfs-node` 代替第③至④步。提前设置 `CFS_SERVER`、已有测试 Key 和上述环境变量，再运行 `make run MODE=cfs-node` 验证。回收操作仍在 `cfs-node` 目录执行。
