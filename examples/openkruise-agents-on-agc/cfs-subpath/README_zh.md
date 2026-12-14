# 在预热 Cube 领取时分配 CFS 子目录

[English](README.md) · [主教程](../README_zh.md) · [验证记录](../validation.md) · [共享文件系统 · 节点级 CFS-CSI](../cfs-node/README_zh.md)

> 本实验使用静态 NFS PV 与本机 bind mount 方案。要复用 AGC 托管 CFS 插件，请从[节点级六步教程](../cfs-node/README_zh.md)开始。

多台机器同时使用一份文件系统时，管理员准备一个专用 CFS 和一个 RWX PVC。两个 Agent 共用模板 `workspace-pool`，在各自的 `/workspace` 下写同名文件。业务后端保存 Agent 与授权目录的关系。

```mermaid
flowchart LR
  Client["E2B SDK"] -->|"metadata.x-mounts"| Local["本机适配服务"]
  Local --> Manager["Manager · workspace-pool"]
  Local -->|"按 Pod UID 分配目录"| Broker["两个节点的特权挂载组件"]
  CFS["cfs-shared · NFS 4.0"] --> Broker
  Broker -->|"agent-a"| A["节点 1 · Cube A"]
  Broker -->|"agent-b"| B["节点 2 · Cube B"]
```

原版 SDK 将 [业务示例](../README_zh.md#业务方如何接入)中的 `metadata` 交给本例适配服务。服务按业务 Key 校验目录并移除这段元数据，再向 Manager 领取沙箱。两个节点的管理 Pod 都能访问完整文件系统。实际节点只把获准目录绑定到该 Pod UID 对应的挂载点，检查 Guest 挂载后交付。模板的 `subPathExpr` 只选择 Pod UID，领取时的 `subPath` 由适配服务解析。没有修改运行中 Pod 的卷声明。

## 复现

在主教程的专用集群准备两个不同的 Cube 节点。复用节点变量名，无需 AWV。准备一个**空的、可丢弃的** CFS 标准型 NFS 4.0 文件系统，导出路径为 `/`。只允许这两个节点访问，允许读写和 root 设置目录属主。节点需支持 NFS、双向挂载传播及特权 Pod。脚本使用静态 NFS PV，声明的 1 GiB 不限制目录容量。它不创建或删除云端文件系统。

```bash
export KUBE_CONTEXT="$(kubectl config current-context)"
export NAMESPACE=agc-openkruise-cfs
export AWV_NODE='<first-node>'
export AWV_TARGET_NODE='<second-node>'
export CFS_SERVER='<private-IPv4>'
make example-setup EXAMPLE=openkruise-agents-on-agc
make example-run EXAMPLE=openkruise-agents-on-agc MODE=cfs-subpath
```

若已按主教程在新环境完成 setup，保留原命名空间，只设置 CFS_SERVER 并运行最后一行。脚本创建 `agent-a`、`agent-b`，将目录属主设为 1000:1000。管理侧转发 Manager 到 39280，业务 API 与 Gateway 分别使用 39281 和 39788。三者仅监听本机，脚本退出即关闭。密钥和记录在示例目录的 `.local/$NAMESPACE/cfs/` 或 `$DEMO_STATE/cfs/`。

检查 `sdk.jsonl` 中的预热身份、两个不同节点、越权拒绝、同目录冲突和并发写入。出现 `CFS readback verified` 表示新 Cube 从同一份 CFS 回读了两份摘要、两组各 24 行同名文件和 B 的 145 行进度。池子补入新副本可能影响领取顺序，验证器要求两次领取都来自之前记录的预热 Pod。不要在已有数据的文件系统上重跑初始化。

## 清理

成功时脚本释放沙箱，检查登记为空，删除测试池，确认没有遗留子挂载，清除 UID 空目录并删除管理 Pod 和回读 Pod。节点上可能保留空的 `/var/lib/<namespace>-cfs` 父目录。若失败，先停写，保留 `leases.json` 和管理 Pod，核对沙箱 ID、Pod UID、Guest 和节点挂载。按 [release](adapter.py) 的顺序正常解挂 Guest、解除目录绑定、释放 Manager 沙箱，最后清除登记。中断后需人工核实，禁止强制删除挂载目录。

按[公共组件清理](../deploy/README.md)处理剩余资源。保留数据时保留 `cfs-shared`、`<namespace>-cfs` 和 CFS。彻底销毁测试数据时，确认无挂载后再分别回收 PVC、Retain PV、专用 CFS 和测试权限组。

> 管理组件使用特权、hostPath 和挂载传播。服务只支持两个预登记目录，锁和登记由一个进程维护。文件可见性测试未覆盖不可信租户攻击、进程崩溃恢复、超时回收或高可用。
