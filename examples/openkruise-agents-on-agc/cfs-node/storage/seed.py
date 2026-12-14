import ipaddress
import json
import os

ns = os.environ["NAMESPACE"]
node = os.environ["CFS_NODE"]
host = str(ipaddress.IPv4Address(os.environ["CFS_SERVER"]))
script = """set -eu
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
print(
    json.dumps(
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "cfs-lab-seed", "namespace": ns},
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
                            "readOnly": False,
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
                                "readOnly": False,
                            }
                        ],
                    }
                ],
            },
        }
    )
)
