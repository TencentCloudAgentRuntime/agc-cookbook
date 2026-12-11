# OpenSandbox on AGC with independent AWV workspaces

[简体中文](README_zh.md)

Run the upstream OpenSandbox Python SDK on Tencent Cloud Agent Cluster (AGC). Two agents use independent Agent Workspace Volumes (AWV) mounted at `/workspace`. Agent A moves to a new Cube after its old writer releases the volume. Agent B keeps writing from its original Cube during the move.

## Demo video

https://github.com/user-attachments/assets/24a2dac3-c03b-40ec-b00e-2068eab50ee9

[Download the MP4 (1:57)](media/opensandbox-on-agc-demo.mp4)

Mandarin narration by Xiaoyi with Chinese captions. The video replays AGC validation evidence. The upstream SDK walkthrough starts at **0:27**, B’s writes during A’s safe release at **0:57**, and A’s cross-node workspace handoff at **1:13**.

## Deployment design

The cluster administrator installs or supplies the OpenSandbox 1.2.0 CRDs and Controller, selects two healthy Cube hosts, and creates one AWV PVC in each of two lab namespaces. The example deploys the upstream Server and Gateway Helm charts in each namespace and uses the shared Controller. The Server uses BatchSandbox **template mode** to put the Cube RuntimeClass and node selector on workload Pods and to accept the PVC supplied when the application creates a sandbox.

The application developer uses the upstream `opensandbox==1.2.0` package. The administrator provides the matching Server address, Gateway reachability, API key, and PVC name. The SDK calls Server for lifecycle operations and uses the Gateway endpoint returned by Server for files and commands. In this example, both services are reached through local port forwarding and each namespace has separate credentials.

### Architecture

```mermaid
flowchart LR
    SDK["Application / OpenSandbox Python SDK 1.2.0"]
    CTRL["Shared OpenSandbox Controller 1.2.0"]

    subgraph A["Agent A namespace"]
        SA["Server A"]
        GA["Gateway A"]
        BA["BatchSandbox A"]
        A1["Initial Cube on source host"]
        A2["New Cube on target host"]
        VA["PVC A / AWV A"]
        SA --> BA
        GA --> A1
        GA --> A2
        BA --> A1
        BA -.-> A2
        A1 -->|"release writer"| VA
        A2 -->|"mount original volume"| VA
    end

    subgraph B["Agent B namespace"]
        SB["Server B"]
        GB["Gateway B"]
        BB["BatchSandbox B"]
        B1["Original Cube on source host"]
        VB["PVC B / AWV B"]
        SB --> BB --> B1
        GB --> B1
        B1 -->|"continue writing"| VB
    end

    SDK --> SA
    SDK --> GA
    SDK --> SB
    SDK --> GB
    CTRL --> BA
    CTRL --> BB
```

## Prerequisites

- An AGC kubeconfig context, two schedulable AMD64 nodes with the `agc.cloud.tencent.com/cube-ready=true` label, `RuntimeClass/cube`, and AWV CSI ready on both nodes. The example defaults to the `awv-btrfs` StorageClass with `WaitForFirstConsumer`.
- A working [OpenSandbox 1.2.0 Kubernetes installation](https://github.com/opensandbox-group/OpenSandbox/tree/62a64f0b48cdd6b410f36e53c74dc7559c87719a/manifests) with the base CRDs and shared Controller. The example reuses the Controller and installs its own namespaced Server and Gateway.
- Administrator access for Helm releases, lab namespaces, PVCs, and the Gateway's read-only `list/watch` permission on BatchSandbox resources across namespaces. The verifier reads nodes, PVs, lab workloads and credentials, and the AWV CSI node logs. Server write permissions are namespaced. Choose separate application credentials for each agent.
- Git, Helm, kubectl, Make, and uv on the client. The example uses a Python 3.13 virtual environment. Allow local ports `19080`, `19081`, `19288`, and `19289` for the verifier.

## Deploy and run

Run these commands from the Cookbook repository root. Use the target kubeconfig context and the value of the `kubernetes.io/hostname` label for each node. Choose a fresh prefix for the two lab namespaces. If your nodes require a mirror, [configure image access](#use-a-reachable-image-mirror) before setup.

```sh
export CONTEXT='your-agc-context'
export SOURCE_NODE='source-node-hostname'
export TARGET_NODE='target-node-hostname'
export PREFIX='opensandbox-awv-example'

kubectl --context "$CONTEXT" get nodes -l agc.cloud.tencent.com/cube-ready=true \
  -L kubernetes.io/hostname
kubectl --context "$CONTEXT" get runtimeclass cube
kubectl --context "$CONTEXT" get storageclass awv-btrfs

make example-setup EXAMPLE=opensandbox-on-agc
make example-run EXAMPLE=opensandbox-on-agc
```

Setup creates `<prefix>-a` and `<prefix>-b`, installs the two Server/Gateway pairs, and pre-pulls the execution images on the source and target hosts. The verification script forwards only to `127.0.0.1` and closes its port forwards on exit. You can pass `STORAGE_CLASS`, `UPSTREAM`, and `EVIDENCE` to Make to select another compatible StorageClass, a checked-out copy of the pinned upstream source, or the location of the run report.

### Use a reachable image mirror

The default references use Docker Hub. If pulls time out, mirror the AMD64 images under the names `server`, `ingress`, `execd`, and `python` in a registry the nodes can reach. Preserve the manifest digests listed in [lab.py](lab.py) and keep the release tags on Server and Gateway. Set the same environment variables for setup and run. Use an absolute path to a Docker config with read access for a private registry.

```sh
export OPENSANDBOX_LAB_MIRROR='registry.example.com/opensandbox-lab'
export OPENSANDBOX_LAB_PULL_CONFIG='/path/to/pull-only/config.json'
```

For a public mirror, leave `OPENSANDBOX_LAB_PULL_CONFIG` unset.

### First application task

[verify.py](verify.py) runs the complete SDK example. For each agent, it calls `Sandbox.create()` with `secure_access=True` and an existing `PVC` mounted at `/workspace`. It sets `createIfNotExists=False` and `deleteOnSandboxTermination=False` so the administrator owns the workspace lifecycle. The verifier uploads an orders CSV and a 1 MiB payload through the SDK, runs Python through `sandbox.commands.run()`, and reads the result back through `sandbox.files`. The initial results are **195 for A** and **70 for B**.

During the handoff, the SDK destroys A's old sandbox. The administrator side waits for its Pod to disappear, zero remaining claim consumers, a CSI `node_unpublish_done` record matching the old Pod UID and volume handle, and the volume's `RemoteReady` placement phase. It updates only Server A's BatchSandbox template. Then the SDK creates a new sandbox on the target node and points it at the same PVC. The new sandbox reads the original payload and result, then updates A's result to **200**. This procedure restores the on-disk workspace into a new sandbox and Python process on another healthy node.

### Verify the result

The run should print `passed` and write `.local/<prefix>-validation.json` inside the example directory. Check these results.

| Check | Expected result |
| --- | --- |
| Independent AWV and access | A and B write their own data concurrently. PVC UIDs and CSI volume handles differ. Neither sees the other's marker file. The Gateway rejects each agent's token on the peer route. |
| A's node handoff | The node, Pod UID and sandbox ID change. The PVC UID, PV and CSI volume handle stay the same. The 1 MiB payload is intact, and the new execution reads 195 and writes 200. |
| B continues writing | The sandbox ID, Pod UID and container ID stay the same, with zero restarts. Each of the release, remount and post-recovery windows contains an acknowledged `fsync` write. The sequence in B's file matches every acknowledgement. |
| Safe release | The final A and B sandboxes disappear, both PVCs are retained until cleanup, and both volumes return to `RemoteReady`. |

See the [AGC validation record](validation.md) for the first run and clean replay.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| PVC stays Pending before the first sandbox | `WaitForFirstConsumer` binds the claim when a Cube is scheduled. If it stays Pending after creation, inspect the Pod and PVC events and the AWV CSI nodes. |
| Gateway stays unready | Check the one-character route key ID and confirm that the Gateway identity can list and watch BatchSandboxes. Version 1.2.0 starts a cluster-wide read-only informer even with a namespace-scoped data plane. |
| Execution image pulls time out | Check events in `<prefix>-a`. Use the reachable-registry instructions and verify mirror digests and pull permissions. |
| A cannot safely release or remount | Check source-node health and the CSI logs for the old Pod UID and volume handle. Leave A stopped until zero consumers and `RemoteReady` are observed. |
| A run stops after creating a sandbox | Inspect the logged sandbox ID and its PVC before retrying. Let the SDK terminate remaining test sandboxes, confirm safe release, and use a fresh prefix for the next full run. |

## Cleanup

This deletes the two test namespaces and their test PVCs. With the example's `Delete` reclaim policy, cleanup also deletes the underlying test AWVs. The command checks for stopped sandboxes and safe volume release before deleting the lab resources.

```sh
make -C examples/opensandbox-on-agc cleanup
```

Upstream sources and license are pinned to [release-1.2.0](https://github.com/opensandbox-group/OpenSandbox/releases/tag/release-1.2.0). [Apache-2.0](https://github.com/opensandbox-group/OpenSandbox/blob/62a64f0b48cdd6b410f36e53c74dc7559c87719a/LICENSE)
