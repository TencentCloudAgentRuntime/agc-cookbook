# Multica on AGC 验证记录

2026-12-03，新加坡 AGC 测试集群，Kubernetes v1.34.1-tke.9，AMD64。Multica Helm Chart `0.14.0`，OpenCode `1.19.6`，Cube RuntimeClass `cube`。执行端使用单副本 `Recreate` Deployment，并将 Home 与工作目录放在 `awv-btrfs` 的独占 PVC 上。

## 通过的检查

| 检查 | 实测结果 |
| --- | --- |
| 服务启动 | Multica Web 返回 HTTP 200。API `/healthz` 的数据库和迁移检查均为 `ok`。测试账号登录成功，并创建工作区和短期 Runtime PAT。 |
| Issue 触发、代码执行与回写 | `AGC-6` 通过 Issue 评论 `@` Agent 触发。Cube 中的 OpenCode 执行 Bash，写入 `answer-fixture.txt` 并用 `grep` 校验 `42`。Run 在 17:39:39 完成，工具输出和 Agent 回复都含 `MULTICA_AGC_FIXTURE_42`。 |
| 跨节点重建 | 旧、新 Pod 位于不同节点，Pod UID 和 Cube Guest 启动标识均变化。AWV PVC UID、Multica daemon ID 和 Runtime ID 均保持一致，重新注册后可读取 `answer-fixture.txt` 中的 `42`。 |
| 重建后继续接单 | `AGC-7` 仍由原 Agent 和 Runtime 执行，生成并校验 `answer-rebuilt.txt`。Run 在 17:40:34 完成，工具输出和 Agent 回复都含 `MULTICA_AGC_REBUILT_42`。 |
| Cookbook 入口复跑 | 使用仓库中的构建脚本生成镜像并执行根目录的 `make example-setup`、`make example-run`。`AGC-8` 在 17:45:42 完成，`answer-packaged.txt`、Bash 输出和 Agent 回复均通过核对。 |
| 同节点执行边界 | 两个 Cube Pod 落在同一节点，Guest 启动标识与 PVC UID 各自独立。两个执行端分别写入标记文件，均无法看到对方文件。通过各自的测试凭据执行 `git ls-remote` 时，本组测试引用可读，跨组请求的应用层鉴权拒绝访问。 |

两次通过的 Issue 使用随附的固定模型响应服务，均实际运行了 Multica daemon、OpenCode、Bash 和 Cube 工作区。验收同时检查了 Run 状态、工具输出、Agent 评论和 PVC 上的文件。两次 Run 的 Runtime ID 均为 `08711ef7-feb9-48d7-944d-71e1075dfda8`。执行 Pod 的跨节点重建发生在第一条 Run 完成后。

## 部署中发现的问题

- 测试集群节点拉取 GHCR 的 Multica 镜像时连接超时。将上游 AMD64 镜像同步到同地域私有 TCR 并核对 digest 后，两个 Deployment 就绪。Chart 默认 5 GiB 附件卷低于该环境的 CBS 最小容量，调整至 10 GiB 后绑定成功。
- 集群内的 llama.cpp 和 Qwen3.5 0.8B 通过了单轮真实推理。Codex CLI `0.173.0` 在真实 Issue 中领取任务并执行了 `multica issue get`，随后本地 Responses 服务拒绝了续轮请求。OpenCode 调用同一模型的 Chat Completions 接口时产生了回复，但一次运行只回显了命令，PVC 上未发现目标文件，因此真实模型试验未通过任务验收。
- 固定响应测试覆盖任务触发、Sandbox 内工具执行、文件持久化和回写。真实业务仓库、企业模型的任务质量、集群网络隔离、运行中任务续接和每 Run 独立 Cube 需要单独验收。

## 清理结果

集群的准入策略要求先清空 Pod，再删除命名空间。按此顺序清理后，本次测试的 Kubernetes 命名空间和 4 个 PV 均已确认不存在；私有 TCR 测试命名空间及其 5 个仓库已回收。

[返回 Cookbook](README_zh.md)
