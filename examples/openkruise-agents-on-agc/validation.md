# OpenKruise Agents on AGC 验证记录

[中文指南](README_zh.md) · [English guide](README.md)

2026-12-11 在新加坡 AMD64 AGC 实测。服务端 Kubernetes 为 `v1.34.1-tke.8`，OpenKruise Agents 为 `v0.6.0`，agent-runtime 为 `v0.3.0`，客户端使用上游 E2B Python SDK `2.50.0`。Manager 和 Gateway 通过集群内 ClusterIP 访问。AWV StorageClass 为 `awv-btrfs`，PVC 申请 1 GiB。

## 部署与复跑

从仓库根目录执行 `make example-setup EXAMPLE=openkruise-agents-on-agc` 和 `make example-run EXAMPLE=openkruise-agents-on-agc`。两份 Chart 均校验 SHA-256。首轮使用公有镜像时 Gateway 的公有镜像拉取未就绪，切换至同地域镜像后 SDK 联通。首轮 AWV 已挂载，但默认目录属组使 envd 用户执行 Python 时无法创建结果文件。加入 `fsGroup: 1000` 后，在干净命名空间按文档入口重新部署，Manager、Gateway、agent-runtime 使用校验过原摘要的私有镜像，完成下表全部正向用例。

| 验收项 | 复跑结果 |
| --- | --- |
| 原版 SDK 冷启动 | 上传 CSV、执行 Python、下载结果。SDK 重连能读回同一文件。 |
| 通用预热池 | 领取前已有 1 个 Ready Cube，前后 Pod UID 和主容器 ID 相同。池随后补回不同 UID 的 Ready Cube。 |
| 原工作区写入 | 节点 A 的 Cube 把订单和结果写入 `/workspace`，通过 SDK 下载的结果为 `{"paid": 50}`。 |
| 跨节点续写 | SDK 销毁 A，等待旧 Pod 和 Sandbox 消失、AWV CSI 报对应卷与 Pod 已解挂。节点 B 的新 Cube 使用相同 PVC UID、PV 与卷标识。原 CSV 和结果逐字节读回，结果 SHA-256 一致。追加一条订单后下载 `{"paid": 65}`。 |
| 交接与回收 | 两台 AWV 沙箱均回读到匹配的 `node_unpublish_done`。示例 Lease 的重复获取被拒绝。另验证通用沙箱 SDK 主动销毁和 30 秒 TTL。 |
| SDK 鉴权 | 错误 Manager Key 返回 HTTP 401。与目标沙箱不匹配的文件令牌返回 HTTP 401。 |

## 动态挂载复验

为通用 SandboxSet 同时声明 `csi` 与 `agent-runtime`。v0.6.0 公共 Chart 渲染及部署后的注入配置均未提供 `csi` 模板。Controller 报 `injection template csi not found`，目标副本 1、可领取副本 0。本轮动态探针未进入挂卷。上表的 AWV 结果来自工作区专属按需模板中的标准 PVC 挂载。

工作区验证覆盖正常停写后的跨节点文件接续。Lease 覆盖本示例的顺序编排，调用原始 Manager API 的工作区归属与独占写入策略需要单独实现并验证。节点故障隔离、运行中 VM 状态恢复及原生 E2B Volume API 未纳入验收。

## 清理

两轮测试空间、对应工作区 PV、OpenKruise Agents 测试 CRD、镜像仓库及只读拉取账号均已回收并回读。
