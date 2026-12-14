# 运维说明

先按主教程执行 `bash scale-down.sh` 并等待 `cfs-pool drained`。在原操作目录和原 Bash 会话中工作。不要将 .build、.venv、Key、内部地址或日志对外转发。脚本使用固定测试文件名，按空白 CFS 上一次完整验收设计，已有标记时请保留现场核对，勿覆盖业务数据。

## 常见问题

| 现象 | 检查方法 |
|---|---|
| 初始化失败 | 用 k describe pod cfs-lab-seed 和 k logs cfs-lab-seed 检查节点 NFS 客户端、权限组、目录是否已存在及 chown 权限。 |
| 写入失败 | 检查工作目录及已有文件的 UID/GID。UID 1000 无法覆盖管理员创建的只读文件。 |
| 安装失败 | 核对专用控制面、默认 postStart 命令、分片完整性、摘要和目标主机。保留 .build/before.json 和已创建对象清单，先核对失败阶段，勿重复创建。 |
| 领取失败 | 查看 k logs deployment/sandbox-manager --tail=60 及 k logs "$POD" -c cfs-node，检查 PV 读取权限、NFS 网络和标记。仅有两台节点时，已领取实例可能占用补池位置。 |
| 解挂失败 | 停止读写并关闭占用文件的进程，核对沙箱和 Pod 身份，再由管理端重试 release。未确认 UNPUBLISHED 和业务挂载消失前，不应调用 kill 或复用沙箱。 |

## 验收后恢复共享参数

仅适用于专用控制面完整安装且未发生并行配置变更的情况。停止新领取，核对原配置备份和目标集群。以下命令检查本实例是否已无占用、注入设置与部署时完全一致、原配置中无 csi、原 Manager 未启用该驱动（01-prepare.sh 和 03-install.sh 已检查）。有冲突时停止操作，由管理员比较配置。此步骤会滚动重启 Manager。不会删除 PV、PVC、分片、检查 Pod 或云存储。

```bash
bash restore.sh
```

保留的云文件系统可能产生费用，请按数据归属和备份策略管理。本脚本不处理自动超时、节点故障或生产环境回收。对于绑定身份和路径策略、高权限辅助容器、制品存储和故障恢复机制，请在生产接入前单独评审。

## 实现参考

- [E2B 创建请求](https://github.com/openkruise/agents/blob/v0.6.0/pkg/servers/e2b/create.go)
- [动态驱动配置](https://github.com/openkruise/agents/blob/v0.6.0/pkg/agent-runtime/storages/config.go)
- [腾讯云 CFS CSI Node](https://github.com/TencentCloud/kubernetes-csi-tencentcloud/blob/master/driver/cfs/node.go)


## Operator recovery

Use the original directory and environment. Never share the contents of `.build`. A lab run uses a fresh empty export. Preserve existing data and inspect the logs before retrying a failed stage.

- Check `k describe pod cfs-lab-seed` for permission group, NFS and ownership errors. The worker runs as UID 1000.
- Check `k logs deployment/sandbox-manager --tail=60` and the specific Pod’s `cfs-node` logs for PV lookup and mount errors. Never force detach a busy mount.
- Stop new claims and close writers. Wait for normal unpublish and release, then run `bash scale-down.sh` and wait for `cfs-pool drained`. Run `bash restore.sh` only if the original settings still match the lab backup and no other workloads depend on the changes. It rolls Manager and restores the original runtime template.
- The lab leaves the PV, PVC, retained cloud filesystem, ConfigMap chunks, scaled-down pool and inspection Pods intact. Account for cloud charges and follow your data retention policy.
