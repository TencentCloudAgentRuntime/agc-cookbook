# AGC validation / AGC 验证记录

## Environment / 环境

- 2026-12-11, AGC Singapore, Kubernetes v1.34.1-tke.9, two AMD64 Cube nodes.
- OpenSandbox Server, Gateway, Controller, execd and upstream Python SDK at 1.2.0. Charts pinned to upstream commit `62a64f0b48cdd6b410f36e53c74dc7559c87719a`.
- Two independently provisioned 1 GiB AWV claims, `ReadWriteOnce`, `awv-btrfs`, `WaitForFirstConsumer`, and reclaim policy `Delete`. Each namespace owns its `workspace` claim.
- Docker Hub timed out while pulling execd on both nodes. The successful run used a same-region private mirror with the original AMD64 manifest digests for the execution images. Both nodes completed the Cube image pre-pull.

## Initial run / 首轮实测

| Check / 验收项 | Observed result / 实测结果 |
| --- | --- |
| Original SDK / 原版 SDK | Both agents created through `Sandbox.create`. Files, Python commands and termination used the released SDK. A returned 195 and B returned 70. |
| Independent workspaces / 独立工作区 | 同一源节点上得到不同的 PVC UID、PV 和 CSI volume handle。两边并发读写自己的盘，互相看不到对方的标记文件。交叉使用 Gateway 凭据返回 401，使用错误的生命周期 API Key 返回 401，从 B 的 Server 查 A 的沙箱返回 404。 |
| A handoff / A 跨节点接续 | 旧 Pod 消失，零 PVC 使用者，出现匹配旧 Pod UID 和原卷标识的 `node_unpublish_done`，卷进入 `RemoteReady`。目标节点上的新 Pod 和新沙箱复用原 PVC UID、PV 和 CSI volume handle。1 MiB 文件字节一致，Python 读取 195 并写回 200。 |
| B continuity / B 持续写入 | B 的 Pod UID、容器 ID、沙箱 ID 保持一致，零重启。A 解挂阶段确认 9 次写入，解挂后至 A 接续确认前 34 次，接续后 3 次。加上启动时的首笔写入，共回读到 47 个连续序号，与每次 `fsync` 回执一致。 |
| Final release / 最终解挂 | A 的新 Pod 和 B 的原 Pod 均有匹配的 CSI 解挂记录。清理前，两块测试 PVC 仍存在，两块 AWV 都回到 `RemoteReady`。 |

The 1 MiB payload had SHA-256 `fbbab289f7f94b25736c58be46a994c441fd02552cc6022352e3d86d2fab7c83`.

This run covered a planned workspace handoff between healthy nodes in BatchSandbox template mode. The replacement starts a new sandbox and Python process using the original on-disk state. 验证范围为模板模式下两台健康节点之间的计划接续，新节点从原工作区文件继续执行。

## Clean replay / 干净环境复跑

Ran `make example-setup EXAMPLE=opensandbox-on-agc` and `make example-run EXAMPLE=opensandbox-on-agc` with a fresh upstream checkout, a new Python environment, a new namespace pair and two fresh AWVs. Both volumes reached `RemoteReady` after termination. The AMD64 images used the same manifest digests through a private mirror.

从新检出的上游源码和新建的 Python 环境运行 README 的两个 Make 入口。新建两块 AWV 后，复现双盘隔离、A 从 195 接续到 200、B 原沙箱零重启。复跑中，B 分别在 A 解挂阶段、解挂后至接续确认前、接续确认后完成 **9、35、3** 次 `fsync` 写入。加上启动后的首笔写入，共回读 **48** 条连续记录。终止后两块卷均回到 `RemoteReady`。

B acknowledged **9**, **35**, and **3** writes during release, between release and recovery, and after A recovered. The verifier read back **48** sequential records including the initial write.

The two READMEs use identical shell commands. Their links and section anchors resolve, and both Mermaid diagrams render successfully. 两版 README 的命令、相对链接、锚点和 Mermaid 图均已核对。
