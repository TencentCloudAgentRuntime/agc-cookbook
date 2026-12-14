# Claim a warm Cube with a CFS directory directly through Manager

[简体中文](README_zh.md) · [OpenKruise Agents](../README.md) · [Evidence](validation.json)

**When to use CFS**　Choose this path to assign directories on a shared filesystem. For independent persistent workspaces, prefer [one AWV per Agent](../dynamic-awv/README.md) without `subPath` handling.

**One template, one RWX PV/PVC pair and two directories.** Both clients use the same Manager URL. Change only `subPath`. Keep the original SDK and install the [v0.6.0 Manager patch](manager/manager.patch) and node client DaemonSet. The stock chart alone does not provide this integration.

[Advanced lab · dual Managers, workspace authorization and expiry](ha/README.md). Choose one mode per namespace. Both use the same resource names.

For cross-node `pause()` and `Sandbox.connect()`, complete steps 1–3 below, then follow the [VM lab](vm/README.md). Deploy it separately with one additional PV/PVC pair for an empty directory.

```mermaid
flowchart LR
  SDK["E2B Python 2.50.0"] -->|"create / kill"| M["cfs-direct-manager"]
  M -->|"warm only"| P["workspace-pool"]
  M -->|"Pod UID + node + folder"| N["cfs-direct-node · DaemonSet"]
  N -->|"CSI socket"| D["AGC CFS node plugin"]
  D -->|"NFSv4 subdirectory"| V["Pod emptyDir → virtiofs → /workspace"]
  M -->|"check / detach"| H["guest-mount-admin"]
  H --> V
  SDK -->|"commands / files"| G["sandbox-gateway"]
  G --> P
```

Use a dedicated trusted lab. Manager resolves the server from the bound PV and maps an allowlisted `subPath` to the CSI `path`. Node clients access the CSI socket. The Cube runs no CFS driver. A privileged mount helper shares the guest PID namespace. Guest and node requests use distinct temporary HMAC keys over unencrypted internal HTTP. Keep the lab private and run only trusted code.

One Manager replica admits one test key for both directories. Reservations rely on process memory and Sandbox labels. The key can select either folder. Filesystem checks do not establish tenant authorization. Keep other Managers away from the pool. TTL cleanup, restart recovery, node failures, pause/resume and HA are outside this test.

## 1. Install the managed node plugin

In the AGC console, select the cluster, then **集群组件 → 存储 → CFS（腾讯云文件存储）→ 完成**. If installed, check readiness. Avoid duplicate driver registration. Provision the filesystem separately.

Use a dedicated Cube-compatible OpenKruise Agents v0.6.0 installation with long sandbox IDs, Manager, Gateway and `sandbox-injection-config` in one namespace. Both AMD64 Cube nodes must be able to pull the injected runtime and [pool images](manifests.py). Use Bash, kubectl, jq, Go 1.25.9+, Python 3.12, Git, OpenSSL, split, gzip and shasum on an admin host with lab management, PV read and Pod exec privileges. Start at the repository root, substitute your values and keep the same shell.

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

## 4. Deploy the dedicated Manager, node clients and warm pool

Continue in the Bash shell from step 3. Supply an existing `E2B_API_KEY` securely. Enable authentication on the original Manager. Its service account needs read access to Pods, Sandboxes, PVs and PVCs. The script expects the single-container `sandbox-manager` Deployment used in this lab and reuses the existing control plane and storage.

```bash
export CONFIRM_DEDICATED_MANAGER=yes
export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime
test -n "${E2B_API_KEY:?}"
bash deploy.sh
k get deploy/cfs-direct-manager svc/cfs-direct-manager
k get ds cfs-direct-node
k get pod -l placement=cfs-workload -o wide
```

[Build](build.sh) pins upstream `a1e0811`. Optionally point `AGENTS_SRC` at a local Git checkout of this commit. [Deployment](manager/prepare.sh) creates an independent ClusterIP Service and installs clients on exactly two nodes using the managed plugin. It backs up and adjusts the shared PID startup hook and preserves the image digest when changing repositories. A SHA256-checked Manager binary lives on an ephemeral volume. The node binary uses ConfigMap chunks. Recreating the Manager Pod loses the staged binary. Check for 2/2 clients and two warm Pods on distinct nodes.

## 5. Connect directly from the application

Provide both URLs, the existing key, template `workspace-pool`, PV name and permitted directory. `run.sh` forwards the two ports to loopback for testing without any local adapter. For an in-cluster client, set the environment variables below and replace `NS` with the actual namespace.

| SDK | Cluster DNS | kubectl port-forward |
| --- | --- | --- |
| `E2B_API_URL` | `http://cfs-direct-manager.NS.svc:8080` | `http://127.0.0.1:42880` |
| `E2B_SANDBOX_URL` | `http://sandbox-gateway.NS.svc:7788` | `http://127.0.0.1:42888` |

```python
import json, os
from e2b import Sandbox

s = Sandbox.create(
    "workspace-pool", timeout=600, request_timeout=105,
    api_key=os.environ["E2B_API_KEY"],
    api_url=os.environ["E2B_API_URL"], sandbox_url=os.environ["E2B_SANDBOX_URL"],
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

For B use `agent-b`. Disable cold creation on pool exhaustion. After the native claim, Manager resolves the Pod UID and node and waits for both the propagated virtiofs mount and `.workspace-id`. The guest helper reads the marker with GID 1000. Stop writers and call `kill()` explicitly. Guest unmount precedes node `NodeUnpublishVolume` and Sandbox deletion. Send `subPath` inside metadata, never as a top-level SDK argument.

## 6. Verify release and clean up

```bash
bash run.sh
cat .lab/proof.json .lab/readback .lab/busy.jsonl
k get sandbox -L agents.kruise.io/sandbox-claimed
k logs deploy/cfs-direct-manager -c controller | grep 'CFS done'
```

[SDK tests](verify.py) compare Pod UID, container ID, restart count and node before and after the claim. They reject unknown paths and duplicate claims. A and B each write 24 concurrent records and check sibling visibility and relative symlinks. [Timing checks](proof.py) correlate Manager events by UID with completed fsyncs on B. Synchronize node clocks. [Independent readback](readback.py) checks the read-only PVC after release. All 800 records matched. B completed 15 fsyncs during A’s detach window, including 10 within the node RPC. Counts vary with timing.

[Busy mount test](busy.py) keeps a process in the workspace. The first release must return 503 while the sandbox remains readable. Retry after the process exits. On failure keep `.lab`, Manager and clients, inspect guest and node mounts by UID, stop writers and retry through the same Manager. Avoid forced deletion. Only after all claims have detached, run the command below. It restores the original hook and retains the managed driver, PV, PVC and CFS data. Archive `.lab` and use a clean directory for a new deployment.

```bash
CONFIRM_ALL_RELEASED=yes bash cleanup.sh
```

Alternatively, from the example directory run `make setup MODE=cfs-node` for steps 3–4 after setting all variables, including `CFS_SERVER` and the existing test key. Run `make run MODE=cfs-node` for verification. Use the same shell for cleanup.
