# Run multiple OpenCode replicas on AGC

[简体中文](README_zh.md) · [Validation](validation.md)

## Demo video

https://github.com/user-attachments/assets/dc5a1fe0-892f-4c7b-94f1-47612d488f66

[Download MP4 (1:46)](media/opencode-on-agc-demo.mp4)

The video has Mandarin narration by Xiaoyi and Chinese captions. It shows two OpenCode Web workspaces running in parallel and a planned cross-node handoff that keeps A’s original session and worktree. The demo uses deterministic model responses.

Two developers can ask OpenCode Web to fix a failing test in their own repositories at the same time. When workspace A moves to another node, B can keep working. A returns at the same address with its original session and uncommitted changes.

## Deployment design

- **Two entry replicas.** A private ClusterIP Service distributes requests to two Caddy Pods. Two ports route traffic to fixed workspaces. This example uses local port forwarding.
- **Parallel workspaces.** A and B have separate OpenCode V2 servers, credentials, and volumes. Shell commands run inside the corresponding Cube. A CBS volume stores SQLite session data, while an AWV volume stores the Git repository and results. Each workspace has one active writer. Add independent workspaces to serve more developers.
- **Planned handoff within one zone.** The handoff command requires healthy nodes and idle sessions. It stops the source Pod and verifies CBS detachment and AWV unmount and remote persistence before starting the replacement. Failover after a node becomes unreachable requires verification that the old instance has lost write access. [OpenCode shell tool](https://opencode.ai/docs/tools/) · [AgentWorkspaces](https://cloud.tencent.com/document/product/1814/139243) · [CBS zone constraints](https://cloud.tencent.com/document/product/457/67078)

### Architecture

```mermaid
flowchart LR
    Dev["Developer Web UI"] --> Entry["Private Service"]
    Entry --> Edge["Caddy × 2"]
    Edge -->|"Workspace A"| A["Cube A · OpenCode"]
    Edge -->|"Workspace B"| B["Cube B · OpenCode"]
    A --> DataA[("A's CBS session volume and AWV repository")]
    B --> DataB[("B's CBS session volume and AWV repository")]
    A --> Model["Model service"]
    B --> Model
    Handoff["Planned handoff command"] -. "Source stops and releases storage" .-> NewA["Another node · Cube A′"]
    NewA -. "Reattach existing volumes" .-> DataA
```

## Prerequisites

Use two AMD64 Cube nodes in the same availability zone and the `cube` RuntimeClass. Each workspace uses a 10 GiB CBS claim with `ReadWriteOnce` and a 10 GiB AWV claim with `ReadWriteOncePod`. The nodes must be able to pull the runtime, fixture, and entry images. Planned handoff requires read access to Nodes, PVs, VolumeAttachments, and the source AWV CSI logs, plus permission to manage Deployments and Leases in the example namespace.

The Dockerfile bundles OpenCode v2.4.5 and Git 2.52.0, includes the [upstream MIT license](LICENSE-opencode.txt), and runs as UID 1000. Build and push it to a registry accessible from the cluster, then use the resulting digest. [OpenCode release](https://github.com/anomalyco/opencode/releases/tag/v2.4.5)

```sh
export RUNTIME_REPO='<registry>/<namespace>/opencode-runtime'
docker build --platform linux/amd64 -t "$RUNTIME_REPO:2.4.5" examples/opencode-on-agc
docker push "$RUNTIME_REPO:2.4.5"
export OPENCODE_RUNTIME_IMAGE="$RUNTIME_REPO@sha256:<digest>"
export CBS_STORAGE_CLASS='<same-zone-cbs-class>'
export AWV_STORAGE_CLASS=awv-btrfs
export OPENCODE_NAMESPACE="opencode-example-$(date +%s)"
```

For a private registry, create a pull Secret in the namespace and set `OPENCODE_PULL_SECRET`. Use `OPENCODE_FIXTURE_IMAGE` and `OPENCODE_EDGE_IMAGE` for regional copies. Set `OPENCODE_NODE_A` and `OPENCODE_NODE_B` to place the initial workspace Pods on specific nodes. The default model fixture returns deterministic responses that drive actual Shell calls. To use a real provider, set `OPENCODE_CONFIG_FILE` to your V2 config file, `OPENCODE_MODEL_SECRET` to a Secret supplying provider environment variables, and `OPENCODE_USE_FIXTURE=0`. [OpenCode provider configuration](https://opencode.ai/docs/providers/)

## Deploy and run the first tasks

Run from the repository root.

```sh
make example-setup EXAMPLE=opencode-on-agc
kubectl -n "$OPENCODE_NAMESPACE" get pods,pvc
make example-run EXAMPLE=opencode-on-agc
```

Open A at `http://127.0.0.1:19401/` and B at `http://127.0.0.1:19402/` in separate browser profiles. Choose **Use password** and use the matching private password file printed by the run command. Add `/workspace/repo` as a project. Start a new session in each workspace.

| Workspace | Prompt | Expected in the UI and on disk |
| --- | --- | --- |
| A | `OPENCODE_AGC_A_FIRST Fix addition and run the test.` | `OPENCODE_AGC_A_FIRST_42` |
| B | `OPENCODE_AGC_B_FIRST Fix addition and run the test.` | `OPENCODE_AGC_B_FIRST_42` |

```sh
make -C examples/opencode-on-agc verify
```

## Continue after a cross-node handoff

Keep A's session URL and wait for its task to finish. Choose another healthy Cube node in the same availability zone.

```sh
cd examples/opencode-on-agc
python3 handoff.py "$OPENCODE_NAMESPACE" a '<target-node>' \
  --endpoint http://127.0.0.1:19401 \
  --password ".state/$OPENCODE_NAMESPACE/a.password"
```

While A is stopped, send `OPENCODE_AGC_B_DURING Run the test again.` from B's original session. When A is ready, reopen its original session and send `OPENCODE_AGC_A_RESUME Run the test again and append the result.` Confirm that A's `demo-result.txt` contains both markers and Git still shows the uncommitted changes.

Use an in-cluster client against `opencode-entry:8082` to verify entry replica failover. A local `kubectl port-forward` binds to a specific Pod. Restart the forward if that Pod is replaced.

## Native Cube pause and cross-node restore

On a cluster serving `PodSnapshot` and `PodRestore`, choose a separate test namespace and set `OPENCODE_MODE=checkpoint`. Run the same setup and run commands. The standalone Cube keeps session data in its private filesystem and the repository on AWV. In the private Web UI, add `/workspace/repo` and send `OPENCODE_AGC_PAUSE_FIRST Fix addition and run the test.` Wait for `OPENCODE_AGC_PAUSE_FIRST_42` and verify that the session is idle.

```sh
cd examples/opencode-on-agc
python3 checkpoint.py "$OPENCODE_NAMESPACE" opencode-pause pause-workspace \
  opencode-vm-pause opencode-resumed
```

The command waits for snapshot publication and AWV handoff, then restores the Cube with `DifferentNode`. Restart the forward and send `OPENCODE_AGC_PAUSE_RESUME Run the test again and append the result.` in the same session. Check the process start identity, PVC/PV identity, and file checksums. Use test credentials and private snapshot storage.

## Troubleshooting and cleanup

- For image pull timeouts, check registry reachability and the pull Secret. Use a regional mirror where needed.
- For Pending PVCs, inspect claim and Pod events. Check the CBS zone and AWV provisioner before making a fresh test claim.
- If planned handoff stops during storage release, inspect the source CSI logs and CBS VolumeAttachment before proceeding.
- Stop port forwarding. Save any needed files and PV identifiers in the dedicated test namespace. If you tested snapshots, delete the test PodRestore and PodSnapshot before deleting the namespace. Wait for all Pods to disappear before deleting the namespace. Check the PV reclaim policies and remove the local password files and any private test images you created.
