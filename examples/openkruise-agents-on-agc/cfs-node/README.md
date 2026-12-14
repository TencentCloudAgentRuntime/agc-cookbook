# Recommended · Mount a directory at claim time with node-level CFS CSI

[简体中文](README_zh.md) · [OpenKruise Agents](../README.md) · [Evidence](validation.json) · [Demo video (03:18)](../README.md#demo-video)

Install the managed **CFS** add-on once. Two Agents use the unmodified E2B SDK and the same `workspace-pool`. Each sees its own directory, `/agent-a` or `/agent-b`, at `/workspace`. No CFS driver runs in either Cube.

```mermaid
flowchart LR
  SDK["Trusted backend · E2B SDK"] -->|"create / kill"| API["Local adapter"]
  API -->|"Warm claims only"| M["OpenKruise Manager"]
  API -->|"Pod UID and node"| O["Node CSI client"]
  O -->|"Publish / Unpublish"| D["Managed CFS DaemonSet"]
  D -->|"NFSv4 directory"| S["Mount under Pod emptyDir"]
  S -->|"Propagation + virtiofs"| C["Cube /workspace"]
  SDK -->|"Commands and files"| G["Gateway"]
  G --> C
```

[adapter.py](adapter.py) validates `subPath` in the SDK request and supplies the corresponding `path` to the node driver. The Pod’s `volumeMounts` stay unchanged. Each Cube receives only the selected directory. Run the [static NFS lab](../cfs-subpath/README.md) separately because it uses the same pool name.

**Trusted lab only.** A read-only socket directory still allows CSI operations. Each Cube shares a PID namespace with a `guest-mount-admin` helper for orderly unmounts. Two loopback ports simulate A and B with one existing Manager key. They provide no tenant authentication. Never expose these endpoints. Production needs authenticated workspace ownership, restricted node operations, durable leases and automated failure recovery.

## 1. Install the managed node plugin

In the AGC console, select the cluster, then **集群组件 → 存储 → CFS（腾讯云文件存储）→ 完成**. If installed, check readiness. Avoid duplicate driver registration. Provision the filesystem separately.

Use a dedicated Cube-compatible OpenKruise Agents v0.6.0 installation with long sandbox IDs, Manager, Gateway and `sandbox-injection-config` in one namespace. Both AMD64 Cube nodes must be able to pull the injected runtime and [pool images](manifests.py). Use Bash, kubectl, jq, Go 1.23+, Python 3.12, gzip and shasum on an admin host with lab management, PV read and Pod exec privileges. Start at the repository root, substitute your values and keep the same shell.

```bash
cd examples/openkruise-agents-on-agc/cfs-node
python3 -m venv .lab/venv
source .lab/venv/bin/activate
python3 -m pip install -r ../requirements-sdk.txt
export KUBE_CONTEXT=my-context NAMESPACE=sandbox-system
kubectl --context "$KUBE_CONTEXT" -n kube-system get ds csi-nodeplugin-cfsplugin
kubectl --context "$KUBE_CONTEXT" get csinode -o custom-columns='NODE:.metadata.name,DRIVERS:.spec.drivers[*].name'
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" get deploy,svc
```

## 2. Prepare one cloud filesystem

Use [Tencent Cloud CFS](https://console.cloud.tencent.com/cfs) Standard NFS with a reachable mount target. Restrict the permission group to lab nodes. For a new dedicated empty export, use a full checkout and supply cloud credentials through a secure environment for read-only filesystem and mount target queries. Skip this block if the lab PV, PVC and markers already exist. Never reseed existing data.

```bash
export CFS_NODE=node-a CFS_TARGET_NODE=node-b
export TENCENTCLOUD_REGION=ap-singapore CFS_FS_ID=cfs-example CFS_VPC_ID=vpc-example
export CONFIRM_EMPTY_CFS=yes CONFIRM_DEDICATED_MANAGER=yes
python3 -m pip install 'tencentcloud-sdk-python-cfs==3.1.218'
bash storage/01-prepare.sh
bash storage/02-storage.sh
```

A separate NFS administration Pod creates the two `1000:1000` directories with mode `0750` and their `.workspace-id` markers. Initial setup requires directory creation and ownership changes. For an existing lab, set `CFS_NODE` and `CFS_TARGET_NODE` to distinct hostname labels matching node names.

## 3. Check permissions on both nodes

```bash
export CFS_SERVER="$(kubectl --context "$KUBE_CONTEXT" get pv pv-cfs-workspace -o jsonpath='{.spec.csi.volumeAttributes.host}')"
source env.sh
k get pvc cfs-shared
k get pv pv-cfs-workspace -o yaml
bash preflight.sh
```

Compare the PV host with the console mount target. The preflight uses kubelet to mount the PVC read-only and checks both markers as UID 0 and UID 1000 on each node. Require four passes.

On one node with `root_squash`, a regular PVC reader failed as UID 0 and succeeded as UID 1000. Inside the Cube both reads failed. Check the [CFS permission group](https://cloud.tencent.com/document/product/582/10951), source IP, ownership and directory search permissions. Use dedicated nodes where both the administration probe and workload have access. Avoid blanket root permissions or mode 0777.

## 4. Deploy two warm replicas

```bash
export CONFIRM_DEDICATED_MANAGER=yes
python3 manifests.py pool | jq '.items[] | select(.kind=="SandboxSet")'
bash deploy.sh
```

[deploy.sh](deploy.sh) runs a server dry run, saves the original `agent-runtime` hook and redirects envd logs to the workload's `/tmp` with shared PID namespaces. Each selected node gets a temporary [CSI client](probe/main.go). Workload Cubes do not receive the socket. The internal `/mnt/awv` name comes from shared helper code. No AWV is required. If the private mirror is unavailable and the runtime image is digest-pinned, set `export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime` before deployment to retain the digest and change its repository. Check both Cubes are Ready on distinct nodes.

## 5. Pass subPath through the original E2B SDK

Supply an existing `E2B_API_KEY` securely. The entry point starts local forwards and the adapter, runs [verify.py](verify.py), releases both sandboxes and checks independent readback. Keep loopback ports 41980, 41981, 41982 and 41988 free.

```bash
bash run.sh
```

This excerpt illustrates the request for A while the adapter is running. B uses port 41982 and `agent-b`. Only the trusted backend should select mappings.

```python
import json, os
from e2b import Sandbox

s = Sandbox.create(
    "workspace-pool", timeout=600, request_timeout=105,
    api_key=os.environ["E2B_API_KEY"],
    api_url="http://127.0.0.1:41981", sandbox_url="http://127.0.0.1:41988",
    metadata={
        "e2b.agents.kruise.io/create-on-no-stock": "false",
        "e2b.agents.kruise.io/csi-volume-config": json.dumps([{
            "pvName": "pv-cfs-workspace", "mountPath": "/workspace",
            "subPath": "agent-a", "readOnly": False,
        }]),
    },
)
try:
    print(s.files.read("/workspace/.workspace-id"))
finally:
    s.kill()
```

Before returning a sandbox the adapter verifies the PV/PVC binding, Pod UID and node, calls `NodePublishVolume`, and checks both the guest mount and marker. Inspect failed claims in step 6. Never hand out an empty directory on failure.

## 6. Verify release and persistence

```bash
jq -r '[.event,.agent,.uid,.node] | @tsv' .lab/adapter.jsonl
jq 'select(.event=="claimed" or .event=="b_kept_writing")' .lab/test.jsonl
cat .lab/leases.json
k get pods -l placement=cfs-workload -o wide
```

Compare Pod UID, container ID, restarts and node before and after claim. A and B each write 24 records concurrently. After A stops writing, the adapter unmounts in the guest, calls `NodeUnpublishVolume` and releases A through Manager. B writes 200 records across this window. After both releases the [independent reader](readback.py) compares all records via a read-only PVC. Expect `{}` in the lease file. Do not force unmounts or directly delete active Pods.

**Measured on 2026-12-14.** Managed add-on 1.1.15 and node driver v2.0.16 were Ready on 6/6 nodes. Both runs used two lab nodes with existing `no_root_squash` rules. B recorded 47 and 44 writes during A’s `kill()` calls respectively. In the replay, 11 timestamps fell within the node unpublish client invocation and 155 followed A’s release. These windows include client overhead and do not measure driver latency. The pool replenished two Ready replicas.

On failure preserve `.lab` and the clients. Stop writers and inspect leases, Pod UID, PV identity and driver logs. Only for confirmed published mounts awaiting release, run `kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward svc/sandbox-manager 41980:8080` in a separate shell with the same context and namespace, then `python3 recover.py a` or `python3 recover.py b` in the original shell. Reconcile uncertain states manually. Expiry, crashes and rescheduling are outside this lab.

After a successful test run `bash cleanup.sh` to retire the pool, clients and reader and restore the hook. The managed add-on, filesystem, PV/PVC and data remain. Use a fresh working directory for another run to preserve the backup.

Optional Make entry points use the same dedicated control plane. Complete steps 1 and 2 and export `CFS_SERVER`, `CONFIRM_DEDICATED_MANAGER=yes` and both nodes. From the example directory use `make setup MODE=cfs-node` for preflight and deployment in steps 3 and 4. Supply the test key and run `make run MODE=cfs-node` in place of `bash run.sh`. Run cleanup from `cfs-node`.
