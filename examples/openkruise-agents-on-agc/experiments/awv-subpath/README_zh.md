# 一块 AWV 分给两个沙箱的边界

[English](README.md) · [主教程](../../README_zh.md)

2026-12-14 在 AGC 上用一块 1 GiB RWO AWV、AWV CSI 0.0.16 验证。Kubernetes 的 `subPath` 选择目录，卷的节点归属仍由整个 AWV 决定。

| 测试 | 观察 |
| --- | --- |
| 两个普通 Cube Pod 同节点，分别声明不同的 `subPath` | A 就绪，B 的第二次 CSI 发布返回 `AlreadyExists` |
| 两个普通 Cube Pod 不同节点 | 观察 32 秒，B 未就绪。请求删除 B 后释放 A，后台发布才继续。45.039 秒的 placement 等待受人为释放时机影响 |
| 同节点只挂一次，管理 Pod 分发子目录 | 两个预热 Cube 各写 24 行同名文件。A 释放目录的 6.198 秒里，B 完成 31 次同步写入 |
| 两者均释放，整卷回到 `RemoteReady` | 另一节点新 Cube 挂回原盘，文件摘要和 B 的 145 行均匹配 |

第三项使用特权管理组件。A 解除目录绑定时整卷仍服务 B。只有最后一个使用者退出，才能释放整卷并在另一节点挂回。这组实验没有实现一块 AWV 在两台机器并发写入。

共用模板、独立调度和迁移时选[每个 Agent 一块 AWV](../../dynamic-awv/README_zh.md)。多个节点共享一个文件系统时选 [CFS 分目录](../../cfs-subpath/README_zh.md)。
