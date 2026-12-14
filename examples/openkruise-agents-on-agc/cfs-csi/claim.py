"""Use only on a trusted backend after checking the user's Agent access."""

import json
import os
import sys

from e2b import Sandbox

# Example per-principal allowlist. Replace with the authenticated tenant's
# server-side Agent -> workspace lookup. Never accept a raw path or PV.
ALLOWED = {"a": "agent-a", "b": "agent-b"}


def metadata(agent):
    path = ALLOWED[agent]
    return {
        "e2b.agents.kruise.io/csi-volume-config": json.dumps(
            [
                {
                    "pvName": "pv-cfs-workspace",
                    "mountPath": "/workspace",
                    "subPath": path,
                    "readOnly": False,
                }
            ]
        ),
        "e2b.agents.kruise.io/create-on-no-stock": "false",
    }


if __name__ == "__main__":
    agent = sys.argv[1]
    sandbox = Sandbox.create(
        template="cfs-pool",
        metadata=metadata(agent),
        api_url=os.environ["E2B_API_URL"],
        sandbox_url=os.environ["E2B_SANDBOX_URL"],
        api_key=os.environ["E2B_API_KEY"],
        timeout=600,
        request_timeout=120,
    )
    try:
        # Provision this marker from the storage administration side first.
        expected = ALLOWED[agent]
        actual = sandbox.files.read("/workspace/.workspace-id").strip()
        if actual != expected:
            raise RuntimeError("Unexpected workspace marker")
        print(sandbox.sandbox_id, actual)
    finally:
        # Only run this example from an authorized administration host.
        from verify import release

        release(sandbox)
