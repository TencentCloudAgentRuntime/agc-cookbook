# Run AgentScope Service on AGC

[简体中文](README_zh.md) · [Validation record](validation.md)

Run AgentScope 2.0.13 with two independent, persistent workspaces. Each user sends an order deduplication task. AgentScope starts one Cube and mounts one AWV for each session as needed. Both tasks fail a unit test, repair the code, then pass the tests. Move A's workspace to another node and run the tests again from the original session while B keeps working.

## Demo video

https://github.com/user-attachments/assets/9d978cdc-88fb-434b-913e-946bbd22c071

[Download MP4 (2:15)](media/agentscope-on-agc-demo.mp4)

Mandarin narration by Xiaoyi with Chinese captions. The video uses recorded AGC validation output to show the order repair, file isolation across two Cube workspaces, and A resuming its original session and AWV on another node while B keeps running. The model uses deterministic responses.

## Deployment design

AgentScope Service accepts tasks, calls the model, and serves SSE events. Redis keeps session and event state and persists it to a CBS disk. Each Cube mounts an AWV at `/workspace` for project files. When a Cube is rebuilt, Redis supplies the conversation history and AWV supplies the files. This lets the service release an idle execution instance and reconnect the same workspace later.

[app.py](app.py) uses AgentScope's `K8sWorkspaceManager` and `K8sWorkspace` with `PER_SESSION` isolation. It sets `runtimeClassName: cube` and a non-root identity on workspace Pods. AgentScope runs Bash and transfers files through the Kubernetes API. The image contains the Python dependencies and the workspace gateway, so workspaces can start with egress disabled. Closing a workspace retains its PVC. The adapter uses private extension points in 2.0.13. Recheck provisioning, tool execution, and workspace recovery when upgrading.

The ClusterIP Service is reached through port forwarding. A and B use independent demo tokens, and the service derives their user IDs from those tokens. A deterministic model endpoint generates the example tool calls. The demo sessions preauthorize Bash inside their isolated Cubes. A separate operator token authorizes the handoff. Placement overrides live in the service process, so keep its single replica running during the handoff.

## Architecture

```mermaid
flowchart LR
    Client["Demo clients A and B"] -->|"Private API and SSE"| Service["AgentScope Service"]
    Service -->|"Sessions and message bus"| Redis["Redis · AOF"]
    Redis --- CBS[("CBS")]
    Service -->|"OpenAI-compatible API"| Fixture["Deterministic model"]
    Service -->|"Create Pods / PVCs, exec, and file I/O"| K8s["Kubernetes API"]
    K8s --> A["A's Cube"]
    K8s --> B["B's Cube"]
    A --- AWVA[("A's AWV")]
    B --- AWVB[("B's AWV")]
    K8s -.->|"Recreate after the source volume persists"| AR["A's Cube · second node in the same zone"]
    AR --- AWVA
```

## Prerequisites

- An AMD64 AGC cluster with the `cube` RuntimeClass, an AWV StorageClass (`awv-btrfs` by default), and a CBS StorageClass.
- Two healthy Cube nodes in the same zone. Use an administrator kubeconfig that can manage the demo namespace and RBAC, inspect nodes, and read the AWV CSI node logs in `kube-system`.
- An image registry that the cluster can pull from. Install `kubectl`, Python 3.10+, Make, `uv`, and Docker Buildx locally. The example uses `crane` to mirror the official AMD64 Redis image.

Set these variables from the repository root. Replace the placeholders with values from your environment.

```sh
export NAMESPACE=agentscope-on-agc
export DEMO_STATE="$HOME/.local/share/agentscope-on-agc"
export CBS_STORAGE_CLASS='YOUR_CBS_STORAGE_CLASS'
export CUBE_SOURCE_NODE='YOUR_FIRST_CUBE_NODE'
export CUBE_TARGET_NODE='YOUR_SECOND_CUBE_NODE'
export CUBE_TARGET_NODES="$CUBE_SOURCE_NODE,$CUBE_TARGET_NODE"
export IMAGE_REPO='YOUR_REGISTRY/YOUR_NAMESPACE'
export APP_IMAGE="$IMAGE_REPO/agentscope:2.0.13"
export REDIS_IMAGE="$IMAGE_REPO/redis:7.4.12"
kubectl get nodes -l 'agc.cloud.tencent.com/cube-ready=true,kubernetes.io/arch=amd64' \
  -L topology.kubernetes.io/zone
```

### Build the images

`prepare-image.sh` creates a separate build context with pinned Linux AMD64 Python dependencies and the gateway scripts. Buildx needs `linux/amd64` support, including when run on an ARM host. If you already have the example images, set `APP_IMAGE` and `REDIS_IMAGE` to those references. You can deploy by digest.

```sh
build_root="$(mktemp -d)"
sh examples/agentscope-on-agc/prepare-image.sh "$build_root/context"
docker buildx build --platform linux/amd64 --push -t "$APP_IMAGE" "$build_root/context"
crane copy \
  docker.io/library/redis@sha256:db5f4f7bb77caf012de2902f3b4667ff020a9e6b67e4216a027b58f72ba90eb4 \
  "$REDIS_IMAGE"
```

### Deploy and access the service

Create a fresh namespace for this example. If your registry requires authentication, create an image-pull Secret in that namespace first and set `IMAGE_PULL_SECRET` to its name.

```sh
kubectl create namespace "$NAMESPACE"
kubectl label namespace "$NAMESPACE" app.kubernetes.io/part-of=agentscope-on-agc
make example-setup EXAMPLE=agentscope-on-agc
make example-run EXAMPLE=agentscope-on-agc
make -C examples/agentscope-on-agc access
```

Keep port forwarding active. From a second shell with the same variables, check that `http://127.0.0.1:18091/health` reports `status: ok`. The deployment generates credentials and the checks store results under `DEMO_STATE`. Use a dedicated directory and restrict access to it.

## Run the first task

```sh
make -C examples/agentscope-on-agc verify
kubectl -n "$NAMESPACE" get pods -l agentscope.workspace=true -o wide
kubectl -n "$NAMESPACE" get pvc
```

The script submits two tasks concurrently and checks both Bash executions over SSE. The first run exposes the duplicate charge (17 versus 10). After the repair, both unit tests pass. The clients download `result.txt` from their sessions and compare the exact bytes. Expect two Cube Pods, two AWV PVCs, and one Redis PVC. The first image pull can take time.

### Resume on another node

```sh
make -C examples/agentscope-on-agc handoff
```

The script verifies that A and B cannot read each other's results, then closes A's idle workspace and retains its PVC. B reruns its tests in the original session. Before submitting a new turn to A's original session, the script checks that the old Pod has disappeared and the source AWV CSI logs contain `node_unpublish_done` and `runtime_close_remote_ready`. A's node and Pod UID change. The original PVC UID, PV UID, volume handle, and SHA-256 hashes of the code, tests, and result match. B keeps the same Pod UID. The script writes `$DEMO_STATE/handoff.json`.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| The service stays unready | Check `kubectl -n "$NAMESPACE" logs deployment/agentscope` and the Redis logs. Verify image-pull access and the Redis CBS claim binding. |
| The first task stalls or fails | Describe the Cube Pod and AWV PVC. Check node labels, zone, storage quota, and image-pull status. Read the SSE evidence under `DEMO_STATE`. The workspace manager can initialize the workspaces sequentially on the first run. |
| AWV unmount or persistence is missing | Keep A parked while checking source node health, CSI log access, and the volume state. Confirm persistence before requesting another run in A's session. |
| The replacement Pod cannot schedule | Check the Cube labels and zone for both nodes, then inspect the original PV's topology constraints. |

## Clean up

Stop port forwarding. Before destroying the example data, record the PVCs' PV names and reclaim policies. For a CBS class using `Retain`, verify the Redis PV's claim reference and volume handle, then set the reclaim policy of that test PV to `Delete` or follow your administrator's procedure for deleting the backing disk.

```sh
kubectl -n "$NAMESPACE" get pvc
kubectl delete namespace "$NAMESPACE"
kubectl delete clusterrolebinding "${NAMESPACE}-read-namespace"
kubectl delete clusterrole "${NAMESPACE}-read-namespace"
```

After confirming PV and disk reclamation, remove the dedicated test images, pull credentials, local test tokens, and build directory.

See [AgentScope 2.0.13](https://github.com/agentscope-ai/agentscope/releases/tag/v2.0.13), [K8sWorkspace source](https://github.com/agentscope-ai/agentscope/blob/v2.0.13/src/agentscope/workspace/_k8s/_k8s_workspace.py), and [AGC AWV documentation](https://cloud.tencent.com/document/product/1814/139243).
