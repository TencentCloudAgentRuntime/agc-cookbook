# Provide E2B sandboxes on AGC with OpenKruise Agents

[简体中文](README_zh.md) · [Recommended · node-level CFS CSI](cfs-node/README.md) · [Dynamic AWV](dynamic-awv/README.md) · [Static NFS](cfs-subpath/README.md) · [Validation](validation.md)

**Start with the [recommended node-level CFS CSI guide](cfs-node/README.md).** Two Agents use the original E2B SDK to claim warm Cubes from one SandboxSet. The backend supplies a `subPath` per Agent and each Cube sees its own Tencent Cloud CFS directory at `/workspace`. Install the managed add-on once per cluster. No driver runs inside the Cubes. **Clients call a patched Manager directly. No local adapter is required.**

## Demo video

https://github.com/user-attachments/assets/009d0e5c-7a4a-412e-abe7-b0395163bb8d

[Download MP4 (03:18)](media/openkruise-agents-on-agc-demo.mp4) · Xiaoyi Mandarin narration and Chinese captions. Historical recording of the local adapter. Use the guide for the current direct flow. [Six-step guide](cfs-node/README.md)

- **01:08**　Pass a per-Agent `subPath` when claiming a warm Cube with the original E2B SDK.
- **02:17**　B keeps writing during A’s release. The timeline highlights 11 records during the node unpublish client call.
- **02:39**　Compare every record through an independent read-only PVC.

## Deployment design

**The template defines the runtime. The workspace belongs to the Agent.** Size the idle replicas of one SandboxSet for concurrency. Store each Agent’s workspace assignment in the application backend. Every sandbox uses `/workspace`.

| Requirement | Claim input | Operator setup |
| --- | --- | --- |
| [Node-level CFS CSI · recommended](cfs-node/README.md) | `workspace-pool`, PV and `subPath` directly to a patched Manager | Install the managed AGC CFS add-on and share one filesystem across two nodes |
| [Separate volumes](dynamic-awv/README.md) | Template and assigned PVC name | One AWV per Agent. One writer per volume, sequential node handoff |
| [Static NFS and bind mounts](cfs-subpath/README.md) | Template and authorized subdirectory | One CFS filesystem, one RWX PVC and a directory per Agent |
| [Mount on creation](static-awv/README.md) | Template with a fixed PVC | One dedicated template per workspace, created on demand without a dynamic mount adapter |

The [single AWV directory experiment](experiments/awv-subpath/README.md) only demonstrated same-node distribution. Choose CFS for concurrent access to a shared filesystem across nodes.

> **Scope**　Unmodified E2B Python 2.50.0 with a Cube-compatible control plane, a [patched Manager](cfs-node/manager/manager.patch) and a two-node client DaemonSet. The main lab uses one replica. See the [dual-replica authorization and expiry lab](cfs-node/ha/README.md). The stock v0.6.0 chart does not include this patch.

## Architecture

```mermaid
flowchart LR
    SDK["Backend · E2B SDK"] -->|"Template, PV, subPath"| M["Patched OpenKruise Manager"]
    M -->|"Check marker and detach"| H["Guest mount helper"]
    M --> Pool["workspace-pool · one SandboxSet"]
    Pool --> A["Cube A · /workspace"]
    Pool --> B["Cube B · /workspace"]
    M -->|"Match Pod UID and node"| Client["One CSI client per node"]
    Client -->|"Publish and unpublish"| CSI["Managed AGC CFS node plugin"]
    CSI -->|"Mount /agent-a"| A
    CSI -->|"Mount /agent-b"| B
    SDK -->|"Commands and files"| G["OpenKruise Gateway"]
    G --> A
    G --> B
```

Manager claims warm stock only. It identifies the node client by placement and the mount target by Pod UID. Delivery waits for guest mount propagation and the expected marker. After writers stop, `kill()` triggers guest detach, node `NodeUnpublishVolume` and finally sandbox deletion.

## Application developers

### Recommended flow · Select a CFS directory at claim time

Follow the [six-step guide](cfs-node/README.md). Both clients share the same Manager, Gateway and test key. For B, change only `agent-a` to `agent-b` in [A’s request](cfs-node/verify.py). The application backend must enforce workspace ownership.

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

### Separate volumes · Dynamic AWV

For a dedicated volume per Agent, use [dynamic AWV](dynamic-awv/README.md). Obtain the adapter and Gateway URLs, application key and PVC name from the operator. Install `e2b==2.50.0` and inject variables from your secret store.

```python
import os
from e2b import Sandbox

connection = dict(
    api_url=os.environ["E2B_API_URL"],
    sandbox_url=os.environ["E2B_SANDBOX_URL"],
    api_key=os.environ["E2B_API_KEY"],
    timeout=600,
    request_timeout=105,
)
sandbox = Sandbox.create(
    template="awv-pool",
    volume_mounts={"/workspace": os.environ["E2B_WORKSPACE_PVC"]},
    **connection,
)
try:
    result = sandbox.commands.run(
        "cd /workspace && echo hello >> history.txt && tail -n 2 history.txt"
    )
    print(result.stdout)
finally:
    sandbox.kill()
```

Stop all writers before calling `kill()`. Run the example again with the same PVC to see two lines of `hello`. AWV manages remote persistence in COS. Your application does not need to construct paths or upload the files itself.

### Static NFS and bind mounts

Only for the static NFS bind mount adapter, replace the create call with the following code and keep the same `connection` and `try/finally` block. The adapter accepts only the directory assigned to this key. The application backend must first authorize the user for the requested Agent.

```python
import json

sandbox = Sandbox.create(
    template="workspace-pool",
    metadata={"x-mounts": json.dumps([
        {"name": "workspace", "subPath": "agent-a"}
    ])},
    **connection,
)
```

## Cluster operators

### Recommended flow · Node-level CFS CSI

1. In the AGC console select **集群组件 → 存储 → CFS → 完成** and verify registration on the target nodes.
2. Prepare Tencent Cloud CFS and one RWX PV/PVC pair. Run `bash preflight.sh` to verify read access for UID 0 and UID 1000 on each node.
3. Follow the [guide](cfs-node/README.md) to deploy a separate Manager, client DaemonSet and pool. Provide the Manager URL, Gateway URL, key, template and authorized folder to the application. No `csi` injection template is needed.

### Separate volumes · AWV deployment and connection details

The Make commands below run the AWV workflow.

1. Use a dedicated cluster without another OpenKruise Agents installation. Pick two Ready AMD64 Cube nodes whose names match their hostname labels. You need Kubernetes 1.29+, native sidecars, the `cube` RuntimeClass and permission to manage CRDs, webhooks, RBAC, PVs, mounts and Pod exec. The AWV workflow requires a healthy AWV CSI controller, a ready CSI Pod on each node and the `awv-btrfs` StorageClass.
2. Install Bash, kubectl, Helm 3, Make, Python 3.10+, uv, jq, curl, shasum and Go 1.23+. Check access to the pinned images or use the [mirror instructions](static-awv/README.md#pull-the-images). Optional `CONTROLLER_OVERRIDES` and `MANAGER_OVERRIDES` point to additional Helm values files.
3. Run from the repository root. Check the current context before proceeding and substitute real node names. Start each mode in a fresh environment.

```bash
export KUBE_CONTEXT="$(kubectl config current-context)"
export NAMESPACE=agc-openkruise-e2b
export AWV_NODE='<source-node>'
export AWV_TARGET_NODE='<target-node>'
kubectl get nodes -L kubernetes.io/hostname,agc.cloud.tencent.com/cube-ready
kubectl get runtimeclass cube
kubectl get sc
make example-setup EXAMPLE=openkruise-agents-on-agc
make example-run EXAMPLE=openkruise-agents-on-agc
```

`setup` verifies chart hashes, installs the Controller, Manager and Gateway, and filters out the bundled public Ingress. The default `run` seeds two disks, warms the pool, performs the handoff and verifies both volumes. It changes idle replica placement in this test pool. For deployment without the automated run see the [operator runbook](dynamic-awv/runbook.md). For the static NFS experiment, see [bind mount instructions](cfs-subpath/README.md).

| Setting | AWV in-cluster example (replace NS) | External application network example |
| --- | --- | --- |
| `E2B_API_URL` | `http://awv-e2b.NS.svc:8081` | `https://api.e2b.example.com` → adapter |
| `E2B_SANDBOX_URL` | `http://sandbox-gateway.NS.svc:7788` | `https://gateway.e2b.example.com` → Gateway |
| Key and workspace | Application key, `awv-pool`, `awv-a` or `awv-b` | Deliver privately via your secret store |

Use the administrator key with the internal Manager’s `POST /api-keys`. Set `teamName` to the existing tenant namespace. The [key script](dynamic-awv/create_validation_keys.py) maps each key digest to an authorized PVC or directory. Keep the administrator key private and restrict direct Manager access to prevent bypassing authorization. Local credentials and evidence under the example’s `.local/$NAMESPACE/` must stay out of version control.

The external domains are examples. Provision DNS, TLS, routes and access control separately, preserve the SDK routing and authentication headers and verify from the business network. Keep the direct CFS Manager Service internal. [Upstream two-URL setup](https://openkruise.io/kruiseagents/user-manuals/e2b-client#3-external-access-using-e2b-url-parameters)

The lab pre-registers two Agents and seeds fresh test disks to simulate existing workspaces. For more Agents, replace the fixed disk names, directory allowlist and RBAC grants with trusted tenant and workspace registration. Validate every assignment server-side. Size templates by runtime, warm replicas by concurrency and independent volumes by the number of Agents requiring persistence.

## AWV workspace lifecycle

| Phase | What happens |
| --- | --- |
| Create Agent | Create an independent PVC. Persist the tenant, Agent ID, namespace and claim name outside the sandbox |
| Claim | Authorize, reserve the writer and acquire a ready Cube. Pass the PV’s actual handle to node CSI and verify the Guest mount before delivery |
| Run | Save files and progress under `/workspace`. AWV uses a local block cache with remote persistence in COS |
| Stop | Stop writers, unmount inside the Guest and unpublish on the node. Wait for PV `RemoteReady` and no placement owner. Completing one write does not guarantee a remote commit |
| Claim again | Reuse the template and PVC. The new Cube reads saved files. Process memory and unsaved sessions do not follow the disk |
| Delete permanently | Back up data and check the PV’s actual reclaim policy first. For ordinary sandbox release retain the namespace, original PVC and bound PV |

## Run and verify

**Node-level CFS CSI**　The [direct replay](cfs-node/validation.json) reused both warm Cubes on different nodes. Each wrote 24 concurrent records. B completed 15 fsyncs between the start of guest detach and node acknowledgment for A. A separate read-only PVC mount verified all 800 progress records.

**Dynamic AWV**　The original SDK run kept the same SandboxSet UID, PVC UID, PV UID and volume handle. A changed nodes and Pods, then advanced from 41 to 42. B recorded **54 writes** during the handoff. All 59 lines matched on remount. This was a controlled change to idle placement. See [evidence and time windows](validation.md).

## Troubleshooting
- **Mounted CFS but unreadable marker**　Check the CFS permission group, source IP, directory owner and search permissions on each node. See [preflight](cfs-node/README.md).

- **PVC stuck Pending**　Check `kubectl -n "$NAMESPACE" describe pvc awv-a` and AWV CSI controller readiness. A provisioner timeout in `CreateVolume` requires storage recovery before the SDK can claim a sandbox.
- **403 or 409**　Check the key assignment and active writer. Inspect mounts and reservations before retrying. Never clear an active reservation to force a claim.
- **Warm pool timeout**　Check image pulls, disk pressure, available replicas and node management Pods on both nodes.
- **Mount or handoff failure**　Inspect adapter logs, Guest mounts, node CSI logs and PV annotations. Keep the management Pods, PVCs and reservations for [recovery](dynamic-awv/runbook.md).

## Clean up

For [Managed node CFS CSI](cfs-node/README.md) use step 6 of that guide. For adapter-based labs, stop writers and release sandboxes first. Only after confirming the test data can be discarded, follow [AWV cleanup](dynamic-awv/runbook.md#cleanup) or [CFS cleanup](cfs-subpath/README.md#clean-up). Namespace deletion removes PVCs. A PV with `Delete` may remove storage. A retained volume needs operator action.

See [AGC workspaces](https://cloud.tencent.com/document/product/1814/139243), [OpenKruise Agents v0.6.0](https://github.com/openkruise/agents/releases/tag/v0.6.0) and [E2B API keys](https://openkruise.io/kruiseagents/user-manuals/api-keys-and-teams#create-api-key).
