# AgentScope on AGC 验证记录

[中文指南](README_zh.md) · [English guide](README.md)

2026-12-10 在新加坡 AMD64 AGC 集群验证。Kubernetes 为 `v1.34.1-tke.9`，AgentScope 为 `2.0.13`，Redis 为 `7.4.12`。工作区以 `cube` RuntimeClass 运行在两台健康的 AMD64 节点，节点位于同一可用区。工作区使用 `awv-btrfs`，Redis 使用 10 GiB CBS 和 AOF。AgentScope 与 Redis 镜像均按 AMD64 摘要部署。

## AgentScope API、双 Cube 和双 AWV

| 验收项 | 实际结果 |
| --- | --- |
| 服务和任务 | Service 健康检查报告 AgentScope 2.0.13、Redis 存储和 Redis 消息总线就绪。两个独立身份分别创建 Agent 和会话，通过 `/chat` 提交修复任务并从 SSE 读取工具事件。 |
| 修复前后 | A、B 均收到 Bash 的 `error → success` 事件。修复前重放订单导致断言 `17 != 10`，修复后两项单测通过。各自的 `result.txt` 经 AgentScope 文件 API 取回并逐字节匹配。 |
| 工作区隔离 | 两个工作区 Pod 均使用 `cube`，各绑定 10 GiB AWV PVC。A、B 的卷身份不同，使用对方的会话和产物地址读取时，A、B 均收到 HTTP 404。 |

## 计划跨节点续跑

| 验收项 | 实际结果 |
| --- | --- |
| 源节点持久化 | A 空闲后关闭工作区，保留原 PVC。脚本确认源 Pod 消失，并在对应源节点 AWV CSI 日志找到匹配的 `node_unpublish_done` 和 `runtime_close_remote_ready`。 |
| A 恢复 | 在同可用区另一台节点重新创建 Cube，Pod UID 更新，PVC UID、PV UID 和 CSI 卷句柄一致。原会话仍含修复结果，续跑再次执行 Bash 并通过两项单测。代码、测试和首轮产物的 SHA-256 一致。 |
| B 持续运行 | A 停用后，B 用原会话完成 Bash 续跑和结果核验，早于 A 工作区重建。B 的 Pod UID 一致。 |
| 首次迁移耗时 | 从发起 A 停用到续跑和校验全部完成为 **91.4 秒**。目标节点首次拉取 139 MB 镜像约用 **51.8 秒**。这是一次冷路径观测。 |

## 干净命名空间复跑

从仓库根目录执行 `make example-setup EXAMPLE=agentscope-on-agc` 和 `make example-run EXAMPLE=agentscope-on-agc`，再执行 `verify` 和 `handoff`。双任务、双向文件拒绝、B 持续运行以及 A 跨节点续跑全部通过。目标镜像已有缓存时，本轮从停用 A 到续跑和校验完成为 **40.5 秒**。

## 模型和恢复范围

固定 OpenAI 兼容响应驱动了实际 API、SSE、Bash、单测、AWV 读写和跨节点接管。申请本轮 TokenHub API 密钥时，`CreateApiKey` 返回 `AuthFailure.UnauthorizedOperation`。真实模型连通、推理和完整工具任务待用获授权的模型验证。

本轮验证的是健康节点间、任务空闲时的计划重建。AGC 原生进程暂停、运行中进程接续、节点突然故障和自动接管均未验收。

## 清理

验证结束后，已回读确认两个测试命名空间、六个测试 PV、两块 Redis CBS 云盘以及临时 TCR 命名空间已回收。
