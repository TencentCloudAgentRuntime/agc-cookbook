# 在 AGC 上用 OpenKruise Agents 提供 E2B 沙箱

[English](README.md) · [实测记录](validation.md) · [动态挂载 AWV 实验](dynamic-awv/README_zh.md)

在腾讯云 Agent 集群上部署 OpenKruise Agents，用原版 E2B Python SDK 领取预热 Cube 并执行 Python。两个 Agent 并发将订单和结果写入各自的 AWV。Agent A 跨节点挂回原卷并续算时，Agent B 继续写自己的工作区。

## 演示视频

https://github.com/user-attachments/assets/14b37d58-faea-4a04-966c-e3e2a7c50088

[下载 MP4（3:35）](media/openkruise-agents-on-agc-demo.mp4)

视频使用晓伊旁白和中文字幕。**1:57** 开始演示原版 E2B SDK 领取预热 Cube 并挂回已有 AWV，挂载确认后才交付。**2:36** 回放 A 安全解挂到卷进入 `RemoteReady` 的过程，期间 B 在自己的盘上完成 6 次同步写入。

## 方案说明

OpenKruise Agents 通过两份 Helm Chart 部署。Controller 管理 Sandbox、SandboxSet 和预热池。Manager 在 `8080` 提供 E2B 生命周期 API，Gateway 在 `7788` 把命令和文件请求交给 Cube 内的 `agent-runtime`，也称 envd。AGC 用 `runtimeClassName: cube` 提供隔离执行环境。两个 Service 都是 ClusterIP。

示例使用 OpenKruise Agents `v0.6.0`、agent-runtime `v0.3.0` 和 E2B Python SDK `2.50.0`。SDK 运行在集群内，通过 Manager 管理沙箱，通过 Gateway 执行命令和读写文件。验证脚本从 Kubernetes Secret 读取管理员 Key，仅用于为实测签发租户 Key。

通用预热池先启动一个 Cube。持久化路径通过工作区专属的零预热副本模板，把 AWV PVC 挂到 `/workspace`。模板通过 `fsGroup: 1000` 给 envd 执行用户提供工作区写权限。

### 每个 Agent 使用独立工作区

按租户和 Agent ID 绑定专属 SandboxSet 与 AWV PVC。比如 Agent A 挂载 `agent-a-workspace`，Agent B 挂载 `agent-b-workspace`。两个沙箱内部都使用 `/workspace`，分别读写各自的底层卷。采用此方案时，由业务后端校验调用方对 Agent 的权限，再用原版 E2B SDK 请求预先绑定的模板。PVC 引用由模板固定。

同一 Agent 换节点时，保留原 PVC。等旧 Sandbox 和 Pod 消失，并确认 AWV CSI 已解挂，再让新 Cube 挂回这块卷。写入权按工作区协调，Agent A 换节点时，Agent B 可以继续使用自己的盘。ReadWriteOnce 限定卷的可写节点，工作区 Lease 负责协调同一工作区的写入。

验证脚本为每个工作区分别获取 Lease，检查重复获取会被拒绝，并在交接前后验证两个 Agent 的挂载及文件令牌隔离。示例由验证客户端持有 Manager Key。Agent ID 的业务授权由接入方后端实现，Manager Key 本身不会检查工作区 Lease。

固定版本 v0.6.0 的公开 Chart 缺少 `csi` 注入模板，声明该运行时的通用池无法就绪。持久化路径使用标准 PVC。参见[上游按需挂卷说明](https://openkruise.io/kruiseagents/user-manuals/ondemand-volume-mount)和 [AGC 工作区指南](https://cloud.tencent.com/document/product/1814/139243)。

如果多个 Agent 共用预热池，并希望在领取时挂回各自原盘，可用[动态挂载 AWV 实验](dynamic-awv/README_zh.md)。实验使用原版 E2B SDK，并验证两个 Agent 独立用盘时的并发写入和安全解挂。

## 架构图

```mermaid
flowchart LR
    SDK["集群内 E2B Python SDK"] -->|"创建、重连、销毁"| Manager["Sandbox Manager :8080"]
    Manager -->|"根据 SandboxSet 申请沙箱"| K8s["Kubernetes API"]
    Controller["Sandbox Controller"] -->|"管理 Sandbox 和预热池"| K8s
    Controller --> Cold["按需创建的 AGC Cube"]
    Controller --> Warm["预热池中的 AGC Cube"]
    Controller --> A1["Agent A · 节点 1"]
    Controller --> A2["Agent A · 节点 2"]
    Controller --> B1["Agent B · 独立 Cube"]
    SDK -->|"命令和文件"| Gateway["Sandbox Gateway :7788"]
    Gateway -->|"envd :49983"| Cold
    Gateway -->|"envd :49983"| Warm
    Gateway --> A1
    Gateway --> A2
    Gateway --> B1
    A1 -->|"挂载并写入 /workspace"| AWVA["AWV PVC · agent-a-workspace"]
    A2 -->|"节点 1 解挂后挂回原卷"| AWVA
    B1 -->|"挂载自己的 /workspace"| AWVB["AWV PVC · agent-b-workspace"]
```

## 准备环境

- Kubernetes 1.29 或以上，支持原生 Sidecar，具备 `cube` RuntimeClass；至少两个带 `agc.cloud.tencent.com/cube-ready=true` 标签的 Ready AMD64 Cube 节点，目标节点的 AWV CSI Pod 均须 Ready。
- 已有 AWV StorageClass，默认 `awv-btrfs`。示例申请两个 1 GiB RWO PVC。执行账号需要读取节点、PV 和 `kube-system` 中的 AWV CSI 节点日志。
- 一套尚未安装 OpenKruise Agents 的验证集群。安装会创建集群级 CRD、Webhook 和 RBAC，请使用有对应权限的 kubeconfig。
- 本机有 `kubectl`、Helm 3、Python 3.10+、`uv` 和 Make。集群可拉取 Docker Hub 上固定摘要的镜像，或使用下文镜像配置。

### 镜像拉取

Docker Hub 拉取正常时可以直接部署。镜像拉取超时时，将同一 AMD64 镜像复制到 AGC 可达的私有仓库。这里的 `IMAGE_MIRROR` 是含仓库命名空间的前缀。

```sh
export IMAGE_MIRROR='YOUR_REGISTRY/YOUR_NAMESPACE'
crane copy \
  docker.io/openkruise/sandbox-manager@sha256:343901e4cd25a6b7dfff05d2083af26b0f498f543b79fab58047b3054a748187 \
  "$IMAGE_MIRROR/sandbox-manager:v0.6.0"
crane copy \
  docker.io/openkruise/sandbox-gateway@sha256:6f44dc4d5bcd606b4f8989a5bb9133ed066fe46d47ba84f15558db033de4bfa9 \
  "$IMAGE_MIRROR/sandbox-gateway:v0.6.0"
crane copy \
  docker.io/openkruise/agent-runtime@sha256:7d9a1475dd6a9c03b356bc9fe52b0984371d78feaa68f4c562adc14d585b21e9 \
  "$IMAGE_MIRROR/agent-runtime:v0.3.0"
export IMAGE_PULL_CONFIG='/path/to/pull-only-docker-config.json'
```

### 部署

从 Cookbook 仓库根目录运行。设置 `NAMESPACE` 可更改全新验证命名空间。

```sh
export NAMESPACE=agc-openkruise-e2b
make example-setup EXAMPLE=openkruise-agents-on-agc
```

安装脚本校验两份 Chart 的 SHA-256，先部署 Controller，再部署 Manager 和 Gateway。v0.6.0 Chart 的 Controller 在自定义命名空间需要指定 Webhook 证书所在命名空间、选主命名空间和 Controller 服务账号身份。脚本会同步这三项，并过滤 Manager Chart 的 Ingress。SDK 依赖在本机按版本锁定并打包，验证客户端启动后由脚本通过 `kubectl exec` 送入客户端 Pod。

## E2B 业务接入

### 业务方使用原版 SDK

业务后端从集群管理员处拿到以下连接信息。运行位置决定使用集群内还是集群外地址，两种入口的 SDK 参数相同。

| 配置 | 用途 |
| --- | --- |
| `E2B_API_URL` | Manager 的完整 URL，用于创建、重连和销毁沙箱。 |
| `E2B_SANDBOX_URL` | Gateway 的完整 URL，用于 `commands.run` 和文件读写。 |
| `E2B_API_KEY` | 管理员为业务租户签发的 Key，通过业务侧的 Secret 注入。SDK 自动处理各沙箱的 envd 访问令牌。 |
| `E2B_TEMPLATE` | 下方脚本读取的模板 ID，由管理员提供。带盘模板已绑定对应的 AWV，并挂载到 `/workspace`。 |

用 `python -m pip install 'e2b==2.50.0'` 安装 SDK。将表中的值配置到业务进程环境变量中，然后运行以下带盘示例。业务后端应先取得工作区写入权，再创建沙箱。有旧实例时，先等它完成解挂。

```python
import os

from e2b import Sandbox

sandbox = Sandbox.create(
    template=os.environ["E2B_TEMPLATE"],
    timeout=300,
    request_timeout=90,
    metadata={"e2b.agents.kruise.io/create-on-no-stock": "true"},
)
try:
    sandbox.files.write("/workspace/e2b-input.txt", "hello AGC\n")
    sandbox.commands.run("cp e2b-input.txt e2b-result.txt", cwd="/workspace")
    print(sandbox.files.read("/workspace/e2b-result.txt").strip())
finally:
    sandbox.kill()
```

预期输出 `hello AGC`。带盘模板的预热副本数为 0，示例通过 `create-on-no-stock` 按需创建。如果管理员提供的是通用预热模板，使用该模板 ID，省略这项 `metadata`，并将文件路径和工作目录改为 `/tmp` 下的对应位置。沙箱仍在运行时，可用 `Sandbox.connect(sandbox_id)` 接回它。沙箱已经销毁时，等 AWV 解挂完成，再使用该工作区的模板创建沙箱。

### 集群管理员准备并交付连接信息

1. **准备工作区和模板。** 在业务租户的命名空间创建 SandboxSet，带盘任务在模板里绑定该 Agent 的 PVC，并在 `/workspace` 提供可写挂载。示例的 `make example-run` 会为实测创建这些模板。部署后可用 `kubectl -n "$NAMESPACE" get svc sandbox-manager sandbox-gateway` 确认入口，用 `kubectl -n "$NAMESPACE" get sandboxset` 核对模板名。
2. **提供业务运行位置能访问的两个 URL。** 集群内测试使用下表的 ClusterIP Service。本示例已在集群内验证这条路径。

   | 业务运行位置 | `E2B_API_URL` | `E2B_SANDBOX_URL` |
   | --- | --- | --- |
   | 同一集群，示例命名空间为 `agc-openkruise-e2b` | `http://sandbox-manager.agc-openkruise-e2b.svc.cluster.local:8080` | `http://sandbox-gateway.agc-openkruise-e2b.svc.cluster.local:7788` |
   | 集群外，独立配置 HTTPS 接入 | `https://api.e2b.example.com` 路由到 Manager `8080` | `https://gateway.e2b.example.com` 路由到 Gateway `7788` |

   集群外采用上游的双 URL 接法时，为两个主机名配置业务网络可解析的 DNS、到各自 Service 的路由和覆盖两个主机名的 TLS 证书。给 Manager 保留 `api.e2b.example.com` 的 HTTP `Host`，让它默认推导域名后缀。Gateway 入口保留 SDK 的沙箱路由头和认证头。Chart 的 `e2b.domain` 用于生成自带 Ingress 的主机名，本示例的安装脚本会过滤该 Ingress，集群外入口由管理员单独配置。参见 [OpenKruise E2B 双 URL 接入](https://openkruise.io/kruiseagents/user-manuals/e2b-client#3-external-access-using-e2b-url-parameters)。
3. **签发并交付租户 Key。** 管理员在 `X-API-KEY` 请求头中传入管理员 Key，调用 Manager 的 `POST /api-keys`，例如提交 `{"name":"orders-backend","teamName":"agc-openkruise-e2b"}`。将 `teamName` 指向已存在的业务命名空间，通过 Secret 渠道交付响应中的 `key`。给业务方的交接清单包括两个完整 URL、租户 Key、可用模板 ID 和工作目录。最后从业务实际运行的位置，用租户 Key 验证一次创建、执行命令、读回文件和销毁。参见 [OpenKruise API Key 与团队](https://openkruise.io/kruiseagents/user-manuals/api-keys-and-teams#create-api-key)。

## 运行和验收

```sh
make example-run EXAMPLE=openkruise-agents-on-agc
kubectl -n "$NAMESPACE" get sandboxset,sandbox,pod,pvc
```

如果集群的 AWV StorageClass 名称不同，设置 `AWV_STORAGE_CLASS`。每次验证用一个干净命名空间。

脚本先确认冷启动模板中没有运行的 Pod，预热模板中已有一个可领取的 Cube。SDK 上传两份不同的 CSV，在两个沙箱里分别调用 `commands.run`，再通过文件 API 取回 `result.json`。

| 验收项 | 成功条件 |
| --- | --- |
| 冷启动与回连 | 冷启动 Cube 返回 `{"paid": 50}`。重连后仍能读到原结果。 |
| 预热池与隔离 | 预热 Cube 返回 `{"paid": 7}`。领取前后 Pod UID 和主容器 ID 一致，池子补回另一个 Ready Cube。两个沙箱的同路径文件保持独立。 |
| 鉴权与回收 | 错误管理 Key 和另一个沙箱的文件令牌均被拒绝。主动销毁与约定超时都能回收 Sandbox 和 Pod。 |

### 双 Agent 并发、隔离和跨节点接续

| 验收项 | 成功条件 |
| --- | --- |
| 双盘与并发读写 | 两个 Pod 分别挂载不同的 AWV PVC、PV 和卷标识。SDK 客户端的两组读写操作在时间上有重叠，同时使用 `/workspace/result.json`。A 的结果为 `{"paid": 50}`，B 的结果为 `{"paid": 7}`。 |
| 交叉读取 | 两边都能读取自己的标记，在自己的挂载目录中看不到对方的标记。拿任一方的 envd 文件令牌读取另一方沙箱中的文件，Gateway 返回 HTTP 401 或 403。A 重建后再验一次。 |
| A 换节点 | SDK 销毁 A，脚本确认旧 Sandbox 和 Pod 消失，并等到匹配原 Pod UID 和卷标识的 `node_unpublish_done`。新节点挂回同一块 AWV，读回原文件并核对 SHA-256。追加一笔已支付订单后得到 `{"paid": 65}`。 |
| B 继续写入 | 分别在 A 停止前、旧实例解挂后且新实例创建前、申请新实例阶段、A 恢复后，通过 SDK 让 B 写入并读回进度。B 的 Sandbox、Pod UID 和主容器 ID 保持一致。 |

默认记录写入示例目录的 `.local/$NAMESPACE/validation.json`。工作区保存文件，新沙箱启动新进程。Code Interpreter `run_code`、VM 暂停恢复、节点突发故障和公网 HTTPS 均未纳入本次测试。

## 排障

| 现象 | 检查方法 |
| --- | --- |
| Controller 就绪超时 | 查 Controller 日志。若在 `sandbox-system` 请求 Webhook Secret，检查部署脚本为自定义命名空间写入的 `POD_NAMESPACE`、选主参数和服务账号身份。 |
| Gateway 或预热 Cube 无法就绪 | 查 Pod 事件、镜像拉取和 envd 端口 `49983`；预热 Pod 须运行在带 Cube 标签的节点。 |
| 创建成功，命令或文件失败 | 确认 `api_url` 指向 Manager 的 `8080`，`sandbox_url` 指向 Gateway 的 `7788`。从 SDK 获取的 envd 令牌须属于目标沙箱。 |
| 工作区已挂载，但命令无法写入 | 检查卷权限和 envd 执行用户的 UID/GID。示例设置 `fsGroup: 1000`。 |
| 等不到 AWV 解挂 | 查看旧节点的 CSI 日志和卷状态。确认旧写入者已退出且对应卷已安全解挂之前，保留 Lease 和 PVC。 |

## 清理

以下命令用于这次独立验证。先确认命名空间归属，再回收模板和测试环境。

```sh
kubectl -n "$NAMESPACE" delete sandboxset "$NAMESPACE-cold" "$NAMESPACE-warm" \
  "$NAMESPACE-workspace-a" "$NAMESPACE-workspace-b" "$NAMESPACE-workspace-a-resume" --ignore-not-found
kubectl -n "$NAMESPACE" delete sandboxes.agents.kruise.io --all --ignore-not-found
kubectl -n "$NAMESPACE" delete pod e2b-sdk-client --ignore-not-found
helm uninstall agents-sandbox-manager -n "$NAMESPACE" --wait
helm uninstall agents-sandbox-controller -n "$NAMESPACE" --wait
kubectl -n "$NAMESPACE" get pods
```

确认工作区写入者全部退出且 AWV 完成解挂后，再删除命名空间。该操作会删除 PVC。StorageClass 的回收策略为 `Delete` 时，底层卷随之回收。需要保留工作区时，保留它的命名空间和 PVC。

```sh
kubectl delete namespace "$NAMESPACE"
```

卸载 Helm 后会保留 Controller 的 CRD 和 Manager 标记保留的策略 CRD。确认 `agents.kruise.io` 没有其他使用者，且无残余对象后，方可删除本次创建的 CRD。再按需回收独立镜像仓库与本机临时凭据。

参考 [OpenKruise Agents v0.6.0](https://github.com/openkruise/agents/releases/tag/v0.6.0)、[安装文档](https://openkruise.io/kruiseagents/installation) 和 [E2B 接入文档](https://openkruise.io/kruiseagents/user-manuals/e2b-client)。
