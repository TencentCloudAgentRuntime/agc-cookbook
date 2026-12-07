# OpenCode on AGC 验证记录

[中文指南](README_zh.md) · [English guide](README.md)

2026-12-07 在新加坡 AMD64 AGC 测试集群运行双工作区和入口，在广州 AMD64 AGC 测试集群运行原生暂停。两边使用 Cube RuntimeClass 和同一 AMD64 运行时镜像 digest `sha256:903cfcfb48eb4bcfd2d35459a2907efcd8acb7c61d2d58bf324d713ba0692721`，其中 OpenCode 为 v2.4.5、Git 为 2.52.0。主验收使用固定模型响应驱动真实 Shell，开发者操作由 OpenCode Web 完成。

| 验收项 | 结果 |
| --- | --- |
| 双工作区并行 | 通过。A 和 B 从各自 Web 登录、添加真实 Git 目录并并行提交首轮。OpenCode 在各自 Cube 修改 `sum.sh`、运行通过的测试、写 AWV，并分别返回 `OPENCODE_AGC_A_FIRST_42` 和 `OPENCODE_AGC_B_FIRST_42`。工作区分别使用独立 PVC。 |
| 入口副本切换 | 通过。入口两个 Pod 位于不同节点。删除其中一个 Pod 时，从集群内对 B 的 ClusterIP 入口连续发出的 24 个新请求均返回 HTTP 200。 |
| 会话及工作区访问 | 通过。A 和 B 的会话 API 均拒绝匿名访问和对方密码，各返回 HTTP 401。本工作区密码返回 HTTP 200。在 A 的同节点启动竞争 Pod 时，RWOP 调度约束拒绝同时挂载其 AWV。 |
| 计划跨节点接管 | 通过。A 在两个同可用区健康 Cube 节点之间完成两次交接，源 CBS VolumeAttachment 消失，AWV 日志按原 Pod UID 和卷句柄匹配 `node_unpublish_done` 及 `runtime_close_remote_ready`。替换 Pod UID 改变，原 PVC/PV 和文件校验值一致。停止接单至替换 Pod Ready 分别为 30.3 秒和 31.3 秒。 |
| 原会话接续及 B 连续运行 | 通过。A 在原 `sessionID` 继续并追加 `OPENCODE_AGC_A_RESUME_42`，未提交改动保留。A 停止接单期间，B 从原会话执行并返回 `OPENCODE_AGC_B_DURING_42`；B 的 Pod UID 未变化。 |
| 入口不可达时的接管保护 | 通过。临时移除 A 的 Service endpoints 后，接管脚本拒绝操作，A 的源 Pod 与副本数保持原状，B 仍可访问。随后恢复 A 的 Service selector。 |
| 原生暂停和跨节点恢复 | 通过。广州独立 Cube 挂载 AWV，快照经历 `LocalReady` 到 `Ready`，通过 `DifferentNode` 在另一节点恢复，约 103.6 秒到替换 Pod Ready。恢复后的 Pod UID 更新，原 AWV PVC/PV/卷句柄、Guest boot ID、OpenCode 进程及启动标识、代码和结果校验值均一致。浏览器从原会话追加 `OPENCODE_AGC_PAUSE_RESUME_42`，测试再次通过。 |
| Cookbook 复跑 | 通过。新加坡新命名空间从仓库根目录运行 `make example-setup`、`make example-run`，A/B Web 首轮通过，示例的 `make verify` 核对了两份结果及 Git 改动。 |

### 部署中确认的问题

- 新加坡 Cube 直拉 GHCR 超时，同地域私有镜像成功。广州首个 AWV 申请因 provisioner 超时等待，在可用节点使用新申请后成功挂载。
- 原生快照首轮返回 `UnsupportedResources`。控制器移除普通 init 容器时会改变该 Pod 的有效 CPU 上限。将代码准备和 OpenCode 启动放在主容器后，快照和恢复通过。
- 原生暂停在空闲会话执行。此次覆盖健康节点间交接和入口失联时拒绝接管。物理节点关机、真实节点网络分区、故障 fencing 及自动接管需要专用故障环境验证。

### 真实模型验证

- OpenCode Free 对照请求返回 HTTP 429。通过 Cube 内原生 CLI 调用该模型的有界尝试未产出目标结果文件。
- 混元旧接口的模型请求返回模型已下线，需迁移至 TokenHub。真实模型完整修复任务的验收仍待具备可用模型入口后补测。

### 文件回读

```text
A
sum test passed
OPENCODE_AGC_A_FIRST_42
OPENCODE_AGC_A_RESUME_42

原生恢复工作区
sum test passed
OPENCODE_AGC_PAUSE_FIRST_42
OPENCODE_AGC_PAUSE_RESUME_42
```

### 清理

三个测试命名空间和九个测试 PV 已删除，四块临时 CBS 盘在云 API 回读中均已消失。广州测试的两个 PodSnapshot 和一个 PodRestore 记录已删除。两个私有镜像测试命名空间及其运行时仓库已回收。发布清单里的运行时补充了上游 MIT 许可，本地重新构建并核对了 OpenCode、Git 和运行 UID。

### 视频复跑

录制时以独立命名空间重跑仓库根入口，再次验证了 A、B 的 Web 并行任务。A 的本次计划切换耗时 41.1 秒，自停止接单至替换 Pod 就绪。B 在切换期间完成续跑，Pod UID 保持一致。随后从 A 的原会话再次执行测试，原 AWV 上保留首轮和续跑标记。视频展示这次计划切换，原生暂停恢复见上文独立实测。录制使用的命名空间、卷及镜像均已回收。
