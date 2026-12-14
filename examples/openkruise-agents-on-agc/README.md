# Provide E2B sandboxes on AGC with OpenKruise Agents

[简体中文](README_zh.md) · [Recommended · node-level CFS CSI](cfs-node/README.md) · [Dynamic AWV](dynamic-awv/README.md) · [In-Cube CFS CSI](cfs-csi/README.md) · [Local CFS adapter](cfs-subpath/README.md) · [Validation](validation.md)

**Start with the [recommended node-level CFS CSI guide](cfs-node/README.md).** Two Agents use the original E2B SDK to claim warm Cubes from one SandboxSet. The backend supplies a `subPath` per Agent and each Cube sees its own Tencent Cloud CFS directory at `/workspace`. Install the managed add-on once per cluster. No driver runs inside the Cubes.

## Demo video

https://github.com/user-attachments/assets/3d6a85eb-9391-4e1b-9d43-6ada3e1e441b

[Download the MP4 (04:26)](media/openkruise-agents-on-agc-demo.mp4) · Xiaoyi Mandarin narration with Chinese captions. The replay uses recorded cluster events. Jump to 02:33 for the cross-node claim and 03:18 for the local CFS adapter. The video shows the local bind mount variant. The recommended node-level flow is documented below.

## Deployment design

**The template defines the runtime. The workspace belongs to the Agent.** Size the idle replicas of one SandboxSet for concurrency. Store each Agent’s workspace assignment in the application backend. Every sandbox uses `/workspace`.

| Requirement | Claim input | Operator setup |
| --- | --- | --- |
| [Node-level CFS CSI · recommended](cfs-node/README.md) | `workspace-pool`, PV and `subPath` via a local adapter | Install the managed AGC CFS add-on and share one filesystem across two nodes |
| [Separate volumes](dynamic-awv/README.md) | Template and assigned PVC name | One AWV per Agent. One writer per volume, sequential node handoff |
| [In-Cube CFS CSI via Manager](cfs-csi/README.md) | `cfs-pool`, PV and `subPath` via Manager | Resolve a cloud mount target by filesystem and VPC ID. Inject the official CSI Node service into each Cube |
| [Local CFS adapter shown in the video](cfs-subpath/README.md) | Template and authorized subdirectory | One CFS filesystem, one RWX PVC and a directory per Agent |
| [Mount on creation](static-awv/README.md) | Template with a fixed PVC | One dedicated template per workspace, created on demand without a dynamic mount adapter |

The [single AWV directory experiment](experiments/awv-subpath/README.md) only demonstrated same-node distribution. Choose CFS for concurrent access to a shared filesystem across nodes.

> **Scope**　The client SDK is unmodified. Dynamic AWV, node CFS CSI and the CFS video use lifecycle adapters. The direct CFS CSI lab needs an [injection template](cfs-csi/cfs-csi.template.json), a custom storage CLI and an in-Cube helper. The public OpenKruise Agents v0.6.0 chart lacks the generic `csi` injection template. Use a dedicated test cluster. The lab needs a node CSI socket or privileged mount operations. Hostile tenant isolation, adapter HA, expiry and node failure recovery have not been validated.

## Architecture

```mermaid
flowchart LR
    SDK["Backend · E2B SDK"] -->|"Template, PV, subPath"| API["Local lifecycle adapter"]
    API -->|"Warm claims only"| M["OpenKruise Manager"]
    M --> Pool["workspace-pool · one SandboxSet"]
    Pool --> A["Cube A · /workspace"]
    Pool --> B["Cube B · /workspace"]
    API -->|"Match Pod UID and node"| Client["One CSI client per node"]
    Client -->|"Publish and unpublish"| CSI["Managed AGC CFS node plugin"]
    CSI -->|"Mount /agent-a"| A
    CSI -->|"Mount /agent-b"| B
    SDK -->|"Commands and files"| G["OpenKruise Gateway"]
    G --> A
    G --> B
```

The adapter validates the directory assignment, claims a warm Cube through Manager and asks the plugin on its node to mount the directory. It returns the sandbox only after verifying the guest mount and the existing marker. After writers stop, the adapter unmounts inside the Cube, calls `NodeUnpublishVolume` and releases the sandbox through Manager.

## Application developers

### Recommended flow · Select a CFS directory at claim time

Follow the [six-step guide](cfs-node/README.md) to run `bash run.sh`. The excerpt below illustrates A’s request in [verify.py](cfs-node/verify.py) while the adapter is running. B uses port `41982` and `agent-b`. The two loopback ports share an existing test key to simulate assignments. A trusted backend must look up the directory for the authenticated Agent.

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

### Other CFS options

For in-Cube CFS CSI, use `e2b.agents.kruise.io/csi-volume-config` and validate the workspace marker. Follow the [six-step guide](cfs-csi/README.md) to unpublish before `kill()`.

Only for the bind mount adapter shown in the video, replace the create call with the following code and keep the same `connection` and `try/finally` block. The adapter accepts only the directory assigned to this key. The application backend must first authorize the user for the requested Agent.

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
3. On a dedicated Cube-compatible control plane, follow the [full guide](cfs-node/README.md) to deploy node clients, warm the pool and test claims, release and independent readback through the local adapter. No `csi` injection template is required.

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

`setup` verifies chart hashes, installs the Controller, Manager and Gateway, and filters out the bundled public Ingress. The default `run` seeds two disks, warms the pool, performs the handoff and verifies both volumes. It changes idle replica placement in this test pool. For deployment without the automated run see the [operator runbook](dynamic-awv/runbook.md). The video uses the [local CFS adapter command](cfs-subpath/README.md).

| Setting | AWV in-cluster example (replace NS) | External application network example |
| --- | --- | --- |
| `E2B_API_URL` | `http://awv-e2b.NS.svc:8081` | `https://api.e2b.example.com` → adapter |
| `E2B_SANDBOX_URL` | `http://sandbox-gateway.NS.svc:7788` | `https://gateway.e2b.example.com` → Gateway |
| Key and workspace | Application key, `awv-pool`, `awv-a` or `awv-b` | Deliver privately via your secret store |

Use the administrator key with the internal Manager’s `POST /api-keys`. Set `teamName` to the existing tenant namespace. The [key script](dynamic-awv/create_validation_keys.py) maps each key digest to an authorized PVC or directory. Keep the administrator key private and restrict direct Manager access to prevent bypassing authorization. Local credentials and evidence under the example’s `.local/$NAMESPACE/` must stay out of version control.

The external domains are examples. Provision DNS, TLS, routes and access control separately, preserve the SDK routing and authentication headers and verify from the business network. The CFS adapter listens only on loopback and exits with the lab. [Upstream two-URL setup](https://openkruise.io/kruiseagents/user-manuals/e2b-client#3-external-access-using-e2b-url-parameters)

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

**Node-level CFS CSI**　[Both runs](cfs-node/validation.json) reused the warm Pods and containers. A and B each wrote 24 records concurrently. B recorded 47 and 44 writes respectively during A’s `kill()` calls. An independent read-only PVC verified all records after release.

**Dynamic AWV**　The original SDK run kept the same SandboxSet UID, PVC UID, PV UID and volume handle. A changed nodes and Pods, then advanced from 41 to 42. B recorded **54 writes** during the handoff. All 59 lines matched on remount. This was a controlled change to idle placement. See [evidence and time windows](validation.md).

## Troubleshooting
- **Mounted CFS but unreadable marker**　Check the CFS permission group, source IP, directory owner and search permissions on each node. See [preflight](cfs-node/README.md).

- **PVC stuck Pending**　Check `kubectl -n "$NAMESPACE" describe pvc awv-a` and AWV CSI controller readiness. A provisioner timeout in `CreateVolume` requires storage recovery before the SDK can claim a sandbox.
- **403 or 409**　Check the key assignment and active writer. Inspect mounts and reservations before retrying. Never clear an active reservation to force a claim.
- **Warm pool timeout**　Check image pulls, disk pressure, available replicas and node management Pods on both nodes.
- **Mount or handoff failure**　Inspect adapter logs, Guest mounts, node CSI logs and PV annotations. Keep the management Pods, PVCs and reservations for [recovery](dynamic-awv/runbook.md).

## Clean up

For [Managed node CFS CSI](cfs-node/README.md) use step 6 of that guide. For direct Manager claims follow the [CFS CSI recovery instructions](cfs-csi/OPERATIONS.md). For adapter-based labs, stop writers and release sandboxes first. Only after confirming the test data can be discarded, follow [AWV cleanup](dynamic-awv/runbook.md#cleanup) or [CFS cleanup](cfs-subpath/README.md#clean-up). Namespace deletion removes PVCs. A PV with `Delete` may remove storage. A retained volume needs operator action.

See [AGC workspaces](https://cloud.tencent.com/document/product/1814/139243), [OpenKruise Agents v0.6.0](https://github.com/openkruise/agents/releases/tag/v0.6.0) and [E2B API keys](https://openkruise.io/kruiseagents/user-manuals/api-keys-and-teams#create-api-key).
