# 验证记录 · Validation

[中文](README_zh.md) · [English](README.md) · [脱敏时间线 / Recorded samples](evidence.json) · [静态挂载 / Static AWV](static-awv/validation.md)

2026-12-14 · AGC Singapore · Kubernetes 1.34.1 · two AMD64 Cube nodes · OpenKruise Agents 0.6.0 · agent-runtime 0.3.0 · E2B Python 2.50.0 · AWV CSI 0.0.16 · CFS Standard NFS 4.0

## 推荐 · 节点级 CFS-CSI · Recommended node-level CFS CSI

[六步教程](cfs-node/README_zh.md) · [Guide](cfs-node/README.md) · [实测记录 / Evidence](cfs-node/validation.json)

AGC 托管 CFS 组件 1.1.15，节点插件 v2.0.16，6/6 就绪。原版 E2B SDK 通过本机适配器领取不同节点上的两个预热 Cube。两轮均复用了原 Pod UID 和容器 ID，目录标记正确，释放后独立 PVC 逐条回读一致。

| 验收项 / Check | 首次通过 / First pass | 脚本复跑 / Replay |
| --- | ---: | ---: |
| 各 Agent 并发写入 / Concurrent records per Agent | 24 | 24 |
| A 调用 `kill()` 期间 B 的写入 / B during A’s release | 47 | 44 |
| B 后续写入测试总数 / B writer total | 200 | 200 |
| 剩余租约 / Remaining leases | 0 | 0 |

The unmodified SDK used a local adapter, two warm Cubes on different nodes and one existing test key. Both runs retained Pod and container identities and passed independent readback. The release window includes client overhead. Tenant isolation was outside the test.

首次选中的一个节点匹配 `root_squash`，驱动发布成功后 Cube 无法读取目录标记，适配器拒绝交付。未调整权限组，两轮通过均使用另外一组权限匹配的节点。

On one initial node with `root_squash`, the adapter withheld the Cube after a successful publish because it could not read the marker. Both successful runs used nodes with existing compatible rules. No CFS permission changes were made.

## 独立 AWV · Independent volumes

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

## Cube 内 CFS-CSI · In-Cube CFS CSI

[六步教程](cfs-csi/README_zh.md) · [Guide](cfs-csi/README.md) · [脱敏结果 / Evidence](cfs-csi/validation.json)

2026-12-14，腾讯云 CFS 通用标准型，`SD`、NFSv4。按文件系统 ID 查询云 API 验证了挂载点与测试记录一致。`cfs-pool` 使用原版 E2B SDK 直连 Manager。两个预热 Cube 位于不同节点，日志记录了官方驱动的 `NodePublishVolume` 和对应的目录发布。A、B 各写 24 行，写入窗口重叠 2.46 秒。A 正常解挂并释放后，B 在原容器写入新文件。独立只读 Pod 回读两份 SHA-256 和 B 的新增内容通过。未验证 A 解挂期间 B 逐时刻连续写入。

The official CFS CSI Node v2.0.6 plugin ran inside each Cube. The test used a Cube-adapted Controller, custom CLI and bridge. After explicit unpublish and release of A, B wrote again in its original container. Both digests and the additional file matched on independent readback. The later cloud lookup, manifest rebuild and recorded CSI log checks ran without a new claim. This does not validate kubelet-managed CSI mounts, strong tenant isolation or a clean upstream installation.

## CFS 本机适配方案 · Local CFS adapter

同一个 `workspace-pool`、一个静态 NFS PV 和一份 RWX PVC。A、B 来自领取前记录的两个预热 Pod，分布在两个节点。两者各自写入名为 `concurrent` 的文件，写入窗口重叠，各 24 行。对方标记和输出不可见。通过父目录或符号链接访问对方标记均未成功。跨归属和四种非授权路径请求均返回 403，重复领取同一目录返回 409。

Each node broker bound only the assigned directory. During A’s 9.19 s SDK release, B logged 46 writes on its original Pod and container with zero restarts. After both claims ended, the brokers were removed and a fresh Cube mounted the export. Both SHA-256 digests, all 48 concurrent rows and B’s 145 progress rows matched. This tests the allowed paths in this lab. See [single AWV sharing constraints](experiments/awv-subpath/README.md) for the separate control experiment.

## 复跑范围 · Repeat run

以上 AWV 数据来自分步执行 `lab.sh deploy` 和 `lab.sh verify` 的成功记录，视频中的 CFS 本机适配数据来自 `MODE=cfs-subpath` 的完整运行。随后在新命名空间复跑默认 Make 命令，控制面安装成功，但 AWV CSI 控制器就绪副本数降到 0，`CreateVolume` 多次返回 `DeadlineExceeded`。两个新 PVC 都未绑定，未进入第二轮 SDK 领取。该次复跑未计入成功结果。

The successful AWV run used the two lab phases separately. The local bind mount run used the packaged Make command. During an additional clean default Make run, installation succeeded but the AWV CSI controller had zero ready replicas. Repeated volume creation timeouts left both claims pending before any SDK calls. This repeat is excluded from the successful measurements.

## 复核 · Recheck

从示例根目录运行对应模式的检查。两个路径分别指向各自的测试状态目录。Use the state directory for the relevant run. Keep keys, internal identifiers and raw logs private.

```bash
python3 dynamic-awv/audit.py "$AWV_RUN_STATE"
CFS_STATE="$CFS_RUN_STATE/cfs" python3 cfs-subpath/audit.py
```

[AWV SDK verifier](dynamic-awv/verify.py) · [CFS SDK verifier](cfs-subpath/verify.py) · [Earlier fault injection](dynamic-awv/validation.md)
