# 在 AGC 上用 OpenKruise Agents 提供 E2B 沙箱

[English](README.md) · [动态 AWV](dynamic-awv/README_zh.md) · [腾讯云 CFS-CSI 六步教程](cfs-csi/README_zh.md) · [本机适配方案](cfs-subpath/README_zh.md) · [实测记录](validation.md)

两个个人助手用同一份模板启动，代码和进度却要各自保留。这里让两个 Agent 通过原版 E2B Python SDK 从同一个池子领取预热 Cube。A 结束运行后，在另一节点领取新沙箱，挂回自己的工作盘，从文件读出 41 并续写成 42。B 全程继续写自己的盘。

## 演示视频

https://github.com/user-attachments/assets/3d6a85eb-9391-4e1b-9d43-6ada3e1e441b

[下载晓伊旁白版 MP4（04:26）](media/openkruise-agents-on-agc-demo.mp4) · 中文旁白和字幕，按集群实测记录回放。02:33 看 A 跨节点重领，03:18 展示本机适配方案。使用官方 CSI Node 插件请看[腾讯云 CFS-CSI 六步教程](cfs-csi/README_zh.md)。

## 方案说明

**模板定义运行环境，持久化工作区跟随 Agent。** 管理员创建一个 SandboxSet，按并发需求准备空闲副本。新增 Agent 时，业务后端保存工作区归属。每个沙箱里都使用 `/workspace`。

| 业务需要 | 领取时传什么 | 管理员准备什么 |
| --- | --- | --- |
| [每个助手有独立工作盘](dynamic-awv/README_zh.md)（默认） | 模板名和自己的 PVC 名 | 每个 Agent 一块 AWV。单卷单写，正常释放后可跨节点挂回 |
| [腾讯云 CFS-CSI · 领取时传 subPath](cfs-csi/README_zh.md) | `cfs-pool`、PV 名与 `subPath`，SDK 直连 Manager | 一套腾讯云 CFS，按文件系统 ID 与 VPC 查询挂载点，向每个 Cube 注入官方 CSI Node 插件 |
| [视频中的本机适配方案](cfs-subpath/README_zh.md) | 模板名和获准使用的子目录 | 一个 CFS 文件系统、一份 RWX PVC、每个 Agent 一个目录 |
| [创建时固定挂盘](static-awv/README_zh.md) | 绑定指定 PVC 的模板名 | 每个工作区一份专用模板，按需启动，无需动态挂载组件 |

[单块 AWV 分目录实验](experiments/awv-subpath/README_zh.md)仅验证了同节点分发。需要跨节点并发共享文件系统时选 CFS。

> **验证范围**　原版 SDK 无修改。动态 AWV 和视频中的 CFS 方案使用生命周期适配服务。CFS-CSI 方案使用 [csi 注入模板](cfs-csi/cfs-csi.template.json)、自定义存储工具和 Cube 内挂载辅助程序。OpenKruise Agents v0.6.0 公开 Chart 缺少通用 `csi` 注入模板。本例面向专用测试集群，涉及节点 CSI socket 或特权挂载操作，未验证不可信租户隔离、适配服务高可用、超时自动回收和节点故障接管。

## 架构图

```mermaid
flowchart LR
    SDK["业务后端 · E2B SDK"] -->|"创建和释放"| API["生命周期适配服务"]
    API -->|"授权后领取"| M["OpenKruise Manager"]
    SDK -->|"仅 CFS-CSI · 直连"| M
    M -->|"CFS-CSI"| CSI["Cube 内官方 CSI Node"]
    CSI -->|"NodePublishVolume"| Cloud["腾讯云 CFS 子目录"]
    M --> Pool["一个 SandboxSet · 预热池"]
    Pool --> A["Cube A · /workspace"]
    Pool --> B["Cube B · /workspace"]
    API -->|"按实际节点选挂载组件"| Ops["节点挂载管理"]
    Ops -->|"AWV 或 CFS 子目录"| A
    Ops -->|"AWV 或 CFS 子目录"| B
    SDK -->|"命令和文件"| G["OpenKruise Gateway"]
    G --> A
    G --> B
```

AWV 适配服务部署在集群内。视频中的 CFS 适配服务部署在管理员本机。新增的 [CFS-CSI 方案](cfs-csi/README_zh.md#cfs-csi) 由 Manager 根据 PV 和 subPath 发起挂载。官方 `csi-tencentcloud-cfs` 插件运行在 Cube 内，管理端显式解挂后再释放沙箱。测试使用 ClusterIP 和回环端口转发。

## 业务方如何接入

向管理员领取两个完整 URL、业务 Key、模板名和获准使用的工作区。以下代码在已配置连接信息的业务后端运行。安装 `e2b==2.50.0`，通过密钥管理服务注入环境变量。选择一种存储方式运行，先看默认的独立 AWV。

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

使用腾讯云 CFS-CSI 时，按[六步教程](cfs-csi/README_zh.md)使用 `e2b.agents.kruise.io/csi-volume-config`。先核对目录标记，再交付工作区。释放时按教程调用 `NodeUnpublishVolume` 后再 `kill()`。

仅在使用旧版 CFS 本机适配服务时，改用下面的创建调用，保留上面的 `connection` 和 `try/finally`。适配服务只接受当前 Key 对应的目录。业务后端需先验证用户对 Agent 的权限。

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

**腾讯云 CFS 用户** 请直接进入 [CFS-CSI 六步部署指南](cfs-csi/README_zh.md)。下方安装命令与连接表用于默认 AWV 方案。

1. 使用尚未安装 OpenKruise Agents 的专用测试集群。准备两个 Ready AMD64 Cube 节点，节点名须与 `kubernetes.io/hostname` 一致。需要 Kubernetes 1.29+、原生 Sidecar、`cube` RuntimeClass、CRD、Webhook、RBAC、PV、挂载及 Pod exec 管理权限。默认方案还需要AWV CSI 控制器和两个节点的 CSI 组件就绪和 `awv-btrfs` 存储类。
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

`setup` 校验 Chart 摘要，部署 Controller、Manager、Gateway，过滤内置公网 Ingress。`run` 会创建测试盘和预热池，执行领取、跨节点重领、回读。它会调整这个测试池的空闲副本位置。只运行到可交付状态或分步排查，见[管理员手册](dynamic-awv/runbook.md)。视频中的本机适配方案使用 [cfs-subpath 命令](cfs-subpath/README_zh.md)。已有专用 Cube 控制面、需要按云上文件系统 ID 配置 CSI 的用户，请从[腾讯云 CFS-CSI 第①步](cfs-csi/README_zh.md)开始，跳过本段默认 AWV 命令。

| 交付项 | AWV 集群内示例（将 NS 换成命名空间） | 外部业务网络示意 |
| --- | --- | --- |
| `E2B_API_URL` | `http://awv-e2b.NS.svc:8081` | `https://api.e2b.example.com` → 适配服务 |
| `E2B_SANDBOX_URL` | `http://sandbox-gateway.NS.svc:7788` | `https://gateway.e2b.example.com` → Gateway |
| Key 与工作区 | 业务 Key、`awv-pool`、`awv-a` 或 `awv-b` | 使用密钥管理服务私下交付 |

管理员在内部 Manager 的 `POST /api-keys` 用管理员 Key 签发业务 Key，`teamName` 指向已存在的业务命名空间。脚本将业务 Key 的摘要与获准 PVC 或目录绑定，详见[签发脚本](dynamic-awv/create_validation_keys.py)。管理员 Key 只留在管理侧。保留 Manager 的访问限制，避免绕过工作区授权。验证用 Key 和证据保存在示例目录的 `.local/$NAMESPACE/`，不要提交。

外部域名仅示意。管理员需另行配置 DNS、TLS、路由和访问控制，保留 SDK 路由头和认证头，并从业务网络复测。CFS 适配服务仅监听本机，实验结束即停止，不能直接作为外部入口。[上游双 URL 指南](https://openkruise.io/kruiseagents/user-manuals/e2b-client#3-external-access-using-e2b-url-parameters)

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

本轮原版 SDK 实测，A 重领前后模板 UID、PVC UID、PV UID 和卷标识一致，节点及 Pod 改变。A 从 41 续写到 42。B 在交接期间写入 **54 条**，全程 59 条重新挂载后逐行一致。该实验主动调整空闲副本，未模拟节点故障。参见[证据与时间窗口](validation.md)。

## 排障

- **PVC 持续 Pending**　先检查 `kubectl -n "$NAMESPACE" describe pvc awv-a` 和 AWV CSI 控制器就绪状态。若供卷事件显示 `CreateVolume` 超时，需等存储服务恢复。此时尚未进入 SDK 领取阶段。
- **403 或 409**　核对 Key 与工作区映射。若卷正在使用或释放，先查原写入方、挂载和登记状态，不要手工清掉登记强行挂盘。
- **等待预热超时**　检查两个节点的镜像、磁盘压力和 SandboxSet 的可用副本，确认指定的两个节点都有对应管理 Pod。
- **挂载或交接失败**　检查适配服务日志、Guest 挂载、AWV CSI 日志和 PV 注解。保留管理组件、PVC 和写入登记，按[管理员手册](dynamic-awv/runbook.md)处理。

## 清理

CFS-CSI 请按[专用池恢复步骤](cfs-csi/OPERATIONS.md)处理。其他方案先停止写入和释放沙箱。确认不再使用这些测试数据后，按 [AWV 清理顺序](dynamic-awv/runbook.md#cleanup)或 [CFS 清理顺序](cfs-subpath/README_zh.md#清理)回收。删除命名空间会连带删除 PVC。PV 使用 `Delete` 时可能回收后端卷，`Retain` 时需要管理员另行处理。

参考 [AGC 工作区](https://cloud.tencent.com/document/product/1814/139243) · [OpenKruise Agents v0.6.0](https://github.com/openkruise/agents/releases/tag/v0.6.0) · [E2B API Key](https://openkruise.io/kruiseagents/user-manuals/api-keys-and-teams#create-api-key)
