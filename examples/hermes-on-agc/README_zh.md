# 在 AGC 上运行 Hermes Agent

[English](README.md) · [实测记录](validation.md)

先让 Hermes Agent 统计订单，再把 Gateway 换到另一台 Cube 节点，在原会话里继续按地区汇总。用户通过 Runs API 看任务状态和回复，并从工作区读取实际生成的 CSV。

## 演示视频

https://github.com/user-attachments/assets/5108990b-ed8f-456a-abe8-bc28499733b2

[下载 MP4（2 分 29 秒）](media/hermes-agent-on-agc-demo.mp4)

视频配有晓伊中文旁白和字幕。从真实 Runs API 提交订单汇总，查看 Cube 内生成的 CSV，再演示跨节点重建后如何回到原会话继续处理。演示使用固定模型响应。

## 方案说明

每个 Hermes 实例用一个常驻 Cube Pod，终端和文件工具在这个 Pod 内执行。独占 AWV PVC 挂载到 `/opt/data` 保存 Hermes 状态，其中的 workspace 子目录同时挂载到 `/workspace` 保存业务文件。Gateway 和工具处于同一实例边界，每个使用者使用自己的实例、PVC 和 API Key。部署将文件工具写入范围设为 `HERMES_WRITE_SAFE_ROOT=/workspace`，供 `write_file` 和 `patch` 使用。示例用带鉴权的本机端口转发访问 API，固定响应模型只提供集群内 Service。 [Hermes 容器部署](https://hermes-agent.nousresearch.com/docs/user-guide/docker) · [Cube 实例隔离](https://cloud.tencent.com/document/product/1814/139345)

## 架构图

```mermaid
flowchart LR
    UserA["使用者 A"] <-->|"Runs API · API Key A"| GatewayA
    UserB["使用者 B"] <-->|"Runs API · API Key B"| GatewayB

    subgraph AGC["同一 AGC 集群"]
        subgraph CubeA["Hermes A · Cube Pod"]
            GatewayA["Hermes Gateway A"] --> ToolsA["本地终端与文件工具"]
        end
        subgraph CubeB["Hermes B · Cube Pod"]
            GatewayB["Hermes Gateway B"] --> ToolsB["本地终端与文件工具"]
        end
        GatewayA -->|"/opt/data"| VolumeA["独占 AWV PVC A"]
        ToolsA -->|"/workspace"| VolumeA
        GatewayB -->|"/opt/data"| VolumeB["独占 AWV PVC B"]
        ToolsB -->|"/workspace"| VolumeB
        GatewayA <-->|"Chat Completions"| Model["可共用的模型服务"]
        GatewayB <-->|"Chat Completions"| Model
    end
```

用现有 Cookbook 入口运行多个实例时，为每个实例设置不同的 `HERMES_NAMESPACE` 和 `HERMES_KEY_FILE`，分别执行下文的部署和运行命令。同一命名空间也可部署多个独立实例。A、B 曾在同一命名空间和同一节点实测，工作文件互不可见，交叉使用 API Key 均返回 `401`。 [实测记录](validation.md#固定模型响应和真实-cube-执行)

## 开始前准备

- AMD64 Agent 集群，具备就绪的 Cube 节点、cube RuntimeClass，以及支持 `ReadWriteOncePod` 的 AWV StorageClass。跨节点验证需要两台可调度的 Cube 节点。
- 本机安装 kubectl、Bash、Python 3.9 或更高版本和 curl。测试账号需要管理独立命名空间及其中的工作负载、ConfigMap、Secret、Service、PVC，并能执行 Pod exec 和 port-forward。跨节点交接可请集群管理员核对源节点 AWV CSI 日志。
- 节点可拉取 Docker Hub 镜像。示例固定 Nous Research v0.23.6 的 AMD64 digest。需要镜像仓库中转时，将 `HERMES_IMAGE` 指向同 digest 的镜像。仓库要求鉴权时，在示例命名空间准备拉取 Secret，并在部署模型和运行端之前设置 `HERMES_PULL_SECRET`。 [上游版本](https://github.com/NousResearch/hermes-agent/releases/tag/v0.23.6) · [AGC 环境要求](https://cloud.tencent.com/document/product/1814/138532)

## 部署并运行第一条任务

在仓库根目录确认 kubeconfig 指向测试集群，再执行以下命令。

```sh
kubectl config current-context
kubectl get runtimeclass cube
kubectl get storageclass awv-btrfs
export HERMES_NAMESPACE="hermes-agc-$(date +%Y%m%d%H%M%S)"
export HERMES_KEY_FILE="$(mktemp)"
make example-setup EXAMPLE=hermes-on-agc
make example-run EXAMPLE=hermes-on-agc
```

客户端会打开本机端口转发，上传一份合成 CSV，再通过 `POST /v1/runs` 提交任务。记下输出中的 session ID。成功时，Runs 状态是 completed，回复显示已支付金额 50，入口还会读回 `/workspace/summary.csv` 并核对 paid,50。演示模型对两条指定指令返回固定工具调用。Hermes 在 Cube 内用 terminal 计算，再用文件工具写入并校验结果。 [Hermes Runs API](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server#runs-api-streaming-friendly-alternative)

使用需鉴权的镜像仓库时，先创建示例命名空间并加上 `app.kubernetes.io/part-of=hermes-agc-validation` 标签，再创建拉取 Secret 并运行 setup。需要指定首台节点时，在 setup 前设置 `HERMES_NODE_HOSTNAME`。

## 换节点后继续会话

1. 记录源 Pod 的名称、节点、UID，保存 PVC UID、PV 和两个文件的 SHA-256。选择另一台 Ready 的 AMD64 Cube 节点，记下其 `kubernetes.io/hostname` 标签值。

   ```sh
   kubectl -n "$HERMES_NAMESPACE" get pods -l app=hermes-a -o wide
   SOURCE_POD=$(kubectl -n "$HERMES_NAMESPACE" get pod -l app=hermes-a -o jsonpath='{.items[0].metadata.name}')
   kubectl -n "$HERMES_NAMESPACE" get pod "$SOURCE_POD" -o jsonpath='{.metadata.uid}{"\n"}'
   kubectl -n "$HERMES_NAMESPACE" get pvc hermes-a -o jsonpath='{.metadata.uid}{" "}{.spec.volumeName}{"\n"}'
   kubectl -n "$HERMES_NAMESPACE" exec "$SOURCE_POD" -c hermes -- sha256sum /workspace/orders.csv /workspace/summary.csv
   ```

2. 正常停止旧 Pod。确认源 AWV CSI 中匹配旧 Pod UID 和卷句柄的 `node_unpublish_done`，以及同一卷的 `runtime_close_remote_ready` 两项均已出现。

   ```sh
   kubectl -n "$HERMES_NAMESPACE" exec "$SOURCE_POD" -c hermes -- sync
   kubectl -n "$HERMES_NAMESPACE" scale deployment/hermes-a --replicas=0
   kubectl -n "$HERMES_NAMESPACE" wait --for=delete "pod/$SOURCE_POD" --timeout=120s
   ```

3. 在第二台节点重新启动。确认节点和 Pod UID 已变化，同一 PVC 和原文件哈希保持一致。

   ```sh
   export TARGET_HOSTNAME=REPLACE_WITH_SECOND_NODE_HOSTNAME
   python3 examples/hermes-on-agc/deploy.py runtime hermes-a \
     --namespace "$HERMES_NAMESPACE" --node "$TARGET_HOSTNAME"
   kubectl -n "$HERMES_NAMESPACE" rollout status deployment/hermes-a --timeout=240s
   kubectl -n "$HERMES_NAMESPACE" get pods -l app=hermes-a -o wide
   kubectl -n "$HERMES_NAMESPACE" get pvc hermes-a -o jsonpath='{.metadata.uid}{" "}{.spec.volumeName}{"\n"}'
   kubectl -n "$HERMES_NAMESPACE" exec deploy/hermes-a -c hermes -- sha256sum /workspace/orders.csv /workspace/summary.csv
   ```

4. 在一个终端打开新的端口转发。在另一个终端用首轮的 session ID 继续。客户端只提交新指令，Hermes 从 AWV 中加载原会话。新 CSV 应包含 north,42 和 south,8。

   ```sh
   kubectl -n "$HERMES_NAMESPACE" port-forward --address=127.0.0.1 deployment/hermes-a 18642:8642
   ```

   ```sh
   export SESSION_ID=REPLACE_WITH_FIRST_RUN_SESSION_ID
   python3 examples/hermes-on-agc/task.py regions --session "$SESSION_ID" --key "$HERMES_KEY_FILE"
   kubectl -n "$HERMES_NAMESPACE" exec deploy/hermes-a -c hermes -- cat /workspace/by-region.csv
   ```

## 排障与清理

| 现象 | 检查 |
| --- | --- |
| Pod 一直 Pending 或初始化 | 看 Pod 事件，确认 Cube 节点选择、AWV PVC 和镜像拉取。等 Gateway 就绪探针通过后再转发端口。 |
| 文件工具提示写入路径被拒绝 | 检查 Deployment 是否传入 `HERMES_WRITE_SAFE_ROOT=/workspace`，目标是否在 /workspace 下。 |
| API 返回 HTTP 401 | 确认 API Key 文件属于正在访问的实例。 |
| 重建后卷无法挂载 | 检查旧 Pod 是否删除，并按同一卷句柄核对源节点交接日志。 |
| 第二轮读不到上一轮 | 确认首个 Run 完成，复用它的 session ID，并核对重建后的 PVC UID。 |

本例验证已完成任务后的会话和文件接续。运行中任务续跑、内存快照、公网入口及生产级多租户留待单独验收。

完成后关闭端口转发并回收示例资源。存储类的回收策略为 Delete 时，工作区数据会随卷删除。

```sh
make -C examples/hermes-on-agc cleanup
```
