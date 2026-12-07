# Verify native Cube pause and restore with OpenClaw

[中文](pause-resume_zh.md) · [Validation record](validation.md)

Use an Agent Cluster with the `PodSnapshot` and `PodRestore` APIs and a running snapshot controller. This procedure uses a standalone Cube Pod so that a Deployment controller cannot replace the source Gateway during pause.

The VM snapshot preserves the Gateway state and sessions in a private directory in the Cube. The workspace can use the Cube filesystem or an AWV volume. A snapshot can contain process memory, files, and credentials, so use test sessions, temporary credentials, and the private snapshot storage configured for the test cluster.

## Prepare a standalone instance

To test AWV, set these variables before setup. Use a workspace StorageClass that supports `ReadWriteOncePod`. The workspace path is `/workspace` with AWV and `/tmp/openclaw-workspace` with the default Cube filesystem.

```sh
export OPENCLAW_CHECKPOINT_STORAGE=awv
export AWV_STORAGE_CLASS=awv-btrfs
kubectl get storageclass "$AWV_STORAGE_CLASS"
```

Run these commands from the repository root. In AWV mode, the `workspace` PVC should be `Bound` by the time the Gateway is ready.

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

Pair and send the `OPENCLAW_AGC_FIRST` prompt from the [deployment guide](README.md#run-your-first-task). Confirm the reply `OPENCLAW_AGC_FIRST_42`. Keep port-forwarding active. In another terminal with the same kubeconfig and `OPENCLAW_NAMESPACE`, record the source Pod UID, process identity, and file checksum.

```sh
export SOURCE_POD=openclaw SNAPSHOT=openclaw-pause
# Use /workspace in AWV mode.
export CHECKPOINT_WORKSPACE=/tmp/openclaw-workspace
SOURCE_UID=$(kubectl -n "$OPENCLAW_NAMESPACE" get pod "$SOURCE_POD" -o 'jsonpath={.metadata.uid}')
: "${SOURCE_UID:?Get the source Pod UID first}"

kubectl -n "$OPENCLAW_NAMESPACE" exec "$SOURCE_POD" -c gateway -- cat /proc/sys/kernel/random/boot_id
kubectl -n "$OPENCLAW_NAMESPACE" exec "$SOURCE_POD" -c gateway -- awk '{print "pid=" $1, "start_ticks=" $22}' /proc/1/stat
kubectl -n "$OPENCLAW_NAMESPACE" exec "$SOURCE_POD" -c gateway -- sha256sum "$CHECKPOINT_WORKSPACE/result.txt"
```

With AWV, also record the PVC UID, PV UID, and CSI volume handle before pausing.

```sh
kubectl -n "$OPENCLAW_NAMESPACE" get pvc workspace \
  -o 'jsonpath={.metadata.uid}{"\t"}{.spec.volumeName}{"\n"}'
WORKSPACE_PV=$(kubectl -n "$OPENCLAW_NAMESPACE" get pvc workspace -o 'jsonpath={.spec.volumeName}')
kubectl get pv "$WORKSPACE_PV" \
  -o 'jsonpath={.metadata.uid}{"\t"}{.spec.csi.volumeHandle}{"\n"}'
```

## Pause and restore on the same node

Pause the idle Gateway after the first task finishes. When the snapshot is restorable and the source Pod has gone, the Control UI temporarily loses its connection.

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

Submit the restore request with a new target Pod name. For the AWV test, follow the [cross-node instructions](#restore-on-another-node) before submitting the request. Wait for both `PodRestore` and the target Pod to become ready.

```sh
export RESTORE=openclaw-restore TARGET_POD=openclaw-resumed
SNAPSHOT_UID=$(kubectl -n "$OPENCLAW_NAMESPACE" get podsnapshot "$SNAPSHOT" -o 'jsonpath={.metadata.uid}')
: "${SNAPSHOT_UID:?Get the snapshot UID first}"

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

Repeat the checks on the target Pod. Its UID should match the restore record. The boot ID, process start time, and checksum should match the values captured before pause. Return to the original conversation in the same browser and confirm the original result is visible. Send the [follow-up message](README.md#rebuild-on-another-node-and-resume), expect `OPENCLAW_AGC_RESUME_42`, and check both lines in the file.

```sh
kubectl -n "$OPENCLAW_NAMESPACE" exec "$TARGET_POD" -c gateway -- cat "$CHECKPOINT_WORKSPACE/result.txt"
```

For a snapshot or restore timeout, inspect the resource status and reason before continuing. Keep the source instance stopped during pause and submit new work from the original conversation after restoration.

## Restore on another node

Choose a cluster with at least two compatible Cube nodes and configured snapshot publication. The source Pod's scheduling constraints should allow the other node. To run this after the same-node test, take a fresh snapshot of the restored Pod and choose new names for the snapshot, restore request, and target Pod.

For this restore, wait for the snapshot's `Ready` phase and use `placement.policy: DifferentNode` in the restore request.

```sh
kubectl -n "$OPENCLAW_NAMESPACE" wait --for=jsonpath='{.status.phase}'=Ready \
  "podsnapshot/$SNAPSHOT" --timeout=420s
```

With AWV, wait for the source Pod to disappear before requesting restore. In the source node's CSI logs, confirm `node_unpublish_done` for the old Pod UID and volume handle, and `runtime_close_remote_ready` for the same volume. Ask the cluster administrator to check those events if access is required.

Verify that `spec.nodeName` changed. With AWV, verify that the target still mounts the original `workspace` claim and that the PVC UID, PV UID, and volume handle match. Check the original file checksum, then send the follow-up prompt in the original Control UI conversation. Verify the original and new markers in `result.txt`.

If the PVC stays Pending, inspect the provisioning errors in `kubectl describe pvc workspace` and check the AWV CSI controller and disk backend. Start snapshot testing after the claim binds and the Pod mounts it. [AWV workspace guide](https://cloud.tencent.com/document/product/1814/139243)

## Clean up

Stop port-forwarding. Confirm the test namespace and identify any snapshots or files you plan to keep. For a disposable test namespace, delete the Gateway Pods, restore records, snapshot records, relay, and fixture in that order, then delete the namespace. For AWV, check the backing volume against the PV reclaim policy. Check that the private snapshot artifacts follow the cluster's retention policy.
