# 验证记录 · Validation

[中文](README_zh.md) · [English](README.md) · [脱敏时间线 / Recorded samples](evidence.json) · [静态挂载 / Static AWV](static-awv/validation.md)

2026-12-14 · AGC Singapore · Kubernetes 1.34.1 · two AMD64 Cube nodes · OpenKruise Agents 0.6.0 · agent-runtime 0.3.0 · E2B Python 2.50.0 · AWV CSI 0.0.16 · CFS Standard NFS 4.0

## 推荐 · 独立 AWV 工作盘 · Recommended · One AWV per Agent

同一个 `awv-pool`，两块已预写标记的 1 GiB RWO AWV。A、B 的 Pod UID 和容器 ID 均匹配领取前的 Ready 副本。A 使用 B 的 PVC 返回 403，重复领取正在使用的 A 盘返回 409。业务方只传模板和自己的 PVC。适配服务校验归属，完成 CSI 发布并检查 Guest 挂载后才交付。

The controller kept the same SandboxSet UID. The verifier drained **idle** stock only, changed its node selector and warmed two target replicas while the original two claims remained active. The source node stayed online. Agent A saved 41 to a file, released its first claim and obtained a different prewarmed Pod on the target. Its PVC UID, PV UID and CSI volume handle matched the originals. B retained its Pod and container with zero restarts.

| 相对时间 / Seconds | A 的事件 / Event | B 的写入 / B writes |
| --- | --- | --- |
| 0.00 | SDK 调用 `kill()` / release starts | 已在写入 / writer active |
| 1.81 → 3.07 → 4.21 | Guest 解挂 → CSI 解除发布 → `RemoteReady` 且原节点归属清空 / owner cleared | 同一文件句柄 / same open file |
| 4.60 | `kill()` 返回 / release returns | 自起点累计 18 条 / 18 since start |
| 9.76 | 新节点检查挂载后交付 / delivery on target after mount check | 持续写入 / ongoing |
| 13.51 | 从原盘读出 41，续写并核对 42 / checkpoint advanced | 自起点累计 54 条，含上述 18 条 / 54 including the first 18 |
| 最终回读 / fresh mounts | 两个文件 SHA-256 匹配，A 为 42 / both hashes matched | 59/59 逐行一致 / exact rows |

每轮用普通 PVC 挂载回读。文件接续不恢复进程内存。此处验证受控释放与跨节点重领，未模拟宕机或验证原生暂停恢复。写入程序在每次追加前取时间戳，随后 flush 和 fsync。跨主机比较依赖时钟同步，数据用于说明并发和持久化，不代表性能或无停顿保证。

Each run used fresh ordinary PVC mounts for readback. This tests application files across a controlled handoff. Process restoration, native pause/resume and node failure were outside the experiment. Each timestamp precedes an append followed by flush and fsync. Comparisons rely on synchronized clocks. The samples establish overlap and readback, without latency or uninterrupted-service guarantees.

## 共享文件系统 · 节点级 CFS-CSI · Shared filesystem with node-level CFS CSI

[六步教程](cfs-node/README_zh.md) · [Guide](cfs-node/README.md) · [实测记录 / Evidence](cfs-node/validation.json)

原版 E2B Python 2.50.0 通过同一入口直连[定制 Manager](cfs-node/manager/manager.patch)。第一阶段用两个固定客户端，第二阶段换成双节点 DaemonSet，再用 Cookbook 脚本复跑。三轮都在两个不同节点命中预热库存，Pod UID、容器 ID、重启次数及节点保持不变。两边同时写同名文件，独立只读 PVC 逐条核对成功。

The unmodified SDK used a single patched Manager endpoint. All three runs reused two warm Cubes on different nodes with unchanged Pod UIDs, container IDs and restart counts. The two directories held distinct contents under the same filename. A read-only PVC mount verified each record after both releases.

| 指标 / Metric | 固定客户端 / Fixed | DaemonSet | 教程复跑 / Replay |
| --- | ---: | ---: | ---: |
| A、B 各自并发写入 / Records per Agent | 24 | 24 | 24 |
| B 连续写入 / Progress records | 200 | 800 | 800 |
| B 在 A 解挂期间的样本 / During guest detach through node ACK | 0 | 11 | 15 |
| 其中节点 RPC 内 / Within node RPC | 0 | 5 | 10 |
| B 在节点确认后 / After node ACK | 197 | 754 | 730 |

前两轮采集写入前的时间，第一轮每 200 ms 采样，未命中更短的解挂窗口。复跑按 `fsync` 返回时刻计数，依赖跨节点时钟同步。挂载被占用时显式释放返回 503，原工作区仍可读，进程退出后重试成功。托管驱动及 Manager 日志核对了 12 组发布和解挂，包括 4 次就绪未通过的回滚。旧视频演示本机适配器。

The first two runs timestamped writes before submission. The first sampled every 200 ms and missed the shorter detach interval. Replay timestamps were captured after fsync returned and rely on synchronized clocks. Busy mounts returned 503 and preserved access until retry. Driver and Manager logs covered 12 publish/unpublish pairs including four pre-delivery rollbacks. The older video shows the former adapter.

## 双 Manager 与动态 CFS · Two Managers and dynamic CFS

[中文](cfs-node/ha/README_zh.md) · [English](cfs-node/ha/README.md) · [Results](cfs-node/ha/evidence.json)

同一目录在两个副本间仅一个领取成功。删除完成领取的 Manager Pod 后，另一副本通过原 ID 接管并安全释放。30 秒到期的沙箱由 Manager 回收，再次领取读回原文件。早期 `emptyDir` 对照组中，跨节点恢复保留了进程与内存，但 CFS 重挂不可见，Manager 拒绝交付。

One replica won the directory race. After deletion of that Manager Pod in a separate takeover test, its peer reconnected and released the original sandbox. A 30-second abandoned claim was reclaimed and its file survived. The earlier `emptyDir` control preserved memory and process state but failed CFS reattachment. Manager withheld delivery.

## 动态 CFS 跨节点恢复 · Dynamic CFS across VM restore

[中文步骤](cfs-node/vm/README_zh.md) · [English steps](cfs-node/vm/README.md) · [Evidence](cfs-node/vm/evidence.json)

2026-12-14，在独立 CSI 空目录父卷上配置 `nosharecache`，数据卷不变。原版 E2B Python SDK 2.50.0 直连定制双 Manager 和 Controller。两次独立领取分别由 N1 恢复到 N2、由 N2 恢复到 N1。两轮均通过 `pause()` 和 `Sandbox.connect()`，原 PID、内存随机值、`/tmp` 和 CFS 文件保留，计数 41 → 42。独立 Pod 读回恢复后的写入。B 的原容器分别完成 110、113 次同步写入和回读，目录租约均释放。

On 2026-12-14, only the empty CSI parent used `nosharecache`. The unmodified E2B Python SDK 2.50.0 used patched Managers and Controller. Separate warm claims passed `pause()` and `Sandbox.connect()` in opposite directions. PID, in-memory nonce, `/tmp` and CFS data survived. The counter advanced from 41 to 42. An independent reader verified post-restore writes. B completed 110 and 113 synced writes and readbacks in its original container. Both Leases were released.

## 静态 NFS 对照实验 · Separate static NFS bind mount test

同一个 `workspace-pool`、一个静态 NFS PV 和一份 RWX PVC。A、B 来自领取前记录的两个预热 Pod，分布在两个节点。两者各自写入名为 `concurrent` 的文件，写入窗口重叠，各 24 行。对方标记和输出不可见。通过父目录或符号链接访问对方标记均未成功。跨归属和四种非授权路径请求均返回 403，重复领取同一目录返回 409。

Each node broker bound only the assigned directory. During A’s 9.19 s SDK release, B logged 46 writes on its original Pod and container with zero restarts. After both claims ended, the brokers were removed and a fresh Cube mounted the export. Both SHA-256 digests, all 48 concurrent rows and B’s 145 progress rows matched. This tests the allowed paths in this lab. See [single AWV sharing constraints](experiments/awv-subpath/README.md) for the separate control experiment.

## 复跑范围 · Repeat run

以上 AWV 数据来自分步执行 `lab.sh deploy` 和 `lab.sh verify` 的成功记录，静态 NFS 与 bind mount 的数据来自 `MODE=cfs-subpath` 的完整运行。随后在新命名空间复跑默认 Make 命令，控制面安装成功，但 AWV CSI 控制器就绪副本数降到 0，`CreateVolume` 多次返回 `DeadlineExceeded`。两个新 PVC 都未绑定，未进入第二轮 SDK 领取。该次复跑未计入成功结果。

The successful AWV run used the two lab phases separately. The local bind mount run used the packaged Make command. During an additional clean default Make run, installation succeeded but the AWV CSI controller had zero ready replicas. Repeated volume creation timeouts left both claims pending before any SDK calls. This repeat is excluded from the successful measurements.

## 复核 · Recheck

从示例根目录运行对应模式的检查。两个路径分别指向各自的测试状态目录。Use the state directory for the relevant run. Keep keys, internal identifiers and raw logs private.

```bash
python3 dynamic-awv/audit.py "$AWV_RUN_STATE"
CFS_STATE="$CFS_RUN_STATE/cfs" python3 cfs-subpath/audit.py
```

[AWV SDK verifier](dynamic-awv/verify.py) · [Direct CFS SDK verifier](cfs-node/verify.py) · [Static NFS verifier](cfs-subpath/verify.py) · [Earlier fault injection](dynamic-awv/validation.md)
