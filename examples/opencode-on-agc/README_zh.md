# 在 AGC 上运行多副本 OpenCode

[English](README.md) · [验证记录](validation.md)

## 演示视频

https://github.com/user-attachments/assets/dc5a1fe0-892f-4c7b-94f1-47612d488f66

[下载 MP4（1 分 46 秒）](media/opencode-on-agc-demo.mp4)

视频使用晓伊中文旁白和字幕，展示 A、B 两个工作区并行执行，以及 A 跨节点切换后继续使用原会话和原工作区。演示使用固定模型响应。

两个开发者可以从 Web 同时让 OpenCode 修复各自仓库里的失败用例。工作区 A 切换节点时，B 可以继续执行任务。A 恢复后，从原地址进入原会话，接着处理未提交的代码。

## 方案说明

- **入口双副本。** 私有 ClusterIP Service 将流量分发到两个 Caddy Pod。两个端口分别指向固定工作区，入口副本之间无需同步应用状态。示例通过本机端口转发访问。
- **工作区并行。** A、B 各运行一个 OpenCode V2 服务端和一套凭据。Shell 在对应 Cube 中执行。每个工作区的 CBS 保存 SQLite 会话数据，AWV 保存 Git 仓库和结果。同一工作区由一个 Cube 写入，容量通过增加独立工作区扩展。
- **同区计划接管。** 接管脚本在源、目标节点健康且 OpenCode 会话空闲时运行。它先让源 Pod 退出，核对 CBS 解绑与 AWV CSI 的解挂及远端持久化，再在另一节点启动副本。节点失联时，需要先取得源实例已失去写权限的证据，再执行接管。[OpenCode Shell 工具](https://opencode.ai/docs/tools/) · [AgentWorkspaces](https://cloud.tencent.com/document/product/1814/139243) · [CBS 可用区约束](https://cloud.tencent.com/document/product/457/67078)

### 架构图

```mermaid
flowchart LR
    Dev["开发者 Web"] --> Entry["私有 Service"]
    Entry --> Edge["Caddy × 2"]
    Edge -->|"工作区 A"| A["Cube A · OpenCode"]
    Edge -->|"工作区 B"| B["Cube B · OpenCode"]
    A --> DataA[("A 的 CBS 会话卷和 AWV 代码卷")]
    B --> DataB[("B 的 CBS 会话卷和 AWV 代码卷")]
    A --> Model["模型服务"]
    B --> Model
    Handoff["计划接管脚本"] -. "源实例退出与卷交接" .-> NewA["另一节点 · Cube A′"]
    NewA -. "重新挂载" .-> DataA
```

## 环境准备

准备至少两台同可用区的 AMD64 Cube 节点及可用的 `cube` RuntimeClass。每个工作区需要一个支持 `ReadWriteOnce` 的 CBS StorageClass 和一个支持 `ReadWriteOncePod` 的 AWV StorageClass，各申请 10 GiB。节点应能拉取应用、模型示例和入口镜像。接管脚本需要读取 Node、PV、VolumeAttachment 和源节点的 AWV CSI 日志，并管理示例命名空间中的 Deployment 和 Lease。

示例固定 OpenCode v2.4.5 和 Git 2.52.0。Dockerfile 从发布镜像复制 OpenCode 到含 Git 的运行时，保留[上游 MIT 许可](LICENSE-opencode.txt)，并以 UID 1000 运行。请将构建结果推送到集群可达的镜像仓库，记录返回的镜像 digest。[OpenCode v2.4.5](https://github.com/anomalyco/opencode/releases/tag/v2.4.5)

```sh
export RUNTIME_REPO='<registry>/<namespace>/opencode-runtime'
docker build --platform linux/amd64 -t "$RUNTIME_REPO:2.4.5" examples/opencode-on-agc
docker push "$RUNTIME_REPO:2.4.5"
export OPENCODE_RUNTIME_IMAGE="$RUNTIME_REPO@sha256:<digest>"
export CBS_STORAGE_CLASS='<same-zone-cbs-class>'
export AWV_STORAGE_CLASS=awv-btrfs
export OPENCODE_NAMESPACE="opencode-example-$(date +%s)"
```

私有镜像需要先在该命名空间创建拉取 Secret，并设置 `OPENCODE_PULL_SECRET`。同地域镜像可通过 `OPENCODE_FIXTURE_IMAGE` 和 `OPENCODE_EDGE_IMAGE` 指定。可用 `OPENCODE_NODE_A` 和 `OPENCODE_NODE_B` 指定首版工作区的源节点。默认使用集群内的固定响应模型服务复现 Shell 调用。接入真实模型时，通过 `OPENCODE_CONFIG_FILE` 提供 OpenCode V2 配置，通过 `OPENCODE_MODEL_SECRET` 引入模型环境变量，并设置 `OPENCODE_USE_FIXTURE=0`。[OpenCode 模型配置](https://opencode.ai/docs/providers/)

## 部署并运行第一条任务

从仓库根目录执行。

```sh
make example-setup EXAMPLE=opencode-on-agc
kubectl -n "$OPENCODE_NAMESPACE" get pods,pvc
make example-run EXAMPLE=opencode-on-agc
```

进入 A 的 `http://127.0.0.1:19401/` 和 B 的 `http://127.0.0.1:19402/`。在各自的浏览器配置中选择 **使用密码**，输入运行命令显示的对应密码文件内容。添加项目 `/workspace/repo`，在新会话分别发送下列消息。

| 工作区 | 消息 | Web 和文件中应出现 |
| --- | --- | --- |
| A | `OPENCODE_AGC_A_FIRST 修复加法并执行测试。` | `OPENCODE_AGC_A_FIRST_42` |
| B | `OPENCODE_AGC_B_FIRST 修复加法并执行测试。` | `OPENCODE_AGC_B_FIRST_42` |

```sh
make -C examples/opencode-on-agc verify
```

## 跨节点接续

保留 A 的浏览器会话地址，等待 A 的任务结束。选择与 A 当前节点同可用区的另一台健康 Cube 节点。

```sh
cd examples/opencode-on-agc
python3 handoff.py "$OPENCODE_NAMESPACE" a '<target-node>' \
  --endpoint http://127.0.0.1:19401 \
  --password ".state/$OPENCODE_NAMESPACE/a.password"
```

A 停止接单期间，B 可在原会话发送 `OPENCODE_AGC_B_DURING 重新运行测试。`。A 就绪后，刷新原会话并发送 `OPENCODE_AGC_A_RESUME 重新运行测试并追加结果。`。核对 A 的 `demo-result.txt` 同时保留首条与续跑标记，且 Git 工作树上的修改仍在。

入口副本切换可通过集群内客户端访问 `opencode-entry:8082` 验证。本机的 `kubectl port-forward` 绑定到一个具体入口 Pod，切换该 Pod 后重新运行转发即可。

## Cube 原生暂停与跨节点恢复

在支持 `PodSnapshot` 和 `PodRestore` 的集群上，选择独立测试命名空间并设置 `OPENCODE_MODE=checkpoint`，再运行相同的 setup 和 run 命令。此模式使用独立 Cube Pod，将会话数据留在 Cube 私有文件系统，同时将代码挂到 AWV。连接私有 Web，给 `/workspace/repo` 提交 `OPENCODE_AGC_PAUSE_FIRST 修复加法并执行测试。`，等到 `OPENCODE_AGC_PAUSE_FIRST_42` 且会话空闲。

```sh
cd examples/opencode-on-agc
python3 checkpoint.py "$OPENCODE_NAMESPACE" opencode-pause pause-workspace \
  opencode-vm-pause opencode-resumed
```

脚本等待快照发布、源 AWV 释放，再通过 `DifferentNode` 恢复。恢复完成后重开转发，从原会话发送 `OPENCODE_AGC_PAUSE_RESUME 继续测试并追加结果。`。复核原会话、进程启动标识、PVC/PV 和文件校验值。该测试使用测试凭据和私有快照存储。

## 排查和清理

- 镜像拉取超时，检查镜像仓库连通性及拉取 Secret，必要时使用同地域镜像仓库。
- PVC 长时间等待时查看 PVC 和 Pod 的事件。先核对 CBS 可用区及 AWV provisioner，再尝试新的测试申请。
- 接管停在卷交接时，核对源节点的 CSI 记录和 CBS VolumeAttachment，确认工作区写权已经释放。
- 结束转发。在专用测试命名空间中，先记录需保存的文件及 PV 标识；如运行了快照测试，先删除测试 PodRestore 和 PodSnapshot，等该命名空间的 Pod 全部退出，再删除命名空间。按 PV 回收策略检查底层卷，清理本地密码文件和为试验创建的私有镜像。
