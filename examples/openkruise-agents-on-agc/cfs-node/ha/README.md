# Dual-Manager direct access lab

[简体中文](README_zh.md) · [Base guide](../README.md) · [Evidence](evidence.json)

Two Manager replicas share one Service. The unmodified E2B Python SDK 2.50.0 can reconnect to a running sandbox through the surviving replica and release it. **Cross-node VM resume with a dynamically reattached CFS directory did not pass.**

## How it works

1. Manager validates the existing E2B key and a separate workspace capability, then checks `subPath`. A and B share a template and PV. Each has its own capability.
2. Each directory has one Kubernetes Lease. Competing updates use `resourceVersion`. Only the winner can claim a warm Cube. After node publication and guest marker verification, Manager records the sandbox, Pod UID, node, volume handle and deadline.
3. Both explicit deletion and expiry check the binding, unmount in the guest, call node `NodeUnpublishVolume`, then remove the Sandbox and free the Lease. Uncertain outcomes retain ownership.

## Operator steps

Use a dedicated lab. Complete steps 1–3 of the [base guide](../README.md) and skip the single-replica deployment. Both nodes must be able to run Manager and pull its image. Keep the same Bash shell, an existing `E2B_API_KEY` and clean `.lab`. Give the Manager service account read and update access to namespaced Leases. The operator needs to create and delete the lab Leases.

```bash
export CFS_HA=yes CONFIRM_DEDICATED_MANAGER=yes
export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime
test -n "${E2B_API_KEY:?}"
bash deploy.sh
k get deploy/cfs-direct-manager ds/cfs-direct-node
k get lease -l app=cfs-direct-manager
```

[Build](../build.sh) applies the [direct patch](../manager/manager.patch) followed by the [dual-replica patch](leases.patch). [Configuration](ha_config.py) creates `.lab/proof-a` and `.lab/proof-b`. Manager receives their SHA-256 digests. Give each backend only its own proof. Keep proofs out of metadata, repositories, logs and browser code.

## Application call

Use the in-cluster URLs from [step 5](../README.md). Supply the corresponding proof to the trusted backend as `WORKSPACE_PROOF` through a secure channel. For B change both the proof and `agent-a` to the corresponding values.

```python
import json, os
from e2b import Sandbox

opts = dict(
    api_url=os.environ["E2B_API_URL"],
    sandbox_url=os.environ["E2B_SANDBOX_URL"],
    api_key=os.environ["E2B_API_KEY"],
    api_headers={"X-Workspace-Proof": os.environ["WORKSPACE_PROOF"]},
    request_timeout=120,
)
s = Sandbox.create(
    "workspace-pool", timeout=600, **opts,
    metadata={
        "e2b.agents.kruise.io/create-on-no-stock": "false",
        "e2b.agents.kruise.io/csi-volume-config": json.dumps([{
            "pvName": "pv-cfs-workspace", "mountPath": "/workspace",
            "subPath": "agent-a", "readOnly": False,
        }]),
    },
)
try:
    peer = Sandbox.connect(s.sandbox_id, timeout=600, **opts)
    print(peer.files.read("/workspace/.workspace-id"))
finally:
    s.kill()
```

## Verification and cleanup

Choose one command. The default checks access, races, operations across replicas and 30-second expiry. The second also deletes the lab Manager Pod that served the claim to force peer takeover. Loopback forwarding to ports `42980`, `42981` and Gateway `42988` selects the individual replicas for testing.

```bash
bash run.sh
# OR
CONFIRM_MANAGER_FAILOVER=yes bash run.sh
```

Expect one successful claim and one 409 for a race. Cross-folder claims, connect and kill with the other proof must return 403. Takeover preserves Pod UID, container ID and file contents. For abandoned claims, check Manager logs for `reaping`. Both Leases must return to `free`. Confirm that mounts are released before cleanup.

```bash
k get lease -l app=cfs-direct-manager -o json | jq '.items[] | [.metadata.name,.metadata.annotations.phase]'
k logs -l app=cfs-direct-manager -c controller --tail=-1 | grep 'CFS lease'
CONFIRM_ALL_RELEASED=yes bash cleanup.sh
```

## Limits

- Trusted internal lab. The upstream key is shared. Tests cover access control on specific patched Manager endpoints. Restrict the stock Manager, Gateway and Kubernetes API separately. Hostile tenant isolation, rotation and public access were not tested.
- Manager scans active leases every three seconds. Creation accepts 30–900 seconds with a 3600-second upstream backstop. These are experimental deadlines. If `locked`, `reaping` or `quarantine` persists, retain clients and storage, verify the original Sandbox, Pod UID and both mounts. Do not clear the Lease by hand.
- The experiment stopped one Manager Pod after delivery. Crashes during claim or detach, node loss and loss of both replicas were not tested. The lab script reloads the binary into an ephemeral volume on replacement. Build a pinned image for persistent operation.
- In a separate VM experiment, the original process, memory nonce and temporary file survived cross-node restoration. CSI publication succeeded on the target, but the guest still lacked the submount after a delayed retry. The SDK received 503. This deployment disables pause and omits the experimental Controller.

### Diagnosing an empty directory after VM restore

The [node client](../probe/main.go) mounts the CFS directory under the new Pod UID’s `emptyDir`. The guest reads it through `/mnt/awv/workspace`. The node reported success but the original process saw only the parent mount. A delayed retry did not restore the marker. Check whether the restored VM and the target kubelet use the same `emptyDir` backing directory. If the VM uses the saved directory, publishing to a separate directory under the new Pod UID will not change its view. This explanation fits the observations but still needs a mount-source comparison on the same runtime version.
