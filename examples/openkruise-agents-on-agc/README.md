# Provide E2B sandboxes on AGC with OpenKruise Agents

[简体中文](README_zh.md) · [Validation record](validation.md) · [Dynamic AWV lab](dynamic-awv/README.md)

Deploy OpenKruise Agents on Tencent Cloud Agent Cluster (AGC). Use the unmodified E2B Python SDK to claim a prewarmed Cube and run Python. Run two Agents with separate AGC AgentWorkspaces (AWV) volumes. After both finish their initial orders, move Agent A to a new node while Agent B keeps writing to its own workspace.

## Demo video

https://github.com/user-attachments/assets/14b37d58-faea-4a04-966c-e3e2a7c50088

[Download MP4 (3:35)](media/openkruise-agents-on-agc-demo.mp4)

The demo uses Xiaoyi Mandarin narration and Chinese captions. At **1:57**, the unmodified E2B SDK claims a prewarmed Cube and receives it after the existing AWV is mounted. At **2:36**, the replay shows Agent B completing six synchronized writes to its own volume while Agent A safely unmounts and its volume reaches `RemoteReady`.

## Deployment design

The two upstream Helm charts install the Controller, Manager, and Gateway. The Controller reconciles Sandbox and SandboxSet objects and maintains the warm pool. The Manager serves E2B lifecycle calls on port `8080`. The Gateway forwards command and file requests on port `7788` to `agent-runtime`, also called envd. AGC isolates execution with `runtimeClassName: cube`. The Manager and Gateway Services use ClusterIP.

The example pins OpenKruise Agents `v0.6.0`, agent-runtime `v0.3.0`, and the E2B Python SDK `2.50.0`. The in-cluster SDK uses the Manager for lifecycle calls and the Gateway for commands and files. The verifier reads the bootstrap administrator key from a Kubernetes Secret to issue a tenant key for the test.

The generic pool starts one Cube in advance. The persistent workflow uses zero-replica workspace templates that mount an AWV PVC at `/workspace`. The example requests `fsGroup: 1000` so the envd workload user can write to the mount.

### One workspace per Agent

Bind a dedicated SandboxSet and AWV PVC to each tenant and Agent ID. For example, Agent A mounts `agent-a-workspace` and Agent B mounts `agent-b-workspace`. Both sandboxes use `/workspace` and each writes to its own backing volume. In this design, the application backend checks that the caller can access the Agent, then uses the unmodified E2B SDK to request its assigned template. Each template has a fixed PVC reference.

When an Agent moves to a different node, keep its PVC. Once the old Sandbox and Pod are gone and AWV CSI confirms unpublish, mount that PVC in the replacement Cube. Coordinate writes per workspace so Agent B can keep working on its own volume while Agent A moves. ReadWriteOnce limits where a volume can be mounted for writing. A workspace Lease coordinates writers for that workspace.

The runnable test acquires a Lease for each workspace, verifies that duplicate acquisition is rejected, and checks both Agents' mounts and file-token isolation before and after the handoff. The test launcher holds the Manager key. Application-level authorization for an Agent ID belongs to the application backend. The Manager key does not enforce this Lease.

In the pinned public v0.6.0 chart, a pool that declares the `csi` runtime does not become ready because the CSI injection template is missing. This example uses standard PVC mounting for persisted files. See the upstream [on-demand volume mounting guide](https://openkruise.io/kruiseagents/user-manuals/ondemand-volume-mount) and the [AGC workspace documentation](https://cloud.tencent.com/document/product/1814/139243).

For a shared warm pool where each Agent selects its existing PVC at claim time, use the [dynamic AWV lab](dynamic-awv/README.md). It uses the original E2B SDK and verifies concurrent writes to separate volumes during safe release.

## Architecture

```mermaid
flowchart LR
    SDK["In-cluster E2B Python SDK"] -->|"Create, connect, kill"| Manager["Sandbox Manager :8080"]
    Manager -->|"Claim from a SandboxSet"| K8s["Kubernetes API"]
    Controller["Sandbox Controller"] -->|"Manage sandboxes and warm pools"| K8s
    Controller --> Cold["On-demand AGC Cube"]
    Controller --> Warm["Prewarmed AGC Cube"]
    Controller --> A1["Agent A · node 1"]
    Controller --> A2["Agent A · node 2"]
    Controller --> B1["Agent B · separate Cube"]
    SDK -->|"Commands and files"| Gateway["Sandbox Gateway :7788"]
    Gateway -->|"envd :49983"| Cold
    Gateway -->|"envd :49983"| Warm
    Gateway --> A1
    Gateway --> A2
    Gateway --> B1
    A1 -->|"Mount and write to /workspace"| AWVA["AWV PVC · agent-a-workspace"]
    A2 -->|"Remount after node 1 unpublishes"| AWVA
    B1 -->|"Mount its own /workspace"| AWVB["AWV PVC · agent-b-workspace"]
```

## Prerequisites

- Kubernetes 1.29 or later with native sidecars, the `cube` RuntimeClass, and two Ready AMD64 Cube nodes with Ready AWV CSI node Pods. The nodes need the `agc.cloud.tencent.com/cube-ready=true` label.
- An existing AWV StorageClass (default `awv-btrfs`). The example provisions two 1 GiB RWO PVCs. The operator needs read access to PVs, nodes, and the AWV CSI node logs in `kube-system`.
- A test cluster without an existing OpenKruise Agents control plane. Use a kubeconfig with permission to install CRDs, webhooks, and cluster-level RBAC.
- `kubectl`, Helm 3, Python 3.10+, `uv`, and Make. The cluster needs access to the pinned Docker Hub images or the optional mirrors below.

### Pull the images

Install directly if the cluster can pull the Docker Hub images. If image pulls time out, mirror these same AMD64 digests to an accessible private registry. Set `IMAGE_MIRROR` to the registry and namespace prefix.

```sh
export IMAGE_MIRROR='YOUR_REGISTRY/YOUR_NAMESPACE'
crane copy \
  docker.io/openkruise/sandbox-manager@sha256:343901e4cd25a6b7dfff05d2083af26b0f498f543b79fab58047b3054a748187 \
  "$IMAGE_MIRROR/sandbox-manager:v0.6.0"
crane copy \
  docker.io/openkruise/sandbox-gateway@sha256:6f44dc4d5bcd606b4f8989a5bb9133ed066fe46d47ba84f15558db033de4bfa9 \
  "$IMAGE_MIRROR/sandbox-gateway:v0.6.0"
crane copy \
  docker.io/openkruise/agent-runtime@sha256:7d9a1475dd6a9c03b356bc9fe52b0984371d78feaa68f4c562adc14d585b21e9 \
  "$IMAGE_MIRROR/agent-runtime:v0.3.0"
export IMAGE_PULL_CONFIG='/path/to/pull-only-docker-config.json'
```

### Install

Run from the Cookbook repository root. Set `NAMESPACE` to use a different fresh test namespace.

```sh
export NAMESPACE=agc-openkruise-e2b
make example-setup EXAMPLE=openkruise-agents-on-agc
```

Setup verifies both Chart digests, installs the Controller, and then installs the Manager and Gateway. For the custom namespace, the script sets the Controller's webhook certificate namespace, leader election namespace, and service account identity. It filters the Ingress shipped by the Manager chart. Setup prepares the pinned SDK dependencies locally. The test uploads them to its in-cluster client Pod with `kubectl exec`.

## E2B application access

### Application developer

Get these settings from the cluster administrator. The client uses the same SDK settings inside and outside the cluster, with URLs reachable from its own network.

| Setting | Purpose |
| --- | --- |
| `E2B_API_URL` | Full Manager URL for creating, reconnecting to, and destroying sandboxes. |
| `E2B_SANDBOX_URL` | Full Gateway URL for `commands.run` and file operations. |
| `E2B_API_KEY` | Tenant key issued by the administrator and injected from the application's secret store. The SDK handles each sandbox's envd access token automatically. |
| `E2B_TEMPLATE` | Template ID read by the sample below. A workspace template binds the assigned AWV PVC and mounts it at `/workspace`. |

Install with `python -m pip install 'e2b==2.50.0'` and set the environment variables above. The following example uses an AWV template. The application backend acquires the workspace write lease before creating the sandbox. If a previous writer exists, wait for it to release the mount first.

```python
import os

from e2b import Sandbox

sandbox = Sandbox.create(
    template=os.environ["E2B_TEMPLATE"],
    timeout=300,
    request_timeout=90,
    metadata={"e2b.agents.kruise.io/create-on-no-stock": "true"},
)
try:
    sandbox.files.write("/workspace/e2b-input.txt", "hello AGC\n")
    sandbox.commands.run("cp e2b-input.txt e2b-result.txt", cwd="/workspace")
    print(sandbox.files.read("/workspace/e2b-result.txt").strip())
finally:
    sandbox.kill()
```

Expected output is `hello AGC`. The AWV templates have zero warm replicas, so `create-on-no-stock` enables on-demand creation. To use a generic warm-pool template, set its template ID, omit this metadata, and use `/tmp` for the sample's file paths and working directory. Use `Sandbox.connect(sandbox_id)` to reconnect to a running sandbox. After deletion, wait for the AWV mount to be released, then create a replacement from the same workspace template.

### Cluster administrator

1. **Prepare the templates.** Create the SandboxSet in the business tenant's namespace. For an AWV task, bind the Agent's PVC in its template and make it writable at `/workspace`. This example's `make example-run` creates the test templates. Use `kubectl -n "$NAMESPACE" get svc sandbox-manager sandbox-gateway` to check the endpoints and `kubectl -n "$NAMESPACE" get sandboxset` to check the template names.
2. **Provide two reachable URLs.** The Cookbook validates the in-cluster ClusterIP path below.

   | Client location | `E2B_API_URL` | `E2B_SANDBOX_URL` |
   | --- | --- | --- |
   | Same cluster, using the example namespace `agc-openkruise-e2b` | `http://sandbox-manager.agc-openkruise-e2b.svc.cluster.local:8080` | `http://sandbox-gateway.agc-openkruise-e2b.svc.cluster.local:7788` |
   | Outside the cluster, with a separately configured HTTPS entry point | `https://api.e2b.example.com` routed to Manager port `8080` | `https://gateway.e2b.example.com` routed to Gateway port `7788` |

   For the upstream two-URL HTTPS setup, configure DNS reachable from the application network, route each hostname to its Service, and supply a TLS certificate covering both names. Preserve the `api.e2b.example.com` HTTP `Host` for the Manager so it can infer the base domain. Preserve the SDK's sandbox routing and authentication headers at the Gateway. The chart's `e2b.domain` sets hostnames for its bundled Ingress. The Cookbook filters out that Ingress, and the administrator configures any external entry point separately. See [OpenKruise E2B URL configuration](https://openkruise.io/kruiseagents/user-manuals/e2b-client#3-external-access-using-e2b-url-parameters).
3. **Issue the tenant key.** Call `POST /api-keys` on the Manager with the administrator key in the `X-API-KEY` header, for example with `{"name":"orders-backend","teamName":"agc-openkruise-e2b"}`. Set `teamName` to the existing business namespace. Deliver the response's `key` through the secret store. Hand off the two full URLs, tenant key, approved template ID, and workspace path. From the application's network, use the tenant key to create a sandbox, run a command, read a file, and destroy the sandbox. See [OpenKruise API keys and teams](https://openkruise.io/kruiseagents/user-manuals/api-keys-and-teams#create-api-key).

## Run and verify

```sh
make example-run EXAMPLE=openkruise-agents-on-agc
kubectl -n "$NAMESPACE" get sandboxset,sandbox,pod,pvc
```

Set `AWV_STORAGE_CLASS` if your cluster uses a different AWV StorageClass name. Run the test once per fresh namespace.

The script verifies that the cold template has no running Pods and that the warm template has one available Cube. The SDK uploads different input CSVs to the two sandboxes, calls `commands.run`, and reads each `result.json` back through the file API.

| Check | Expected result |
| --- | --- |
| Cold creation and reconnect | The cold Cube returns `{"paid": 50}`. Reconnecting to the same sandbox returns the original file. |
| Warm delivery and isolation | The warm Cube returns `{"paid": 7}`. Its Pod UID and main container ID match their values before the claim. The warm pool replenishes with a different ready Cube. Both sandboxes maintain separate files at the same path. |
| Authentication and reclamation | An invalid Manager key and a different sandbox's file token are denied. Explicit deletion and TTL expiration remove the relevant Sandbox and Pod. |

### Concurrent writes, isolation, and node handoff

| Check | Expected result |
| --- | --- |
| Separate volumes and concurrent tasks | The Pod templates mount separate AWV PVCs with distinct PVs and volume handles. Two SDK client threads run overlapping write-and-read operations. Both write `/workspace/result.json`. A returns `{"paid": 50}` and B returns `{"paid": 7}`. |
| Cross-workspace reads | Each Agent sees its own marker and cannot see the peer's marker in its mount. The Gateway returns HTTP 401 or 403 when either Agent's envd token is used for a file read on the other sandbox. These checks repeat after A is recreated. |
| A resumes on a different node | The verifier kills A and waits for the original Sandbox and Pod to disappear and the matching CSI `node_unpublish_done`. It mounts A's original PVC on another node, verifies the prior files and SHA-256, adds one paid order, and reads `{"paid": 65}`. |
| B keeps writing | B writes and reads back four markers before A stops, after A's old volume attachment is released and before its replacement, while A's replacement is requested, and after A resumes. B keeps the same sandbox, Pod UID, and main container ID. |

The default evidence file is `.local/$NAMESPACE/validation.json` inside the example. The workspace stores files, and the replacement starts a new process. Code Interpreter `run_code`, VM pause and resume, abrupt node failure, and public HTTPS are outside this test.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| The Controller does not become ready | Read the Controller logs. If it requests a webhook Secret in `sandbox-system`, inspect the namespace, leader election parameter, and service account identity in the deployment. |
| The Gateway or a warm Cube stays pending | Inspect Pod events, image access, and envd readiness on port `49983`. The warm Cube requires a Cube-ready node. |
| Create works, but commands or files fail | Check the Manager `api_url` on port `8080` and the Gateway `sandbox_url` on port `7788`. The envd access token must belong to the target sandbox. |
| The workspace is mounted but command writes fail | Check the volume permissions and the envd user's UID/GID. This template uses `fsGroup: 1000`. |
| The handoff waits for AWV unpublish | Check the old node's CSI logs and storage state. Keep the Lease and PVC in place until you have confirmed that the old writer stopped and the exact volume was safely unpublished. |

## Clean up

Check that you are operating on the example namespace before removing its templates and workloads.

```sh
kubectl -n "$NAMESPACE" delete sandboxset "$NAMESPACE-cold" "$NAMESPACE-warm" \
  "$NAMESPACE-workspace-a" "$NAMESPACE-workspace-b" "$NAMESPACE-workspace-a-resume" --ignore-not-found
kubectl -n "$NAMESPACE" delete sandboxes.agents.kruise.io --all --ignore-not-found
kubectl -n "$NAMESPACE" delete pod e2b-sdk-client --ignore-not-found
helm uninstall agents-sandbox-manager -n "$NAMESPACE" --wait
helm uninstall agents-sandbox-controller -n "$NAMESPACE" --wait
kubectl -n "$NAMESPACE" get pods
```

Before deleting the namespace, verify that all workspace writers are gone and CSI has finished unpublishing the volume. Deleting the namespace deletes the PVC. With the `Delete` reclaim policy, this reclaims the backing volume. To keep the workspace, keep its namespace and PVC.

```sh
kubectl delete namespace "$NAMESPACE"
```

Helm retains the Controller CRDs and the Manager's retained policy CRDs. Verify that the API group has no other users or objects before deleting the CRDs created for this test. Remove dedicated mirrors and local test credentials when you finish.

See [OpenKruise Agents v0.6.0](https://github.com/openkruise/agents/releases/tag/v0.6.0), the [installation guide](https://openkruise.io/kruiseagents/installation), and the [E2B client guide](https://openkruise.io/kruiseagents/user-manuals/e2b-client).
