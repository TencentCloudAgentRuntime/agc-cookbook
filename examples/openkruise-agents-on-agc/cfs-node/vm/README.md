# Resume a Cube with a dynamic CFS workspace on another node

[简体中文](README_zh.md) · [Base guide](../README.md) · [Both runs](evidence.json)

Use this lab for Agents that share Tencent Cloud CFS and choose a `subPath` at warm claim. For independent disks, prefer [one AWV per Agent](../../dynamic-awv/README.md). The unmodified E2B Python SDK 2.50.0 calls two Manager replicas directly without a local adapter. This requires custom OpenKruise Agents v0.6.0 Manager and Controller builds in addition to the public chart.

## Application flow

Obtain the Manager and Gateway URLs, E2B key and a directory-specific credential from the operator. A and B share a template, PV and `/workspace` but use different `X-Workspace-Proof` values. Before pause, quiesce writers, close files and leave the mount. Keep the original sandbox ID.

```python
import json, os, uuid
from e2b import Sandbox

opts = dict(api_url=os.environ["E2B_API_URL"],
            sandbox_url=os.environ["E2B_SANDBOX_URL"],
            api_key=os.environ["E2B_API_KEY"],
            api_headers={"X-Workspace-Proof": os.environ["WORKSPACE_PROOF"]},
            request_timeout=260, retries=0)
volume = dict(pvName="pv-cfs-workspace", subPath="agent-a",
              mountPath="/workspace", readOnly=False)
a = Sandbox.create("workspace-pool", timeout=600, metadata={
    "e2b.agents.kruise.io/create-on-no-stock": "false",
    "e2b.agents.kruise.io/csi-volume-config": json.dumps([volume]),
}, **opts)
sid = a.sandbox_id
path = "/workspace/check-" + uuid.uuid4().hex
a.files.write(path, sid)
a.commands.run("sync")
if not a.pause():
    raise RuntimeError("Check the lease and PodSnapshot")
a = Sandbox.connect(sid, timeout=600, **opts)
assert a.files.read(path) == sid
a.files.write(path, "resumed")
a.kill()
```

## Why the empty parent volume matters

```mermaid
sequenceDiagram
    participant SDK
    participant M as Manager
    participant D as Node CSI + guest
    participant C as Controller + AGC
    SDK->>M: create(subPath=agent-a)
    M->>D: publish under source Pod UID and verify marker
    M-->>SDK: original sandbox ID
    SDK->>M: pause()
    M->>D: guest detach, then NodeUnpublishVolume
    M->>C: PodSnapshot (VM, Pause)
    C-->>M: Ready, source Pod removed
    M-->>SDK: paused, directory reserved
    SDK->>M: Sandbox.connect(original ID)
    M->>C: PodRestore (DifferentNode)
    C-->>M: Ready, new UID and node
    M->>D: publish again and verify /workspace/.workspace-id
    M-->>SDK: same sandbox, original process
```

With the previous `emptyDir` parent, publication under the target Pod UID succeeded but the restored process could not see the mount. A retry still returned 503. Bind a dedicated empty directory on the same filesystem as `pv-cfs-slot → cfs-slot`. It uses `HostToContainer` at the template’s existing `/mnt/awv` path, backed by CFS. The [node client](client.patch) publishes only the authorized directory at `pods/<current UID>/volumes/kubernetes.io~csi/pv-cfs-slot/mount/workspace`. The workload uses `/workspace`. Only setup and administrative readback use the root.

**Set `mountOptions: [nosharecache]` only on the empty parent PV.** With default options the mounts had the same device number. A child remained after a successful unpublish response. The parent reported `device is busy`, the snapshot stalled at `SourceDeletionPending`, and restore reported `CSI submounts differ from checkpoint`. After recreating the pool with the new option, the devices differed and A’s child disappeared on pause. Keep only an empty `workspace` directory with mode 0555 on this parent. Never use this option on shared data in this lab. See [NFS cache risks](https://man7.org/linux/man-pages/man5/nfs.5.html).

## Operator setup

**1. Prepare an isolated cluster.** Complete [steps 1–3](../README.md) and stay in `cfs-node`. Use a dedicated control plane and fresh lab namespace without other workloads. Both AMD64 nodes need Cube, managed CFS CSI, native AGC VM snapshots and cross-node restore. Follow the [HA prerequisites](../ha/README.md) for Lease permissions and an authenticated E2B key. Node clients can access the CSI socket, guest helpers have mount privileges and HMAC does not encrypt traffic. Use only in a trusted isolated test network.

```bash
k get crd podsnapshots.agc.cloud.tencent.com podrestores.agc.cloud.tencent.com
k get sandbox -A
export AGC_CFS_SLOT="/agc-slot-$(openssl rand -hex 6)"
CONFIRM_NEW_SLOT=yes bash vm/slot.sh
k get pvc cfs-shared cfs-slot
k get pv pv-cfs-slot -o jsonpath='{.spec.mountOptions}'
```

The initial [slot.sh](slot.sh) run requires permission to create a directory on the lab CFS. For an existing lab parent, skip creation and use `export AGC_CFS_SLOT="$(k get pv pv-cfs-slot -o jsonpath='{.spec.csi.volumeAttributes.path}')"`.

**2. Deploy the experimental Controller.** The [build](controller.sh) pins the namespace in the [patch](controller.patch). Reserve the `workspace-pool-`, `vm3-plain-` and `vm3-awv-` prefixes. The image example assumes a dedicated single-container `manager` Deployment using `/manager`. Set your own registry. Skip both RBAC creation commands if already authorized. The cluster test staged the same executable on a temporary volume. The image workflow below is an operator deployment example.

```bash
bash vm/controller.sh
ctl=agents-sandbox-controller
sa=$(k get deploy "$ctl" -o jsonpath='{.spec.template.spec.serviceAccountName}')
k create role cfs-vm-snapshots --verb=get,create --resource=podsnapshots.agc.cloud.tencent.com,podrestores.agc.cloud.tencent.com
k create rolebinding cfs-vm-snapshots --role=cfs-vm-snapshots --serviceaccount="$NAMESPACE:$sa"
k get deploy "$ctl" -o json | jq -e '.spec.template.spec.containers | length==1 and .[0].name=="manager" and ((.[0].command // ["/manager"])[0]=="/manager")'
base=$(k get deploy "$ctl" -o jsonpath='{.spec.template.spec.containers[0].image}')
printf '%s' "$base" > .lab/original-image
export VM_IMAGE="registry.example.com/lab/cfs-controller:$(shasum -a 256 .lab/controller | cut -c1-16)"
ctx=$(mktemp -d .lab/image.XXXXXXXX)
cp .lab/controller "$ctx/manager"
chmod 0555 "$ctx/manager"
printf 'FROM %s\nCOPY manager /manager\n' "$base" > "$ctx/Dockerfile"
docker build --platform linux/amd64 -t "$VM_IMAGE" "$ctx"
docker push "$VM_IMAGE"
k set image deployment/"$ctl" manager="$VM_IMAGE"
k rollout status deployment/"$ctl" --timeout=180s
```

**3. Deploy and test.** The [build](../build.sh) applies direct, HA and [VM Manager](manager.patch) changes and switches the [node client](client.patch) and [guest helper](worker.py). The restored guest retains old environment values. The helper checks the signed request, sandbox hostname and consistency of the target UID fields. Start with a fresh pool and fresh snapshots.

```bash
export CFS_HA=yes CFS_VM=yes CONFIRM_DEDICATED_MANAGER=yes CONFIRM_VM_CONTROLLER=yes
export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime
test -n "${E2B_API_KEY:?}"
bash deploy.sh
bash vm/run.sh
```

Verify `nosharecache` on both parent mounts and disappearance of the source UID’s `mount/workspace` after pause. Inspect `/proc/self/mountinfo` filtered by `pv-cfs-slot` in the corresponding node CSI containers. Applications use `cfs-direct-manager:8080` and `sandbox-gateway:7788`. Deliver `.lab/proof-a` and `.lab/proof-b` separately over secure channels. The [test](run.sh) forwards the Managers and Gateway to loopback only to target different replicas for claim and resume.

## Acceptance and failure handling

[A’s probe](vm.py) checks the warm Pod UID, sandbox ID, Sandbox UID, snapshot and restore objects. Both runs changed nodes. The PID and memory nonce survived, the counter advanced from 41 to 42, and both `/tmp` and CFS files survived. An independent read-only Pod verified the new write. Reclaiming A while paused returned 409. [B](pair.py) stayed in its original container, completing 110 and 113 write, `fsync` and readback cycles. Of these, 20 and 23 completed between the paused and restored events. Both Leases ended `free`. Each run resumed a different sandbox once.

Manager waits up to 60 seconds for pause. On timeout, restore failure or marker mismatch, preserve the lock and resources. Check source Pod removal, snapshot `Ready` and `restorable`, target UID, mount tree and directory marker in order. Never clear a lock, force unmount or deliver an empty workspace based solely on CSI success. Automatic recovery from an interrupted pause, repeated pauses of one sandbox and node failure remain untested.

```bash
k get sandbox,podsnapshot,podrestore
k get lease -l app=cfs-direct-manager -o json | jq '.items[] | [.metadata.name,.metadata.annotations.phase]'
k logs -l app=cfs-direct-manager -c controller --tail=500 | grep 'CFS '
```

## Cleanup

Proceed only after both Leases are `free`, no data submount remains and the snapshot and restore objects are gone. For the image example, confirm that no other rollout intervened. Retain CFS, both PV/PVC pairs and files for reuse. Remove only RBAC created for this run.

```bash
CONFIRM_ALL_RELEASED=yes bash cleanup.sh
test "$(k get deploy "$ctl" -o jsonpath='{.spec.template.spec.containers[0].image}')" = "$VM_IMAGE"
k set image deployment/"$ctl" manager="$(cat .lab/original-image)"
k rollout status deployment/"$ctl" --timeout=180s
# Only if created in step 2
k delete rolebinding cfs-vm-snapshots
k delete role cfs-vm-snapshots
```
