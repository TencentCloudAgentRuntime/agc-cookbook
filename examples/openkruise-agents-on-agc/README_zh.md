# 在 AGC 上用 OpenKruise Agents 提供 E2B 沙箱

[English](README.md) · [推荐 · 节点级 CFS-CSI](cfs-node/README_zh.md) · [动态 AWV](dynamic-awv/README_zh.md) · [静态 NFS](cfs-subpath/README_zh.md) · [实测记录](validation.md)

**推荐使用[节点级 CFS-CSI 六步教程](cfs-node/README_zh.md)。** 两个 Agent 通过原版 E2B SDK 从同一个 SandboxSet 领取预热 Cube。业务后端按 Agent 传入 `subPath`，将腾讯云 CFS 上各自的目录挂到 `/workspace`。管理员只需在 AGC 安装一次托管 CFS 组件，各 Cube 无需单独运行驱动。 **业务方直连打过补丁的 Manager，无需本机适配器。**

## 演示视频

https://github.com/user-attachments/assets/009d0e5c-7a4a-412e-abe7-b0395163bb8d

[下载 MP4（03:18）](media/openkruise-agents-on-agc-demo.mp4) · 晓伊中文旁白和字幕。历史录像展示早期本机适配器流程。当前直连步骤见教程。[查看六步教程](cfs-node/README_zh.md)

- **01:08**　原版 E2B SDK 领取预热 Cube，按 Agent 动态传入 `subPath`。
- **02:17**　A 解挂时 B 继续写入，时间轴标出节点解挂调用期间的 11 条记录。
- **02:39**　通过独立只读 PVC 回读并逐条比对。

## 方案说明

**模板定义运行环境，持久化工作区跟随 Agent。** 管理员创建一个 SandboxSet，按并发需求准备空闲副本。新增 Agent 时，业务后端保存工作区归属。每个沙箱里都使用 `/workspace`。

| 业务需要 | 领取时传什么 | 管理员准备什么 |
| --- | --- | --- |
| [节点级 CFS-CSI · 推荐](cfs-node/README_zh.md) | `workspace-pool`、PV 与 `subPath`，直连定制 Manager | 安装 AGC 托管 CFS 组件，两个节点复用同一个云端文件系统 |
| [每个助手有独立工作盘](dynamic-awv/README_zh.md) | 模板名和自己的 PVC 名 | 每个 Agent 一块 AWV。单卷单写，正常释放后可跨节点挂回 |
| [静态 NFS 与 bind mount](cfs-subpath/README_zh.md) | 模板名和获准使用的子目录 | 一个 CFS 文件系统、一份 RWX PVC、每个 Agent 一个目录 |
| [创建时固定挂盘](static-awv/README_zh.md) | 绑定指定 PVC 的模板名 | 每个工作区一份专用模板，按需启动，无需动态挂载组件 |

[单块 AWV 分目录实验](experiments/awv-subpath/README_zh.md)仅验证了同节点分发。需要跨节点并发共享文件系统时选 CFS。

> **验证范围**　原版 E2B Python 2.50.0，Cube 适配控制面、[定制 Manager](cfs-node/manager/manager.patch) 和两节点客户端 DaemonSet。六步教程使用单副本，另有[双副本、目录授权与到期回收实验](cfs-node/ha/README_zh.md)。原版 v0.6.0 Chart 单独安装不含此能力。

## 架构图

```mermaid
flowchart LR
    SDK["业务后端 · 原版 E2B SDK"] -->|"模板、PV、subPath"| M["定制 OpenKruise Manager"]
    M -->|"检查标记、正常解挂"| H["Cube 内 guest-mount-admin"]
    M --> Pool["workspace-pool · 一个 SandboxSet"]
    Pool --> A["Cube A · /workspace"]
    Pool --> B["Cube B · /workspace"]
    M -->|"按 Pod UID 和节点调用"| Client["每节点一个 CSI 客户端"]
    Client -->|"发布与解挂"| CSI["AGC 托管 CFS 节点插件"]
    CSI -->|"挂载 /agent-a"| A
    CSI -->|"挂载 /agent-b"| B
    SDK -->|"命令和文件"| G["OpenKruise Gateway"]
    G --> A
    G --> B
```

Manager 只领取预热库存，按 Pod UID 和节点找到对应的 CSI 客户端。确认挂载已传播至 Cube 并读到正确的目录标记后才返回。业务停写并调用 `kill()` 后，Manager 先确认 Cube 内解挂，再调用节点插件的 `NodeUnpublishVolume`，最后删除沙箱。

## 业务方如何接入

### 推荐方案 · 领取时选择 CFS 目录

按[六步教程](cfs-node/README_zh.md)准备环境。A、B 使用相同的 Manager、Gateway 和测试 Key。B 只需将 [A 的请求](cfs-node/verify.py)中 `agent-a` 改为 `agent-b`。两个目录共用一把 Key，业务后端必须自行校验归属。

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

### 独立工作盘 · 动态 AWV

每个 Agent 需要独立云盘时，使用[动态 AWV](dynamic-awv/README_zh.md)。向管理员领取适配器和 Gateway 的 URL、业务 Key 与 PVC 名。安装 `e2b==2.50.0`，通过密钥管理服务注入环境变量。

```python
import os
from e2b import Sandbox

connection = dict(
    api_url=os.environ["E2B_API_URL"],
    sandbox_url=os.environ["E2B_SANDBOX_URL"],
    api_key=os.environ["E2B_API_KEY"],
    timeout=600,
    request_timeout=105,
)
sandbox = Sandbox.create(
    template="awv-pool",
    volume_mounts={"/workspace": os.environ["E2B_WORKSPACE_PVC"]},
    **connection,
)
try:
    result = sandbox.commands.run(
        "cd /workspace && echo hello >> history.txt && tail -n 2 history.txt"
    )
    print(result.stdout)
finally:
    sandbox.kill()
```

等写入任务退出后再调用 `kill()`。使用同一个 PVC 再执行一次，应看见两行 `hello`。业务代码无需拼接子目录或自行向 COS 上传文件。

### 静态 NFS 与 bind mount

仅在使用静态 NFS 与 bind mount 方案时，改用下面的创建调用，保留上面的 `connection` 和 `try/finally`。适配服务只接受当前 Key 对应的目录。业务后端需先验证用户对 Agent 的权限。

```python
import json

sandbox = Sandbox.create(
    template="workspace-pool",
    metadata={"x-mounts": json.dumps([
        {"name": "workspace", "subPath": "agent-a"}
    ])},
    **connection,
)
```

## 管理员如何部署和交付

### 推荐方案 · 节点级 CFS-CSI

1. 在 AGC 控制台选择 **集群组件 → 存储 → CFS → 完成**，确认目标节点均已注册驱动。
2. 准备腾讯云 CFS 和一对 RWX PV/PVC。用 `bash preflight.sh` 在每个节点核对 UID 0 和 1000 的读取权限。
3. 按[完整步骤](cfs-node/README_zh.md)部署独立 Manager、节点客户端 DaemonSet 和预热池，向业务方提供 Manager 地址、Gateway 地址、Key、模板名和获准目录。无需 `csi` 注入模板。

### 独立工作盘 · AWV 部署与连接信息

以下 Make 命令沿用 AWV 路径。

1. 使用尚未安装 OpenKruise Agents 的专用测试集群。准备两个 Ready AMD64 Cube 节点，节点名须与 `kubernetes.io/hostname` 一致。需要 Kubernetes 1.29+、原生 Sidecar、`cube` RuntimeClass、CRD、Webhook、RBAC、PV、挂载及 Pod exec 管理权限。此方案还需要 AWV CSI 控制器和两个节点的 CSI 组件就绪和 `awv-btrfs` 存储类。
2. 本机准备 Bash、kubectl、Helm 3、Make、Python 3.10+、uv、jq、curl、shasum 和 Go 1.23+。集群须能拉取固定摘要的镜像。[镜像源配置](static-awv/README_zh.md#镜像拉取)适用于公共组件。可用 `CONTROLLER_OVERRIDES` 和 `MANAGER_OVERRIDES` 指定额外的 Helm values 文件。
3. 在仓库根目录运行以下命令。先确认当前上下文，再将两个示例节点名替换为实际值。每种模式使用独立的新环境。

```bash
export KUBE_CONTEXT="$(kubectl config current-context)"
export NAMESPACE=agc-openkruise-e2b
export AWV_NODE='<source-node>'
export AWV_TARGET_NODE='<target-node>'
kubectl get nodes -L kubernetes.io/hostname,agc.cloud.tencent.com/cube-ready
kubectl get runtimeclass cube
kubectl get sc
make example-setup EXAMPLE=openkruise-agents-on-agc
make example-run EXAMPLE=openkruise-agents-on-agc
```

`setup` 校验 Chart 摘要，部署 Controller、Manager、Gateway，过滤内置公网 Ingress。`run` 创建测试盘和预热池，执行领取、跨节点重领和回读，会调整测试池的空闲副本位置。分步操作见[管理员手册](dynamic-awv/runbook.md)。静态 NFS 实验见 [bind mount 步骤](cfs-subpath/README_zh.md)。

| 交付项 | AWV 集群内示例（将 NS 换成命名空间） | 外部业务网络示意 |
| --- | --- | --- |
| `E2B_API_URL` | `http://awv-e2b.NS.svc:8081` | `https://api.e2b.example.com` → 适配服务 |
| `E2B_SANDBOX_URL` | `http://sandbox-gateway.NS.svc:7788` | `https://gateway.e2b.example.com` → Gateway |
| Key 与工作区 | 业务 Key、`awv-pool`、`awv-a` 或 `awv-b` | 使用密钥管理服务私下交付 |

管理员在内部 Manager 的 `POST /api-keys` 用管理员 Key 签发业务 Key，`teamName` 指向已存在的业务命名空间。脚本将业务 Key 的摘要与获准 PVC 或目录绑定，详见[签发脚本](dynamic-awv/create_validation_keys.py)。管理员 Key 只留在管理侧。保留 Manager 的访问限制，避免绕过工作区授权。验证用 Key 和证据保存在示例目录的 `.local/$NAMESPACE/`，不要提交。

外部域名仅示意。管理员需另行配置 DNS、TLS、路由和访问控制，保留 SDK 路由头和认证头，并从业务网络复测。CFS 直连实验使用集群内 Service，请勿暴露至公网。[上游双 URL 指南](https://openkruise.io/kruiseagents/user-manuals/e2b-client#3-external-access-using-e2b-url-parameters)

本例只预登记 A、B 两个 Agent，使用新建测试盘模拟已有工作区。接入更多 Agent 时，需把示例中的固定盘名、目录白名单和 RBAC 授权替换成可信的租户与工作区登记服务。不要让客户端根据任意路径选盘。模板数量按运行环境划分，预热副本按并发量配置，独立工作盘数量按需持久化的 Agent 数量配置。

## AWV 工作区生命周期

| 阶段 | 沙箱与存储操作 |
| --- | --- |
| 创建 Agent | 单独创建 PVC，保存租户、Agent ID、命名空间和 PVC 的映射。让 PVC 独立于临时沙箱 |
| 领取 | 校验归属、登记单写权限，领取预热 Cube。节点 CSI 使用原 PV 的真实卷标识挂盘，验证挂载后交付 |
| 运行 | 将文件和任务进度写入 `/workspace`。AWV 利用本地块缓存，由 COS 承接远端持久化 |
| 停止 | 停写，正常解挂 Guest 和节点卷。确认 PV 为 `RemoteReady` 且原节点归属为空，再交还写入权。单次写入完成不代表已经提交到 COS |
| 再次领取 | 同一个模板和 PVC，新 Cube 读回上次文件。进程内存和未保存的会话状态不会随工作盘重建 |
| 永久删除 | 先备份，核对 PV 实际回收策略。日常回收沙箱保留原 PVC 和绑定的 PV，避免删除其命名空间 |

## 运行和验收

**节点级 CFS-CSI**　[直连复测](cfs-node/validation.json)中，A、B 分别复用两台节点上的原预热 Cube，各并发写入 24 条。A 从开始解挂至节点确认期间，B 完成 15 次 `fsync`。独立只读 PVC 回读全部 800 条连续写入。

**动态 AWV**　原版 SDK 实测，A 重领前后模板 UID、PVC UID、PV UID 和卷标识一致，节点及 Pod 改变。A 从 41 续写到 42。B 在交接期间写入 **54 条**，全程 59 条重新挂载后逐行一致。该实验主动调整空闲副本，未模拟节点故障。参见[证据与时间窗口](validation.md)。

## 排障
- **CFS 已挂载却读不到标记**　检查每个节点的 CFS 权限组、实际来源 IP、目录属主和执行权限。参见[逐节点预检](cfs-node/README_zh.md)。

- **PVC 持续 Pending**　先检查 `kubectl -n "$NAMESPACE" describe pvc awv-a` 和 AWV CSI 控制器就绪状态。若供卷事件显示 `CreateVolume` 超时，需等存储服务恢复。此时尚未进入 SDK 领取阶段。
- **403 或 409**　核对 Key 与工作区映射。若卷正在使用或释放，先查原写入方、挂载和登记状态，不要手工清掉登记强行挂盘。
- **等待预热超时**　检查两个节点的镜像、磁盘压力和 SandboxSet 的可用副本，确认指定的两个节点都有对应管理 Pod。
- **挂载或交接失败**　检查适配服务日志、Guest 挂载、AWV CSI 日志和 PV 注解。保留管理组件、PVC 和写入登记，按[管理员手册](dynamic-awv/runbook.md)处理。

## 清理

节点级插件按[节点级 CFS-CSI](cfs-node/README_zh.md)第⑥步回收实验资源。其他方案先停止写入和释放沙箱。确认不再使用这些测试数据后，按 [AWV 清理顺序](dynamic-awv/runbook.md#cleanup)或 [CFS 清理顺序](cfs-subpath/README_zh.md#清理)回收。删除命名空间会连带删除 PVC。PV 使用 `Delete` 时可能回收后端卷，`Retain` 时需要管理员另行处理。

参考 [AGC 工作区](https://cloud.tencent.com/document/product/1814/139243) · [OpenKruise Agents v0.6.0](https://github.com/openkruise/agents/releases/tag/v0.6.0) · [E2B API Key](https://openkruise.io/kruiseagents/user-manuals/api-keys-and-teams#create-api-key)
