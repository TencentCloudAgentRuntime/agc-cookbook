# Mount an existing AWV when claiming a prewarmed Cube

[简体中文](README_zh.md) · [Operator runbook](runbook.md) · [Validation record](validation.md) · [Demo video (from 1:57)](../README.md#demo-video)

Use this lab when each Agent already has its own AWV and several Agents share a prewarmed pool. Each warm Cube starts with a separate empty mount directory. On claim, an in-cluster E2B adapter reserves the requested workspace for one writer, claims a ready Cube, and returns the sandbox after confirming that the Guest can see the AWV mount.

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
)
try:
    print(sandbox.commands.run("ls -la /workspace").stdout)
finally:
    # Wait for this sandbox's write tasks to finish before releasing it.
    sandbox.kill()
```

The application supplies the PVC name. The adapter passes the bound PV's actual `volumeHandle` to AWV CSI. A request for another Agent's PVC is rejected. A request for a volume that is in use or being released returns a conflict. A mount failure returns an error and blocks delivery.

## Cluster operators

1. Install the upstream OpenKruise Agents components in an isolated test namespace and warm two Cubes. Provision two test AWVs and seed them with different files.
2. Deploy the adapter and the AWV node management Pod. Each warm Pod has a separate mount directory keyed by Pod UID. Register the corresponding PVC for each of the two application keys.
3. Give application developers the adapter URL as E2B `api_url` and the upstream Gateway URL as `sandbox_url`. The lab uses ClusterIP Services and port forwarding. The Manager lifecycle port is restricted to trusted components.
4. Once application writers have exited, `kill()` releases the Guest mount, invokes node CSI unpublish, and waits for the PV to reach `RemoteReady`. The adapter then deletes the sandbox and clears the writer reservation.

This lab covers two Agents, two independent AWVs, and explicit SDK release on one AMD64 Cube node. Timeout cleanup, node failure recovery, and adapter high availability still require validation. Cluster operators own access to the node CSI socket and Guest mount administration. [Commands and cleanup order](runbook.md)
