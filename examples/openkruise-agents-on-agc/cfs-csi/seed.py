import ipaddress
import json
import os
import sys

ns = os.environ["NAMESPACE"]
node = os.environ["CFS_NODE"]
host = str(ipaddress.IPv4Address(os.environ["CFS_SERVER"]))
mode = sys.argv[1]
assert mode in ["seed", "readback"]
script = (
    """set -eu
for a in agent-a agent-b; do
  test ! -e /cfs/$a && test ! -L /cfs/$a || exit 1
done
for a in agent-a agent-b; do
  mkdir /cfs/$a
  echo "$a" > /cfs/$a/.workspace-id
  chown 1000:1000 /cfs/$a
  chmod 750 /cfs/$a
done
sync
echo seeded
"""
    if mode == "seed"
    else """set -eu
for a in agent-a agent-b; do
 test "$(cat /cfs/$a/.workspace-id)" = "$a"
 sha256sum /cfs/$a/sdk-concurrent
done
test "$(cat /cfs/agent-b/sdk-continued)" = continued
echo continued-ok
ls -ln /cfs/agent-b/"""
)
print(
    json.dumps(
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "cfs-lab-" + mode, "namespace": ns},
            "spec": {
                "restartPolicy": "Never",
                "automountServiceAccountToken": False,
                "nodeSelector": {"kubernetes.io/hostname": node},
                "volumes": [
                    {
                        "name": "data",
                        "nfs": {
                            "server": host,
                            "path": "/",
                            "readOnly": mode == "readback",
                        },
                    }
                ],
                "containers": [
                    {
                        "name": "check",
                        "image": os.environ["PYIMAGE"],
                        "command": ["sh", "-ec", script],
                        "volumeMounts": [
                            {
                                "name": "data",
                                "mountPath": "/cfs",
                                "readOnly": mode == "readback",
                            }
                        ],
                    }
                ],
            },
        }
    )
)
