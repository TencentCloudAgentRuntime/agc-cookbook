# 在 AGC 上运行 AgentScope Service

[English](README.md) · [验证记录](validation.md)

将 AgentScope 2.0.13 的 API、会话和工具执行分开部署。两个用户各提交一条订单去重修复任务。每个会话首次执行工具时创建独立的 Cube 和 AWV。任务先触发单测失败，再修改代码并通过测试。随后将 A 的工作区迁到另一台节点，在原会话里重跑测试。B 在迁移期间继续使用自己的工作区。

## 演示视频

https://github.com/user-attachments/assets/9d978cdc-88fb-434b-913e-946bbd22c071

[下载 MP4（2:15）](media/agentscope-on-agc-demo.mp4)

视频使用晓伊中文旁白和中文字幕，取材自 AGC 实测记录。两个 Cube 分别通过各自的 AWV 修复订单去重问题。A 换节点后沿用原会话和原 AWV，B 在迁移期间继续运行。演示使用固定模型响应。

## 方案说明

AgentScope Service 负责接收任务、调用模型和推送 SSE 事件。Redis 将会话及事件状态写入 CBS 数据盘。临时 Cube 通过 AWV 把项目文件保存到 `/workspace`。Cube 重建后，原会话上下文来自 Redis，原项目文件来自 AWV。这让服务能在工作区空闲后回收执行实例，并按需重新挂载原工作区。

[app.py](app.py) 沿用 AgentScope 的 `K8sWorkspaceManager` 和 `K8sWorkspace`，配置 `PER_SESSION`，在创建工作区 Pod 时设置 `runtimeClassName: cube` 和非 root 运行。AgentScope 经 Kubernetes API 执行 Bash 和传输文件。镜像预装 Python 依赖和工作区内部网关，工作区无需出网安装依赖。空闲回收保留 PVC。适配器使用 2.0.13 的私有扩展点，升级时需要重新验收工作区创建、命令执行及恢复。

示例通过私有 Service 和本地端口转发访问。A、B 使用独立测试令牌，服务从令牌确定用户身份。模型接口提供固定响应，仅用于产生本示例的工具调用。测试会话预先允许 Bash 在独立 Cube 中执行。迁移由独立操作员令牌触发，调度覆盖保存在服务进程内，迁移期间保持服务在线。一套示例运行一个 AgentScope Service 副本。

## 架构图

```mermaid
flowchart LR
    Client["测试客户端 A 和 B"] -->|"私有 API 与 SSE"| Service["AgentScope Service"]
    Service -->|"会话与消息总线"| Redis["Redis · AOF"]
    Redis --- CBS[("CBS")]
    Service -->|"OpenAI 兼容接口"| Fixture["固定响应模型"]
    Service -->|"创建 Pod / PVC、执行命令、传输文件"| K8s["Kubernetes API"]
    K8s --> A["A 的 Cube"]
    K8s --> B["B 的 Cube"]
    A --- AWVA[("A 的 AWV")]
    B --- AWVB[("B 的 AWV")]
    K8s -.->|"源卷确认持久化后重建"| AR["A 的 Cube · 同可用区另一节点"]
    AR --- AWVA
```

## 环境准备

- AMD64 AGC 集群，包含 `cube` RuntimeClass、AWV StorageClass（默认 `awv-btrfs`）和一条可用的 CBS StorageClass。
- 同一可用区的两台健康 Cube 节点，用作源节点和目标节点。使用管理员 kubeconfig，可以管理独立命名空间和示例 RBAC，且能读节点及 `kube-system` 中的 AWV CSI 节点日志。
- 可被集群拉取的镜像仓库。本机安装 `kubectl`、Python 3.10+、Make、`uv` 和 Docker Buildx。下面用 `crane` 复制官方 Redis 的 AMD64 镜像。

在仓库根目录设置环境变量。将占位文本替换成自己的值。

```sh
export NAMESPACE=agentscope-on-agc
export DEMO_STATE="$HOME/.local/share/agentscope-on-agc"
export CBS_STORAGE_CLASS='YOUR_CBS_STORAGE_CLASS'
export CUBE_SOURCE_NODE='YOUR_FIRST_CUBE_NODE'
export CUBE_TARGET_NODE='YOUR_SECOND_CUBE_NODE'
export CUBE_TARGET_NODES="$CUBE_SOURCE_NODE,$CUBE_TARGET_NODE"
export IMAGE_REPO='YOUR_REGISTRY/YOUR_NAMESPACE'
export APP_IMAGE="$IMAGE_REPO/agentscope:2.0.13"
export REDIS_IMAGE="$IMAGE_REPO/redis:7.4.12"
kubectl get nodes -l 'agc.cloud.tencent.com/cube-ready=true,kubernetes.io/arch=amd64' \
  -L topology.kubernetes.io/zone
```

### 构建镜像

`prepare-image.sh` 把固定版本的 Linux AMD64 Python 依赖和网关脚本放到独立构建目录。构建机可以使用 ARM，Buildx 需支持 `linux/amd64`。已有样例镜像时，可直接给 `APP_IMAGE` 和 `REDIS_IMAGE` 赋值。部署前也可用摘要引用替换标签。

```sh
build_root="$(mktemp -d)"
sh examples/agentscope-on-agc/prepare-image.sh "$build_root/context"
docker buildx build --platform linux/amd64 --push -t "$APP_IMAGE" "$build_root/context"
crane copy \
  docker.io/library/redis@sha256:db5f4f7bb77caf012de2902f3b4667ff020a9e6b67e4216a027b58f72ba90eb4 \
  "$REDIS_IMAGE"
```

### 部署和访问

创建用于此示例的全新命名空间。若镜像仓库要求认证，先在该命名空间创建镜像拉取 Secret，再设置 `IMAGE_PULL_SECRET` 为它的名字。

```sh
kubectl create namespace "$NAMESPACE"
kubectl label namespace "$NAMESPACE" app.kubernetes.io/part-of=agentscope-on-agc
make example-setup EXAMPLE=agentscope-on-agc
make example-run EXAMPLE=agentscope-on-agc
make -C examples/agentscope-on-agc access
```

保持端口转发进程运行。在另一个终端（使用同样的环境变量）访问 `http://127.0.0.1:18091/health`，确认 `status` 为 `ok`。部署脚本在 `DEMO_STATE` 生成测试令牌和运行记录，复跑时应使用专用目录并限制访问权限。

## 运行第一条任务

```sh
make -C examples/agentscope-on-agc verify
kubectl -n "$NAMESPACE" get pods -l agentscope.workspace=true -o wide
kubectl -n "$NAMESPACE" get pvc
```

脚本并行提交 A、B 的任务，通过 SSE 验证 Bash 的两次执行。第一次单测暴露订单重复计费（17 对 10），第二次在修复后通过。两个客户端从各自会话的文件接口取回 `result.txt` 并逐字节核对。集群中应有两个 Cube 工作区、两个独立的 AWV PVC 和一个 Redis PVC。首次拉取镜像需等待。

### 计划跨节点续跑

```sh
make -C examples/agentscope-on-agc handoff
```

脚本先验证两边访问另一方产物均被拒绝，再停用空闲的 A 工作区并保留其 PVC。B 用原会话重跑任务。脚本在源节点上确认 A 的旧 Pod 消失，AWV CSI 报告 `node_unpublish_done` 和 `runtime_close_remote_ready`，才向 A 的原会话提交续跑。成功时，A 的节点与 Pod UID 改变，PVC UID、PV UID、卷句柄以及代码、测试和首轮产物的 SHA-256 一致。B 的 Pod UID 保持一致。验收结果写入 `$DEMO_STATE/handoff.json`。

## 排障

| 现象 | 检查方法 |
| --- | --- |
| Service 未就绪 | 检查 `kubectl -n "$NAMESPACE" logs deployment/agentscope` 和 Redis 日志。确认镜像拉取权限，CBS PVC 已绑定。 |
| 首条任务等待或失败 | `describe` 对应 Cube Pod 和 AWV PVC，检查节点标签、可用区、存储配额及镜像拉取。在 `DEMO_STATE` 查看 SSE 事件。首次调度期间，两个工作区可能依次初始化。 |
| 找不到卸载或持久化信号 | 让 A 保持停用状态，检查源节点健康、CSI 日志权限及卷状态。确认持久化后再向 A 的会话发起工作区恢复。 |
| 目标 Pod 调度失败 | 检查两台节点的 Cube 标签及可用区，并核对原 PV 的拓扑约束。 |

## 清理

结束端口转发。要销毁本示例的数据，先记录该命名空间的 PV 名称和回收策略。若 CBS 使用 `Retain`，应在删除命名空间前核对 Redis PV 的 `claimRef` 和卷句柄，再将这个测试 PV 的回收策略设为 `Delete`，或按管理员流程回收对应云盘。

```sh
kubectl -n "$NAMESPACE" get pvc
kubectl delete namespace "$NAMESPACE"
kubectl delete clusterrolebinding "${NAMESPACE}-read-namespace"
kubectl delete clusterrole "${NAMESPACE}-read-namespace"
```

确认测试 PV 及云盘回收后，回收独立测试镜像和拉取凭据，删除本地测试令牌和构建目录。

参考 [AgentScope 2.0.13](https://github.com/agentscope-ai/agentscope/releases/tag/v2.0.13)、[K8sWorkspace 源码](https://github.com/agentscope-ai/agentscope/blob/v2.0.13/src/agentscope/workspace/_k8s/_k8s_workspace.py) 和 [AGC AWV 文档](https://cloud.tencent.com/document/product/1814/139243)。
