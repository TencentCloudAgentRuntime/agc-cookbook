# Dynamic AWV validation record

For the 2026-12-14 two-node handoff, see the [recorded timeline](../validation.md) and [sanitized samples](../evidence.json). The video uses the cross-node run. The earlier fault injection below used a separate, single-node run.

## Historical single-node experiment

Observed on 2026-12-11 in an isolated AGC test namespace. The run used OpenKruise Agents v0.6.0, agent-runtime v0.3.0, E2B Python SDK 2.50.0, AWV CSI 0.0.16, and two existing 1 GiB RWO AWVs. Both Cubes ran on one AMD64 node.

| Check | Observed result |
| --- | --- |
| Warm claim and delivery | Both SDK calls reused prewarmed Pods. Pod UIDs and container IDs matched the pre-claim snapshot. AWV publish and the Guest mount check finished before the SDK received either sandbox. |
| Two volumes and independent writers | A and B read their own seeded files and wrote separate result files. Each checked that the other Agent's files were absent. A cross-owner claim returned HTTP 403. A second claim for an active PVC returned HTTP 409. |
| Mount failure and rollback | A controlled fault withheld the success acknowledgement after a node publish had completed. The SDK received `SandboxException`. The adapter released the real CSI mount, waited for `RemoteReady`, and cleared the writer reservation. |
| Concurrent write during safe release | A's SDK `kill()` lasted about 4.62 seconds. B completed 11 append-and-`fsync` iterations during the call, including 6 in the 2.32-second interval from A's Guest unmount completion to PV `RemoteReady`. B's Pod and container stayed the same with zero restarts. |
| Persistence | A and B's original PVCs were mounted again using standard Kubernetes PVC mounts. Both result SHA-256 values matched, neither volume had the other Agent's output, and B's progress file had all 76 lines. |
| Lifecycle API reachability | With the lab NetworkPolicy applied, a direct Manager connection from a prewarmed Cube failed. The adapter reached the Manager and observed its unauthenticated HTTP 401 response. |

The dynamic path uses a scoped adapter around the upstream E2B Manager. Application code uses the unmodified SDK. The recorded run covers explicit SDK release. Timeout cleanup, adapter restart recovery, and node failures require separate validation.
