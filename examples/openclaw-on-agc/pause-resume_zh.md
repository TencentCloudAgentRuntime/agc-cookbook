# 验证 OpenClaw 的 Cube 原生暂停与恢复

[English](pause-resume.md) · [验证记录](validation.md)

先用已经启用 `PodSnapshot`、`PodRestore` 和快照控制器的 Agent 集群。普通 Deployment 保持由原指南部署。原生暂停使用独立的 Cube Pod，避免 Deployment 在暂停删除源 Pod 时立刻拉起新的 Gateway。

OpenClaw 的 Gateway 状态和会话保存在 Cube 的私有状态目录，随 VM 快照恢复。工作区默认使用 Cube 文件系统，也可以挂载 AWV。快照可能包含应用内存、文件和凭据，使用测试会话、临时凭据和测试集群配置的私有快照存储。

## 准备专用实例

如果要验证 AWV，在启动前设置下列变量，选择支持 `ReadWriteOncePod` 的工作区存储类。此时工作区路径为 `/workspace`。Cube 文件系统模式的工作区路径为 `/tmp/openclaw-workspace`。

```sh
export OPENCLAW_CHECKPOINT_STORAGE=awv
export AWV_STORAGE_CLASS=awv-btrfs
kubectl get storageclass "$AWV_STORAGE_CLASS"
```

从仓库根目录执行下列命令。AWV 模式下，Gateway 第一次就绪时，`workspace` PVC 应为 `Bound`。

```sh
kubectl api-resources --api-group=agc.cloud.tencent.com
kubectl explain podsnapshot.spec --api-version=agc.cloud.tencent.com/v1alpha1
kubectl explain podrestore.spec --api-version=agc.cloud.tencent.com/v1alpha1

export OPENCLAW_NAMESPACE="openclaw-checkpoint-$(date +%s)"
export OPENCLAW_LOCAL_PORT=19276
export OPENCLAW_LIFECYCLE=checkpoint

make example-setup EXAMPLE=openclaw-on-agc
make example-run EXAMPLE=openclaw-on-agc
```

按[部署指南](README_zh.md#从-control-ui-跑第一条任务)配对并提交 `OPENCLAW_AGC_FIRST`。确认原会话显示 `OPENCLAW_AGC_FIRST_42`。保持端口转发进程，在另一个终端使用同一个 kubeconfig 和 `OPENCLAW_NAMESPACE`，记录源 Pod UID、进程启动标识和结果文件校验值。

```sh
export SOURCE_POD=openclaw SNAPSHOT=openclaw-pause
# AWV 模式改为 /workspace。
export CHECKPOINT_WORKSPACE=/tmp/openclaw-workspace
SOURCE_UID=$(kubectl -n "$OPENCLAW_NAMESPACE" get pod "$SOURCE_POD" -o 'jsonpath={.metadata.uid}')
: "${SOURCE_UID:?请先取得源 Pod UID}"

kubectl -n "$OPENCLAW_NAMESPACE" exec "$SOURCE_POD" -c gateway -- cat /proc/sys/kernel/random/boot_id
kubectl -n "$OPENCLAW_NAMESPACE" exec "$SOURCE_POD" -c gateway -- awk '{print "pid=" $1, "start_ticks=" $22}' /proc/1/stat
kubectl -n "$OPENCLAW_NAMESPACE" exec "$SOURCE_POD" -c gateway -- sha256sum "$CHECKPOINT_WORKSPACE/result.txt"
```

使用 AWV 时，暂停前同时记录 PVC UID、PV UID 和 CSI 卷句柄。

```sh
kubectl -n "$OPENCLAW_NAMESPACE" get pvc workspace \
  -o 'jsonpath={.metadata.uid}{"\t"}{.spec.volumeName}{"\n"}'
WORKSPACE_PV=$(kubectl -n "$OPENCLAW_NAMESPACE" get pvc workspace -o 'jsonpath={.spec.volumeName}')
kubectl get pv "$WORKSPACE_PV" \
  -o 'jsonpath={.metadata.uid}{"\t"}{.spec.csi.volumeHandle}{"\n"}'
```

## 暂停并同节点恢复

在首条任务完成、Gateway 空闲时发起暂停。快照可恢复且源 Pod 已移除时，Control UI 暂时无法连接。

```sh
kubectl -n "$OPENCLAW_NAMESPACE" create -f - <<EOF_SNAPSHOT
apiVersion: agc.cloud.tencent.com/v1alpha1
kind: PodSnapshot
metadata:
  name: ${SNAPSHOT}
spec:
  sourcePodRef:
    name: ${SOURCE_POD}
    uid: "${SOURCE_UID}"
  snapshotType: VM
  mode: Pause
EOF_SNAPSHOT

kubectl -n "$OPENCLAW_NAMESPACE" wait --for=jsonpath='{.status.restorable}'=true \
  "podsnapshot/$SNAPSHOT" --timeout=360s
if [ -n "$(kubectl -n "$OPENCLAW_NAMESPACE" get pod "$SOURCE_POD" --ignore-not-found -o name)" ]; then
  kubectl -n "$OPENCLAW_NAMESPACE" wait --for=delete "pod/$SOURCE_POD" --timeout=180s
fi
```

提交恢复请求。验证 AWV 时，先按[跨节点恢复](#跨节点恢复)检查快照发布和卷交接，再提交请求。恢复目标使用新 Pod 名称。等待 `PodRestore` 和目标 Pod 都已就绪。

```sh
export RESTORE=openclaw-restore TARGET_POD=openclaw-resumed
SNAPSHOT_UID=$(kubectl -n "$OPENCLAW_NAMESPACE" get podsnapshot "$SNAPSHOT" -o 'jsonpath={.metadata.uid}')
: "${SNAPSHOT_UID:?请先取得快照 UID}"

kubectl -n "$OPENCLAW_NAMESPACE" create -f - <<EOF_RESTORE
apiVersion: agc.cloud.tencent.com/v1alpha1
kind: PodRestore
metadata:
  name: ${RESTORE}
spec:
  snapshotRef:
    name: ${SNAPSHOT}
    uid: "${SNAPSHOT_UID}"
  targetPod:
    name: ${TARGET_POD}
    placement:
      policy: SameNode
EOF_RESTORE

kubectl -n "$OPENCLAW_NAMESPACE" wait --for=jsonpath='{.status.phase}'=Ready \
  "podrestore/$RESTORE" --timeout=360s
kubectl -n "$OPENCLAW_NAMESPACE" wait --for=condition=Ready "pod/$TARGET_POD" --timeout=180s
```

对目标 Pod 执行相同的检查。确认目标 Pod UID 与恢复记录一致，启动标识和文件校验值与暂停前一致。在同一浏览器返回原会话，确认原结果仍显示，发送[续跑消息](README_zh.md#跨节点重建并继续会话)并看到 `OPENCLAW_AGC_RESUME_42`。检查结果文件包含两行。

```sh
kubectl -n "$OPENCLAW_NAMESPACE" exec "$TARGET_POD" -c gateway -- cat "$CHECKPOINT_WORKSPACE/result.txt"
```

如果快照或恢复请求超时，查看相应对象的状态与原因，再继续操作。暂停期间保持源实例停止，恢复后使用原会话提交新任务。

## 跨节点恢复

使用至少有两台兼容 Cube 节点、已配置快照发布的集群，并确认原 Pod 的调度约束允许另一台节点。如果已经完成同节点验证，可以从恢复后的 Pod 创建新快照，并为快照、恢复请求和目标 Pod 取新名称。

等快照发布到 `Ready`，再在恢复请求中指定 `placement.policy: DifferentNode`。

```sh
kubectl -n "$OPENCLAW_NAMESPACE" wait --for=jsonpath='{.status.phase}'=Ready \
  "podsnapshot/$SNAPSHOT" --timeout=420s
```

使用 AWV 时，在提交恢复请求前等源 Pod 删除，并确认源节点的 CSI 日志出现匹配旧 Pod UID 和卷句柄的 `node_unpublish_done`，且同一卷出现 `runtime_close_remote_ready`。需要集群权限时由管理员核对这两条记录。

恢复后，确认目标 Pod 的 `spec.nodeName` 与源节点不同。使用 AWV 时，复核目标 Pod 仍挂载原 `workspace` PVC，PVC UID、PV UID 和卷句柄与暂停前一致。先核对原文件校验值，再在原会话发起续跑任务，查看 `result.txt` 是否保留原标记并追加新标记。

如果 PVC 长时间为 `Pending`，先检查 `kubectl describe pvc workspace` 中的建卷错误，再检查 AWV CSI 控制器和磁盘后端的就绪情况。建卷和挂载成功后再开始验证快照。 [AWV 工作区指南](https://cloud.tencent.com/document/product/1814/139243)

## 清理

结束端口转发。确认本次测试的命名空间和需要保留的快照。对于可全部回收的测试命名空间，依次删除 Gateway Pod、恢复记录、快照记录、转发和模型服务，再删除命名空间。使用 AWV 时，先按需导出工作文件，再按 PV 回收策略检查底层卷。核对私有快照制品是否按该环境的保留策略回收。
