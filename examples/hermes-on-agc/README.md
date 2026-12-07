# Hermes Agent on AGC

[简体中文](README_zh.md) · [Validation](validation.md)

Run a paid-order report in Hermes Agent and continue the same conversation after moving the Gateway to another Cube node. The first request writes a CSV. The follow-up reads the original files and adds a breakdown by region.

## Demo video

https://github.com/user-attachments/assets/5108990b-ed8f-456a-abe8-bc28499733b2

[Download MP4 (2:29)](media/hermes-agent-on-agc-demo.mp4)

The video has Mandarin narration by Xiaoyi and Chinese captions. It shows a real Runs API order task, the CSV written inside Cube, and how the original session and files were recovered after a cross-node rebuild. The demonstration uses deterministic model responses.

## Deployment design

One Deployment runs one Hermes Gateway in a Cube Pod. The local terminal backend executes in that Pod. A single-writer AgentWorkspaces (AWV) claim stores the Hermes home at `/opt/data` and exposes its workspace subdirectory at `/workspace`. The Gateway and its tools share the instance's trust boundary. The deployment sets `HERMES_WRITE_SAFE_ROOT=/workspace` for the `write_file` and `patch` tools. Give each owner a separate instance, PVC, and API key. The example uses loopback port forwarding with bearer authentication and keeps the model fixture on an internal Service. [Hermes container image](https://hermes-agent.nousresearch.com/docs/user-guide/docker) · [AGC Cube isolation](https://cloud.tencent.com/document/product/1814/139345)

## Architecture

```mermaid
flowchart LR
    UserA["User A"] <-->|"Runs API · API Key A"| GatewayA
    UserB["User B"] <-->|"Runs API · API Key B"| GatewayB

    subgraph AGC["One AGC cluster"]
        subgraph CubeA["Hermes A · Cube Pod"]
            GatewayA["Hermes Gateway A"] --> ToolsA["Local terminal and file tools"]
        end
        subgraph CubeB["Hermes B · Cube Pod"]
            GatewayB["Hermes Gateway B"] --> ToolsB["Local terminal and file tools"]
        end
        GatewayA -->|"/opt/data"| VolumeA["Single-writer AWV PVC A"]
        ToolsA -->|"/workspace"| VolumeA
        GatewayB -->|"/opt/data"| VolumeB["Single-writer AWV PVC B"]
        ToolsB -->|"/workspace"| VolumeB
        GatewayA <-->|"Chat Completions"| Model["Model endpoint · may be shared"]
        GatewayB <-->|"Chat Completions"| Model
    end
```

To run several instances with the Cookbook commands, set a distinct `HERMES_NAMESPACE` and `HERMES_KEY_FILE` for each instance and run the setup and run commands below for each instance. Independent instances can also share a namespace. A and B were tested in the same namespace and on the same node. Their workspace files stayed separate, and both instances returned `401` when given the other's API key. [Validation record](validation.md#固定模型响应和真实-cube-执行)

## Prerequisites

- An AMD64 AGC cluster with a ready Cube node, the cube RuntimeClass, and an AWV StorageClass that supports `ReadWriteOncePod`. Use two schedulable Cube nodes for the move.
- kubectl, Bash, Python 3.9 or later, curl, and access to create and delete an isolated test namespace and its workloads, ConfigMaps, Secret, Service and PVC. The client also needs Pod exec and port-forward access. A cluster administrator can confirm the AWV handoff from the source node's CSI logs.
- Image access from the nodes. The example pins the Nous Research v0.23.6 AMD64 manifest. Set `HERMES_IMAGE` to a private mirror of the same digest when needed. If the mirror requires authentication, create a pull Secret in the example namespace and set `HERMES_PULL_SECRET` before applying the model and runtime. [Release](https://github.com/NousResearch/hermes-agent/releases/tag/v0.23.6) · [AGC cluster setup](https://cloud.tencent.com/document/product/1814/138532)

## Deploy and run the first task

From the repository root, select the test cluster in your kubeconfig and run the following commands.

```sh
kubectl config current-context
kubectl get runtimeclass cube
kubectl get storageclass awv-btrfs
export HERMES_NAMESPACE="hermes-agc-$(date +%Y%m%d%H%M%S)"
export HERMES_KEY_FILE="$(mktemp)"
make example-setup EXAMPLE=hermes-on-agc
make example-run EXAMPLE=hermes-on-agc
```

The client forwards a loopback port, uploads a synthetic CSV, and submits a request to `POST /v1/runs`. Keep the session ID from the client output. The run should report completed and return “Paid total 50.” The entry point also reads `/workspace/summary.csv` from the Pod and checks the row paid,50. For each demonstration prompt, Hermes runs the calculation with terminal, then uses the file tools to save the verified rows in Cube. [Runs API](https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server#runs-api-streaming-friendly-alternative)

For an authenticated image mirror, create the intended namespace, label it `app.kubernetes.io/part-of=hermes-agc-validation`, and create its image pull Secret before running setup. Set `HERMES_NODE_HOSTNAME` before setup to pin the first instance to a specific Cube node.

## Move to another Cube node

1. Record the source Pod name, node and UID, the PVC UID and PV, and both file hashes. Choose a different Ready AMD64 Cube node and copy its `kubernetes.io/hostname` label.

   ```sh
   kubectl -n "$HERMES_NAMESPACE" get pods -l app=hermes-a -o wide
   SOURCE_POD=$(kubectl -n "$HERMES_NAMESPACE" get pod -l app=hermes-a -o jsonpath='{.items[0].metadata.name}')
   kubectl -n "$HERMES_NAMESPACE" get pod "$SOURCE_POD" -o jsonpath='{.metadata.uid}{"\n"}'
   kubectl -n "$HERMES_NAMESPACE" get pvc hermes-a -o jsonpath='{.metadata.uid}{" "}{.spec.volumeName}{"\n"}'
   kubectl -n "$HERMES_NAMESPACE" exec "$SOURCE_POD" -c hermes -- sha256sum /workspace/orders.csv /workspace/summary.csv
   ```

2. Stop the writer gracefully. Check source CSI logs for `node_unpublish_done` matching the old Pod UID and volume handle, and `runtime_close_remote_ready` for that handle. Continue after both checks pass.

   ```sh
   kubectl -n "$HERMES_NAMESPACE" exec "$SOURCE_POD" -c hermes -- sync
   kubectl -n "$HERMES_NAMESPACE" scale deployment/hermes-a --replicas=0
   kubectl -n "$HERMES_NAMESPACE" wait --for=delete "pod/$SOURCE_POD" --timeout=120s
   ```

3. Apply the same Deployment to the second node and confirm that its Pod UID changed and the PVC UID and original file hashes match.

   ```sh
   export TARGET_HOSTNAME=REPLACE_WITH_SECOND_NODE_HOSTNAME
   python3 examples/hermes-on-agc/deploy.py runtime hermes-a \
     --namespace "$HERMES_NAMESPACE" --node "$TARGET_HOSTNAME"
   kubectl -n "$HERMES_NAMESPACE" rollout status deployment/hermes-a --timeout=240s
   kubectl -n "$HERMES_NAMESPACE" get pods -l app=hermes-a -o wide
   kubectl -n "$HERMES_NAMESPACE" get pvc hermes-a -o jsonpath='{.metadata.uid}{" "}{.spec.volumeName}{"\n"}'
   kubectl -n "$HERMES_NAMESPACE" exec deploy/hermes-a -c hermes -- sha256sum /workspace/orders.csv /workspace/summary.csv
   ```

4. In one terminal, forward the new Pod's API. In another, continue with the session ID from the first run. The follow-up request sends only the new instruction. Hermes loads the earlier transcript from AWV. The new file should contain north,42 and south,8.

   ```sh
   kubectl -n "$HERMES_NAMESPACE" port-forward --address=127.0.0.1 deployment/hermes-a 18642:8642
   ```

   ```sh
   export SESSION_ID=REPLACE_WITH_FIRST_RUN_SESSION_ID
   python3 examples/hermes-on-agc/task.py regions --session "$SESSION_ID" --key "$HERMES_KEY_FILE"
   kubectl -n "$HERMES_NAMESPACE" exec deploy/hermes-a -c hermes -- cat /workspace/by-region.csv
   ```

## Troubleshooting and cleanup

| Symptom | Check |
| --- | --- |
| Pod is Pending or initializing | Inspect Pod events. Check the Cube node selector, the AWV claim, and access to the pinned image. Wait for the Cube and the Gateway readiness probe before forwarding. |
| File tool reports a safe-root denial | Check that the Deployment passes `HERMES_WRITE_SAFE_ROOT=/workspace` and that the target is under /workspace. |
| HTTP 401 | Check that the API key file belongs to the instance being forwarded. |
| Replacement Pod cannot mount the PVC | Check old Pod deletion and the AWV source-node handoff for the same volume handle. |
| Follow-up asks for the earlier task | Verify that the first run completed, reuse its session ID, and verify that the replacement Pod has the same PVC. |

This example covers session and file continuity after a completed task and an orderly move. In-flight tasks, memory checkpoints, public endpoints and production multi-tenancy are outside its scope.

Stop port forwarding and remove the example resources when finished. A StorageClass with a Delete reclaim policy also deletes the workspace data.

```sh
make -C examples/hermes-on-agc cleanup
```
