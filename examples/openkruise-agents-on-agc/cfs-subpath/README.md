# Assign a CFS subdirectory at warm claim time

[简体中文](README_zh.md) · [Main guide](../README.md) · [Validation](../validation.md) · [Recommended · node-level CFS CSI](../cfs-node/README.md)

> This is the static NFS PV and bind mount flow shown in the video. To reuse the managed AGC CFS plugin, start with the [node-level guide](../cfs-node/README.md).

To use one filesystem concurrently on two nodes, provision one dedicated CFS export and one RWX PVC. Both Agents use `workspace-pool` and write files with the same name under their respective `/workspace` directories. The backend owns the mapping from Agent to authorized directory.

```mermaid
flowchart LR
  Client["E2B SDK"] -->|"metadata.x-mounts"| Local["Local adapter"]
  Local --> Manager["Manager · workspace-pool"]
  Local -->|"One slot per Pod UID"| Broker["Privileged brokers on both nodes"]
  CFS["cfs-shared · NFS 4.0"] --> Broker
  Broker -->|"agent-a"| A["Node 1 · Cube A"]
  Broker -->|"agent-b"| B["Node 2 · Cube B"]
```

Use the CFS call in the [client example](../README.md). The lab adapter checks the directory in `metadata.x-mounts` against the business key and removes the metadata before asking the Manager for a sandbox. Both brokers see the entire export. The selected node binds only the assigned directory into the Pod’s slot. The adapter checks the Guest mount before delivery. Kubernetes `subPathExpr` selects the Pod UID. The adapter interprets the requested `subPath` without editing the running Pod spec.

## Reproduce

Follow the main guide’s prerequisites for a dedicated cluster with two different Cube nodes. The node variables retain their AWV names for reuse. This path needs no AWV. Prepare an **empty, disposable** CFS Standard NFS 4.0 export at `/`. Allow only these nodes, with read/write and root ownership changes. Require NFS support, bidirectional mount propagation and privileged Pods. The static NFS PV declares 1 GiB for binding. It imposes no directory quota. The scripts leave cloud filesystem creation and deletion to the operator.

```bash
export KUBE_CONTEXT="$(kubectl config current-context)"
export NAMESPACE=agc-openkruise-cfs
export AWV_NODE='<first-node>'
export AWV_TARGET_NODE='<second-node>'
export CFS_SERVER='<private-IPv4>'
make example-setup EXAMPLE=openkruise-agents-on-agc
make example-run EXAMPLE=openkruise-agents-on-agc MODE=cfs-subpath
```

If setup already finished on a fresh cluster, keep that namespace, set CFS_SERVER and run only the last line. The lab creates `agent-a` and `agent-b` with owner 1000:1000. The Manager forward uses port 39280, the API uses 39281 and the Gateway uses 39788. All three listen on loopback and exit with the script. Find private keys and logs under the example’s `.local/$NAMESPACE/cfs/` or `$DEMO_STATE/cfs/`.

Check `sdk.jsonl` for the warm identities, two nodes, rejected claims, directory contention and concurrent writes. The `CFS readback verified` message confirms a new Cube read both matching hashes, two sets of 24 rows and all 145 progress rows from CFS. The test requires both claims to match the original warm snapshot. Pool replenishment may affect selection. Do not repeat initialization on a used export.

## Clean up

On success the lab releases both sandboxes, checks for an empty lease map, deletes the pool, checks for remaining mounts, removes empty UID slots and deletes the brokers and readback Pod. An empty `/var/lib/<namespace>-cfs` parent may remain on each node. On failure stop writes and keep `leases.json` and the brokers. Inspect sandbox IDs, Pod UIDs, Guest mounts and node mounts. Follow [release](adapter.py) in order, unmounting the Guest and removing the bind before deleting the Manager sandbox and clearing the reservation. Recovery requires inspection. Never forcibly remove mounted paths.

Follow [control plane teardown](../deploy/README.md). Keep `cfs-shared`, `<namespace>-cfs` and CFS for reuse. Only for disposable data after unmount, reclaim the PVC, retained PV, dedicated CFS filesystem and temporary access group separately.

> The lab uses privileged brokers, hostPath and mount propagation. A single process owns the locks and reservations for two pre-authorized directories. File visibility tests do not establish hostile tenant isolation, restart recovery, expiry handling or HA.
