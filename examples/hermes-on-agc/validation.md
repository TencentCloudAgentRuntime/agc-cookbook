# Hermes Agent on AGC 验证记录

2026-12-07（北京时间），新加坡 AGC 测试集群，Kubernetes v1.34.1-tke.9，AMD64。Gateway 使用 Cube RuntimeClass，官方 Hermes Agent v0.23.6 镜像固定到 AMD64 digest sha256:1baa7699ef3578af3292b740558f413459adb486b546192367da782877e7d547。awv-btrfs 动态供应 2 GiB ReadWriteOncePod PVC，/opt/data 和 /workspace 由同一个 PVC 提供。测试入口为私有端口转发及带 API Key 的 Runs API。

## 固定模型响应和真实 Cube 执行

| 验证项 | 结果 |
| --- | --- |
| 镜像、启动与数据库 | 官方镜像原样启动，s6 完成初始化后以 UID 10000 运行 Gateway。AWV 上 SQLite 使用 DELETE journal mode，quick_check 返回 ok。 |
| 第一个用户任务 | Runs API 返回 completed 和 Paid total 50。Cube 实际执行命令并生成 summary.csv，文件包含 paid,50。 |
| 跨节点交接 | 旧实例正常停止。源节点 CSI 对旧 Pod UID 和同一卷句柄记录 node_unpublish_done，并对该卷记录 runtime_close_remote_ready。新 Pod 位于另一节点，Pod UID 和 Guest boot ID 均改变，PVC UID 和绑定的 PV 保持一致。 |
| 恢复原会话和文件 | orders.csv、summary.csv 的 SHA-256 一致。同一 session ID 只收到新指令，固定响应模型检查收到了首轮历史消息，并指示 Hermes 读取同一工作区。新 Run 返回 completed，实际文件含 north,42 和 south,8。新的会话也完成了单独一轮。 |
| 实例边界 | A 与 B 在同一节点运行，Guest boot ID、PVC UID 都不同。两个实例均拒绝对方的 API Key 并返回 401。B 看不到 A 的 summary.csv，A 看不到 B 的标记文件。 |
| Cookbook 最终入口 | 在独立空命名空间从根目录执行 make example-setup 和 make example-run。复跑成功，API 返回 50，并从 Pod 读回实际 CSV。最终清单将文件工具写入范围设为 /workspace，首轮和续轮各记录了 terminal、read_file 和 write_file，两个实际产物均与预期一致。 |

两次跨节点验证分别从原验证环境和空命名空间执行。最终文件写入配置也在新命名空间复跑。初始汇总文件 SHA-256 为 5b0b86a2971a37c8f6d43a47283bd9714dc8596b868e2609a8e61871234be543，跨节点前后一致。首轮、续轮和新会话使用独立 Run ID。跨节点试验覆盖有序停机与文件交接。最后一轮复跑过程中，原首选节点出现 DiskPressure，切到另一台 Ready Cube 节点后完成验收。

## 真实模型

测试模型为 Qwen3.5-0.8B Q4_K_M，由 llama.cpp b13043 在集群内提供 Chat Completions。GHCR 拉取超时后使用同 digest 的新加坡私有 TCR 镜像。模型文件按 SHA-256 校验后上传，模型 Service 仅供测试集群内部访问。

| 验证项 | 结果 |
| --- | --- |
| Cube 到真实模型连通 | 从 Cube 调用 health 成功。直接 Chat Completions 返回 HTTP 200 和生成文本。 |
| Hermes 模型上下文要求 | 配置 16,384 tokens 时，Hermes 拒绝发起推理，报最低需要 64,000 tokens。实际把模型服务和 Hermes 配置调整到 65,536，再复跑。 |

| Hermes 单轮推理 | 65,536 tokens 配置下 Runs API 完成推理并报告输入输出 token。回复回显了指令，指令遵循检查未通过。 |
| 文件工具写入范围 | 镜像默认 /opt/data 时，真实模型调用 write_file 写 /workspace/summary.csv 被拒绝。显式设置 HERMES_WRITE_SAFE_ROOT=/workspace 后，真实模型可以通过文件工具生成 CSV。 |
| 自然语言订单任务 | Runs API 返回 completed，文本误报 42，生成的 CSV 含错误行。预期金额为 50，结果验收未通过。给出明确计算命令后，另一次 Run 生成了正确的 paid,50 文件，但达到迭代上限，Runs API 返回 failed。 |

文件工具写入路径的上游说明见 [Hermes File Write Safety](https://hermes-agent.nousresearch.com/docs/user-guide/security#file-write-safety)。

## 范围

工作区和会话恢复覆盖任务完成后的跨节点重建。进行中的任务、VM 内存状态、网络隔离策略、公网入口以及生产多租户需要单独验证。

## 资源回收

验证及复跑命名空间、对应 AWV PV 和临时 TCR 镜像仓库均已回收并核对。已关闭本机端口转发，并移除临时密钥文件。
