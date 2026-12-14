import ipaddress
import json
import os
from pathlib import Path

NS = os.environ["NAMESPACE"]
server = str(ipaddress.IPv4Address(os.environ["CFS_SERVER"]))
drv = "com.tencent.cloud.csi.cfs"
out = Path(".build")


def dump(file, obj):
    (out / file).write_text(json.dumps(obj, indent=2) + "\n")


def obj(kind, name, **kw):
    return dict(
        apiVersion="v1", kind=kind, metadata={"name": name, "namespace": NS}, **kw
    )


pv = obj(
    "PersistentVolume",
    "pv-cfs-workspace",
    spec={
        "storageClassName": "",
        "capacity": {"storage": "10Gi"},
        "accessModes": ["ReadWriteMany"],
        "persistentVolumeReclaimPolicy": "Retain",
        "claimRef": {"namespace": NS, "name": "cfs-shared"},
        "csi": {
            "driver": drv,
            "volumeHandle": NS + "-cfs-dynamic",
            "volumeAttributes": {"host": server, "path": "/", "vers": "4"},
        },
    },
)
del pv["metadata"]["namespace"]
pvc = obj(
    "PersistentVolumeClaim",
    "cfs-shared",
    spec={
        "storageClassName": "",
        "volumeName": "pv-cfs-workspace",
        "accessModes": ["ReadWriteMany"],
        "resources": {"requests": {"storage": "10Gi"}},
    },
)
dump("storage.json", {"apiVersion": "v1", "kind": "List", "items": [pv, pvc]})
