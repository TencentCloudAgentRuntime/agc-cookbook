# Open WebUI on AGC 验证记录

[中文指南](README_zh.md) · [English guide](README.md)

2026-12-08 在新加坡 AMD64 AGC 上验收双终端及计划跨节点接管，在具备快照控制器的广州 AMD64 AGC 上验收原生暂停及跨节点恢复。WebUI 为 `v0.14.0-slim`，Open Terminal 为 `0.19.0-openshift`。两个地区用私有镜像复制，镜像摘要与上游 AMD64 制品一致。

## 双终端与双 AWV

| 验收项 | 结果 |
| --- | --- |
| 浏览器任务与文件 | 通过。A、B 用不同普通账号从浏览器选择各自 Terminal，通过 WebUI 文件代理上传 CSV，在聊天提交任务。固定模型发出真实 `run_command` 和 `read_file` 调用，两个 Cube 分别读写自己的 AWV。浏览器通过 WebUI 文件接口逐字节核对结果。A 得到 `books,12` 和 `stationery,4`，B 得到 `books,12` 和 `stationery,2`。另在 B 的文件面板下载 `summary.csv`，落盘字节与预期一致。 |
| 用户和终端隔离 | 通过。两名普通用户分别只看见自己的一条机器连接，对方文件接口返回 HTTP 404。终端服务接受自己的服务密钥并拒绝对方密钥，返回 HTTP 401。未获授权的集群内测试 Pod 无法连接两个 Terminal，WebUI 可访问。两块 AWV 的 PVC 分别绑定。 |
| 计划跨节点接管 | 通过。A 等待源 AWV 卸载和持久化后迁到另一台健康 Cube 节点。替换 Pod 使用新的 UID，原 AWV 身份及 `sales.csv`、`summary.csv` 校验值一致。停止接单至替换 Pod 就绪约 **26.6 秒**。A 在原聊天再次完成工具调用。 |
| B 连续运行 | 通过。A 停止接单后启动 B 的浏览器续跑，B 在替换 A 就绪前完成同一聊天内的命令和 CSV 校验，B 的 Pod UID 保持一致。 |
| 干净命名空间复跑 | 通过。从仓库根目录执行 `make example-setup`、`make example-run`，按同一入口重新配置账号和模型。A、B 分别通过浏览器任务和 CSV 字节比对，双向访问继续被拒绝。 |

录制复跑修正了示例模型对 WebUI 自动后续消息的识别。A、B 各执行一次汇总并返回正确 CSV。A 再次在新加坡同可用区完成计划接管，约 **22.0 秒**。B 在替换 A 就绪前完成任务，A 在原聊天继续使用原 AWV。

## 原生暂停与跨节点恢复

新加坡测试集群未注册本例所用的 `PodSnapshot` 和 `PodRestore`。广州独立的 AWV 工作区使用稳定 Terminal Service，WebUI 聊天和配置留存在 CBS。

| 验收项 | 结果 |
| --- | --- |
| Pause 与 DifferentNode | 通过。VM 快照经 `Capturing`、`LocalReady`、`Ready`，再通过 `DifferentNode` 恢复。源快照提交至目标 Pod 就绪并完成校验约 **48.3 秒**。目标 Pod 的节点和 UID 均改变。 |
| 文件和进程连续性 | 通过。原 AWV 的 PVC UID、PV UID 和卷句柄一致。Guest boot ID、容器 PID 1 启动标识以及输入、输出、探针文件的 SHA-256 一致。原探针进程保留已打开的文件描述符，恢复后从偏移 6 继续读取到 `retained-descriptor`。 |
| 原聊天可继续 | 通过。用暂停前的聊天 ID 再提交任务。恢复后的同一 Terminal Service 正常接收工具调用，并返回与首轮一致的 CSV 字节。 |

首次广州 AWV 申请多次返回 `CreateVolume DeadlineExceeded`。新的独立 claim 绑定成功。给首次分配临时设置的 hostname selector 与 DifferentNode 约束发生冲突；以原 claim 创建未固定 hostname 的独立 Pod 后，重新提交暂停和恢复通过。

## 验证范围

样例模型只提供固定响应，实际的浏览器会话、工具调用、终端进程、卷读写和文件回取均在线运行。真实模型的原生工具调用需要用已授权的模型入口另测。原生暂停在聊天任务空闲时执行，探针保持打开的 AWV 句柄；运行中的模型请求、浏览器已有 WebSocket 原连接、节点突然故障及自动 fencing 需要专项验收。

## 清理

验证结束后删除了两个新加坡示例命名空间和一个广州示例命名空间，包括本轮创建的两个快照和恢复资源。回读确认 8 个绑定的测试 PV、3 块 CBS 云盘和两地私有镜像命名空间均已回收。
