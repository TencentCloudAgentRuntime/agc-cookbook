# OpenClaw on AGC validation

[English guide](README.md) · [中文指南](README_zh.md)

The first tests ran on December 4, 2026 (UTC+8), followed by a [native AWV test on December 7](#december-7-native-cross-node-restore-with-awv). The first deployment and storage checks used an AMD64 AGC cluster in Singapore AZ 4 with Kubernetes `v1.34.1-tke.9`, RuntimeClass `cube`, a zonal CBS `ReadWriteOnce` claim, and an AWV `ReadWriteOncePod` claim. The web entry used private Kubernetes port-forwarding.

The OpenClaw release was `2026.12.2`. The official image digest was `sha256:637028e73da513f64b779efe8c40911f9e050e14ba28c88601d6f34dce20c15b`. The cluster pulled the Docker Hub image after pulls of the matching GHCR digest timed out. [OpenClaw release](https://github.com/openclaw/openclaw/releases/tag/v2026.12.2)

## Fixed model responses with real Cube tool execution

| Check | Observed result |
| --- | --- |
| Sign in and submit a repair from Control UI | Passed. Anonymous access requested authentication. After pairing, A received `OPENCLAW_AGC_FIRST_42`. The `exec` tool wrote the actual patch and file on AWV. `node --test` reported one pass and zero failures. |
| Independent workspaces and credentials | Passed. B verified it started without `result.txt`, then wrote and returned `OPENCLAW_AGC_SECOND_42`. The files from A and B had distinct markers. A's token was rejected by B and B's token was rejected by A with `AUTH_TOKEN_MISMATCH`. |
| Cross-node rebuild | Passed. A moved between two Cube nodes in the same availability zone. The original Pod disappeared and the new Pod had a different UID and guest boot ID. Both PVC UIDs and bound PVs stayed the same. The result file SHA-256 matched before and after. |
| Volume handoff | Passed. The source CBS VolumeAttachment was gone, the AWV node log matched `node_unpublish_done` to the old Pod UID and volume handle, and the same volume reported `runtime_close_remote_ready`. |
| Original session and follow-up task | Passed. After the rebuild, the browser showed the original reply without re-pairing. A new message reran the test and appended `OPENCLAW_AGC_RESUME_42` in that session. |
| Cookbook replay | Passed from a clean namespace using repository-root `make example-setup`, `make example-run`, the documented Control UI prompt, and `make verify` in the example directory. |

In the deployment rehearsal, the Dashboard CLI timed out while the Gateway was starting. The example waits for readiness and retries that CLI command before printing the pairing link. OpenClaw's `exec` requires `timeoutSeconds`. The initial fixture call with `timeout` was rejected, and the documented replay used the accepted parameter.

A's AWV file after the cross-node rebuild and follow-up task:

```text
OPENCLAW_AGC_FIRST_42
OPENCLAW_AGC_RESUME_42
```

The independent replay returned:

```text
✔ adds numbers
ℹ tests 1
ℹ pass 1
ℹ fail 0
OPENCLAW_AGC_FIRST_42
```

## Native Cube pause and restore

The Singapore cluster did not serve the `PodSnapshot` and `PodRestore` APIs. The native test moved to an AMD64 Guangzhou AGC test cluster with both APIs and an active snapshot controller. The initial `awv-btrfs` claim remained Pending with repeated `CreateVolume` deadline errors. The native checks used a standalone Cube Pod and its writable filesystem. The Gateway pulled a private Guangzhou TCR mirror of the same official image digest after the direct Docker Hub pull timed out during extraction.

| Check | Observed result |
| --- | --- |
| Start from the Control UI | Passed. OpenClaw wrote and reported `OPENCLAW_AGC_FIRST_42`. The Gateway process start time, guest boot ID, file hash, and a probe's open file descriptor were recorded before pause. |
| Pause the VM | Passed. `PodSnapshot` in `VM` / `Pause` mode reached `LocalReady` with `restorable=true`. The source Pod was removed, its Service had no ready endpoints, and the private web connection closed. |
| Restore on the same node | Passed. `PodRestore` reached `Ready` with a new Pod UID. The guest boot ID, Gateway PID and start time, and original result file hash matched. The original probe process wrote its next counter through the file descriptor opened before pause. |
| Continue in the original session | Passed. The browser still showed `OPENCLAW_AGC_FIRST_42`. A new Control UI task reran the test, included the existing result, and wrote `OPENCLAW_AGC_RESUME_42`. |
| Checkpoint Cookbook replay | Passed in a fresh namespace on the second Guangzhou node. The final setup and access commands, first Control UI task, VM pause, same-node restore, process and file checks, and follow-up Control UI task all passed. |
| Native cross-node restore | Passed. A fresh VM pause snapshot from the recovered Gateway reached published `Ready`. `DifferentNode` restored the Gateway on the second node, with a new Pod UID and the same guest boot ID, process start time, and workspace checksum. The original probe wrote counter `3` through its original file descriptor, and the browser completed another task in the original conversation. |
| December 4 native attempt with AWV mounted | Blocked at PVC provisioning in Guangzhou. A later run completed the combined test. |

## December 7 native cross-node restore with AWV

Passed on two AMD64 Cube nodes in the Guangzhou test cluster, using OpenClaw `2026.12.2`, the same official image digest, and a 10 GiB `awv-btrfs` `ReadWriteOncePod` PVC. The standalone Gateway kept its session state in the Cube's private writable directory and mounted the AWV workspace at `/workspace`. Fixed model responses drove real tool calls through the Control UI.

The first claim again timed out. Two AWV disk-server shards had pods that could not schedule because of their backing PVs' node affinity. The test used a fresh claim that the normal provisioning path assigned to the available shard. OpenClaw initially rejected the group-writable AWV mount as a parent for its private state directory. Moving the state directory to the Cube's writable filesystem allowed the browser to pair while keeping the task files on AWV.

| Check | Observed result |
| --- | --- |
| First task on AWV | The Control UI returned `OPENCLAW_AGC_FIRST_42`. The code and result file were visible under the guest's AWV mount. |
| Pause and handoff | The VM pause snapshot reached `LocalReady`, then published to `Ready` with `restorable=true`. The source Pod disappeared and the private Web endpoint stopped responding. The source CSI log matched `node_unpublish_done` to the old Pod UID and volume handle. The same handle reported `runtime_close_remote_ready`. |
| Restore the original Cube and workspace | `PodRestore` with `DifferentNode` reached `Ready` on another node with a new Pod UID. The PVC UID, PV UID, CSI volume handle, VM boot ID, and Gateway process identity stayed the same. The original code and result file hashes matched before the follow-up task. |
| Reuse an open AWV file descriptor | The original probe process preserved its in-memory token and counter. It appended counter `2` and synced it through the descriptor opened before pause. |
| Resume in the original session | The browser showed the first reply in the original conversation. A follow-up task returned `OPENCLAW_AGC_RESUME_42`, leaving both markers in the original `result.txt`. Node reported one test passed and zero failed. |
| AWV Cookbook replay | The repository's setup and access commands ran in a second fresh namespace with the available shard. The first Control UI task wrote `OPENCLAW_AGC_FIRST_42` to the new AWV, and the test passed. |

## Real model checks

A Qwen3.5-0.8B Q4 model ran on CPU behind `llama.cpp`. The Cube reached its OpenAI-compatible endpoint and a direct completion returned HTTP 200 with `Hello!`. The OpenClaw Control UI single-turn check requested `READY` and returned `NoReply`. For the full repair task, the model invoked `exec` and read the existing marker. The run ended after that read and failed the repair and new-file checks. [Qwen3.5-0.8B model card](https://huggingface.co/Qwen/Qwen3.5-0.8B)

The workspace and credential tests cover the two configured instances and their Gateway access. Production multi-tenancy and model quality were outside the test scope.

## Cleanup

The four Singapore test namespaces and both Guangzhou test namespaces were removed. The four Singapore CBS volumes were initially retained by their storage policy. Their PVs and backing disks were subsequently removed and verified absent. The Guangzhou snapshot and restore records were deleted through the snapshot controller. The temporary image repository namespaces and pull accounts in both regions were removed.

For the December 7 follow-up, both test namespaces, both AWV PVs, the snapshot and restore records, and the failed claim's provisioning record were removed. The temporary pairing and cluster credentials were removed from the test workspace.
