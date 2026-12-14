# Mount an existing AWV when claiming a prewarmed Cube

[简体中文](README_zh.md) · [Operator runbook](runbook.md) · [Validation record](validation.md)

**Use one AWV per Agent, mounted at `/workspace`.** Provision a separate PVC per Agent. The trusted backend looks up the authorized PVC and claims a Cube using the shared template, without any `subPath` logic. The in-cluster adapter checks ownership, reserves a single writer and verifies the mount before delivery.

**Keep the original PVC and its bound PV when releasing a sandbox.** The next Cube can mount the same volume and continue working. With the COS backend, AWV automatically persists changes to Tencent Cloud Object Storage. Wait for the remote commit before handing the volume to another node.

After stopping writers and unmounting, wait for `RemoteReady` and a cleared placement owner before handing off. A successful application write alone does not confirm a COS commit.

```mermaid
flowchart LR
    SDK["E2B SDK"] -->|"Create or kill"| Adapter["AWV lifecycle adapter"]
    Adapter -->|"Authorize and reserve the workspace"| PVC["Existing PVC / PV"]
    Adapter -->|"Claim a ready Cube"| Manager["OpenKruise Manager"]
    Adapter -->|"Publish or unpublish"| CSI["AWV node CSI"]
    CSI -->|"Pod UID separates mount directories"| Cube["Warm Cube"]
    Adapter -->|"Verify the Guest mount"| Cube
    SDK -->|"Commands and files"| Gateway["OpenKruise Gateway"]
    Gateway --> Cube
```

## Application developers

Ask the operator for the E2B lifecycle URL, Gateway URL, API key, template name, and assigned PVC name. Two Agents can share the template and the `/workspace` path. Each supplies its own PVC name.

```python
import os
from e2b import Sandbox

sandbox = Sandbox.create(
    template=os.environ["E2B_TEMPLATE"],
    volume_mounts={"/workspace": os.environ["E2B_WORKSPACE_PVC"]},
    api_url=os.environ["E2B_API_URL"],
    sandbox_url=os.environ["E2B_SANDBOX_URL"],
    api_key=os.environ["E2B_API_KEY"],
    timeout=600,
    request_timeout=105,
)
try:
    print(sandbox.commands.run("ls -la /workspace").stdout)
finally:
    sandbox.kill()
```

The application supplies the PVC name. The adapter passes the bound PV's actual `volumeHandle` to AWV CSI. A request for another Agent's PVC is rejected. A request for a volume that is in use or being released returns a conflict. A mount failure returns an error and blocks delivery.

## Cluster operators

1. Install the upstream OpenKruise Agents components in an isolated test namespace and warm two Cubes. Provision two test AWVs and seed them with different files.
2. Deploy the adapter and an AWV management Pod on each of the two nodes. Each warm Pod has a separate mount directory keyed by Pod UID. Register the corresponding PVC for each of the two application keys.
3. Give application developers the adapter URL as E2B `api_url` and the upstream Gateway URL as `sandbox_url`. The lab uses ClusterIP Services and port forwarding. The Manager lifecycle port is restricted to trusted components.
4. Once application writers have exited, `kill()` releases the Guest mount, invokes node CSI unpublish, and waits for the PV to reach `RemoteReady`. The adapter then deletes the sandbox and clears the writer reservation.

The verifier moves only the unclaimed stock of the same SandboxSet to the target node. A releases its sandbox, claims again with the same template and PVC, reads 41 and writes 42. B retains its original Pod and container. This tests file continuity. Process restoration, expiry, node failure and adapter HA remain untested. [Operator steps](runbook.md) · [Main guide](../README.md)
