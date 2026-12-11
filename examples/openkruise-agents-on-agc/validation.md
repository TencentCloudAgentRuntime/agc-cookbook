# OpenKruise Agents on AGC 验证记录

[中文指南](README_zh.md) · [English guide](README.md)

2026-12-11 在新加坡 AMD64 AGC 的干净命名空间执行 `make example-setup` 和 `make example-run`。服务端 Kubernetes 为 `v1.34.1-tke.8`，OpenKruise Agents 为 `v0.6.0`，agent-runtime 为 `v0.3.0`，原版 E2B Python SDK 为 `2.50.0`。Manager 和 Gateway 经集群内 ClusterIP 访问。AWV StorageClass 为 `awv-btrfs`，两块 PVC 各申请 1 GiB。

## 双 Agent 工作区

| 验收项 | 观测结果 |
| --- | --- |
| 独立挂载 | 两个 Cube 的 Pod 各自只引用本 Agent 的 PVC。两个 PVC UID、PV 名称及卷标识分别不同。 |
| 并发读写 | 客户端两组操作由同步点同时放行，上传订单并下载结果的时间窗口重叠 276 毫秒。A、B 在各自的 `/workspace/result.json` 分别读回 `{"paid": 50}`、`{"paid": 7}`。 |
| 交叉读取 | A、B 都找不到对方的标记文件。文件接口正向读均通过。交叉令牌在 A 迁移前分别返回 HTTP 401 和 401，迁移后分别返回 HTTP 401 和 401。 |
| A 跨节点接续 | SDK 销毁旧沙箱。脚本等旧 Sandbox 和 Pod 消失并回读对应 `node_unpublish_done`，随后在另一节点重建 A。新 Pod UID 与旧 Pod 不同，PVC UID、PV 和卷标识相同。SDK 先读回原 CSV 和原结果，核对原结果 SHA-256，再追加订单，结果为 `{"paid": 65}`。 |
| B 继续写入 | B 在四个阶段写入并读回 `progress.txt`。其中一笔发生在 A 已解挂、替换实例尚未创建时，另一笔发生在发起替换后、A 续算前。B 的 Sandbox ID、Pod UID 和主容器 ID 一致，原订单结果仍为 `{"paid": 7}`。 |
| 安全交接与回收 | 为 A、B 分别申请 Lease，重复获取被拒绝。记录了 A 两次和 B 一次与 Pod UID、卷标识对应的 CSI 解挂。 |

## E2B 与通用预热池

原版 SDK 实测按需创建、重连读回文件、从预热池领取同一个 Pod 和主容器、补回 Ready 副本。错误管理 Key 与错误沙箱令牌均被拒绝。SDK 主动销毁和 30 秒 TTL 均回收 Sandbox 和 Pod。

此前同版本的动态挂载实测中，声明 `csi` runtime 的通用 SandboxSet 因缺少注入模板而没有可领取副本，Controller 报 `injection template csi not found`。当前带盘示例通过标准 PVC 挂载。

## 范围和清理

本轮覆盖受控测试命名空间中的标准 PVC、文件隔离、Gateway 跨令牌拒绝和正常跨节点交接。业务后端的租户授权、任意网络路径的隔离、节点故障和 VM 暂停恢复仍需单独验收。两块测试 PV、命名空间、OpenKruise Agents 测试 CRD、镜像仓库和只读拉取账号均已回读确认回收。
