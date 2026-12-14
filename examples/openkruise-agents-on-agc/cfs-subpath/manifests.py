"""Generate resources for a fresh, dedicated CFS NFS export. No CFS API access."""

import ipaddress
import json
import os
import sys
from resources import NODE, NS, base, container, obj, pool
from settings import target_node

hosts = (NODE, target_node())
pvc = "cfs-shared"
data = {"name": "data", "persistentVolumeClaim": {"claimName": pvc}}
slots = {
    "name": "slots",
    "hostPath": {"path": "/var/lib/" + NS + "-cfs", "type": "DirectoryOrCreate"},
}


def consumer(name, command):
    c = container(
        "work",
        volumeMounts=[{"name": "data", "mountPath": "/workspace"}],
        command=["sh", "-ec", "cd /workspace; " + command + "; exec tail -f /dev/null"],
    )
    spec = base(c, cube=True, volumes=[data])
    if name == "readback":
        spec["nodeSelector"]["kubernetes.io/hostname"] = hosts[1]
    return obj("Pod", "cfs-" + name, spec=spec)


def seed():
    ip = str(ipaddress.IPv4Address(os.environ["CFS_SERVER"]))
    pv = obj(
        "PersistentVolume",
        NS + "-cfs",
        spec={
            "storageClassName": "",
            "accessModes": ["ReadWriteMany"],
            "capacity": {"storage": "1Gi"},
            "persistentVolumeReclaimPolicy": "Retain",
            "claimRef": {"name": pvc, "namespace": NS},
            "mountOptions": [
                "vers=4.0",
                "hard",
                "timeo=600",
                "retrans=2",
                "noresvport",
            ],
            "nfs": {"server": ip, "path": "/"},
        },
    )
    del pv["metadata"]["namespace"]
    claim = obj(
        "PersistentVolumeClaim",
        pvc,
        spec={
            "storageClassName": "",
            "volumeName": NS + "-cfs",
            "accessModes": ["ReadWriteMany"],
            "resources": {"requests": {"storage": "1Gi"}},
        },
    )
    init = consumer(
        "seed",
        """mkdir agent-a agent-b
for x in a b; do
    echo seed-$x >agent-$x/$x-only
    chown 1000:1000 agent-$x
    chmod 770 agent-$x
done
sync; echo seeded""",
    )
    init["spec"]["restartPolicy"] = "Never"
    return [pv, claim, init]


def broker(index):
    c = container(
        "operator",
        securityContext={"privileged": True},
        volumeMounts=[
            {"name": "data", "mountPath": "/rootvol"},
            {
                "name": "slots",
                "mountPath": "/slots",
                "mountPropagation": "Bidirectional",
            },
        ],
    )
    spec = base(c, volumes=[data, slots])
    spec["nodeSelector"]["kubernetes.io/hostname"] = hosts[index]
    return obj("Pod", f"cfs-broker-{index}", spec=spec)


def warm():
    template = pool()
    template["metadata"]["name"] = "workspace-pool"
    pod = template["spec"]["template"]
    pod["metadata"]["labels"] = {
        **pod["metadata"]["labels"],
        "placement": "cfs-workload",
    }
    spec = pod["spec"]
    spec["volumes"] = [slots]
    work = spec["containers"][0]
    work["volumeMounts"][0].update(name="slots", subPathExpr="$(POD_UID)")
    work["env"] = [
        {"name": "POD_UID", "valueFrom": {"fieldRef": {"fieldPath": "metadata.uid"}}}
    ]
    work["securityContext"] = {
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["SYS_ADMIN", "SYS_PTRACE", "NET_RAW"]},
    }
    spec.pop("nodeSelector")
    spec["affinity"] = {
        "nodeAffinity": {
            "requiredDuringSchedulingIgnoredDuringExecution": {
                "nodeSelectorTerms": [
                    {
                        "matchExpressions": [
                            {
                                "key": "kubernetes.io/hostname",
                                "operator": "In",
                                "values": hosts,
                            }
                        ]
                    }
                ]
            }
        }
    }
    spec["topologySpreadConstraints"] = [
        {
            "maxSkew": 1,
            "topologyKey": "kubernetes.io/hostname",
            "whenUnsatisfiable": "DoNotSchedule",
            "labelSelector": {"matchLabels": {"placement": "cfs-workload"}},
        }
    ]
    return [broker(0), broker(1), template]


items = {
    "seed": seed,
    "pool": warm,
    "readback": lambda: [consumer("readback", "ls -la")],
}[sys.argv[1]]()
print(json.dumps({"apiVersion": "v1", "kind": "List", "items": items}))
