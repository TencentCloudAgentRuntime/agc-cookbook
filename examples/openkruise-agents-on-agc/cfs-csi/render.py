import base64
import gzip
import hashlib
import json
import os
from pathlib import Path

NS = os.environ["NAMESPACE"]
nodes = [os.environ["CFS_NODE"], os.environ["CFS_TARGET_NODE"]]
assert nodes[0] != nodes[1]
image = os.environ["PYIMAGE"]
driver = os.environ.get(
    "CFS_IMAGE",
    "ccr.ccs.tencentyun.com/tkeimages/csi-tencentcloud-cfs@sha256:cb674fe9799e19e54e05ca242931114be481b39ae763834a27ea89b03c2806b3",
)
out = Path(".build")


def dump(file, obj):
    (out / file).write_text(json.dumps(obj, indent=2) + "\n")


def obj(kind, name, **kw):
    return dict(
        apiVersion="v1", kind=kind, metadata={"name": name, "namespace": NS}, **kw
    )


raw = (out / "sandbox-runtime-storage").read_bytes()
sha = hashlib.sha256(raw).hexdigest()
parts = gzip.compress(raw, compresslevel=6, mtime=0)
sources = []
for n, i in enumerate(range(0, len(parts), 675000)):
    name = f"oka-cfs-{sha[:10]}-{n:02}"
    piece = base64.b64encode(parts[i : i + 675000]).decode()
    dump(
        f"part-{n:02}.json",
        obj("ConfigMap", name, immutable=True, binaryData={f"part{n:02}": piece}),
    )
    sources.append({"configMap": {"name": name}})
dump("parts.json", sources)
cfg = json.loads(Path("cfs-csi.template.json").read_text())
loader, plugin = cfg["csiSidecar"]
loader["image"] = image
loader["command"][-1] = sha
plugin["image"] = driver
cfg["volume"][2]["projected"]["sources"] = sources
dump("cfs-csi.json", cfg)
rt = json.loads((out / "runtime.json").read_text())
assert rt["mainContainer"]["lifecycle"]["postStart"]["exec"]["command"] == [
    "bash",
    "/mnt/envd/envd-run.sh",
]
rt["mainContainer"]["lifecycle"]["postStart"]["exec"]["command"] = [
    "bash",
    "-ec",
    "sed s@/proc/1/fd/1@/tmp/cfs-envd.log@g /mnt/envd/envd-run.sh >/tmp/cfs-envd-run.sh; bash /tmp/cfs-envd-run.sh",
]
dump("patch.json", {"data": {"csi": json.dumps(cfg), "agent-runtime": json.dumps(rt)}})
labels = {"app.kubernetes.io/name": "cfs-pool"}
r = {"cpu": "1", "memory": "1Gi"}
spec = {
    "runtimeClassName": "cube",
    "shareProcessNamespace": True,
    "automountServiceAccountToken": False,
    "nodeSelector": {
        "agc.cloud.tencent.com/cube-ready": "true",
        "kubernetes.io/arch": "amd64",
    },
    "terminationGracePeriodSeconds": 30,
    "containers": [
        {
            "name": "sandbox",
            "image": image,
            "command": ["tail", "-f", "/proc/self/stat"],
            "securityContext": {
                "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["SYS_ADMIN", "SYS_PTRACE", "NET_RAW"]},
            },
            "readinessProbe": {"tcpSocket": {"port": 49983}, "periodSeconds": 2},
            "resources": {"requests": r, "limits": r},
        }
    ],
}
spec["affinity"] = {
    "nodeAffinity": {
        "requiredDuringSchedulingIgnoredDuringExecution": {
            "nodeSelectorTerms": [
                {
                    "matchExpressions": [
                        {
                            "key": "kubernetes.io/hostname",
                            "operator": "In",
                            "values": nodes,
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
        "labelSelector": {"matchLabels": labels},
    }
]
spec["affinity"]["podAntiAffinity"] = {
    "requiredDuringSchedulingIgnoredDuringExecution": [
        {
            "labelSelector": {"matchLabels": labels},
            "topologyKey": "kubernetes.io/hostname",
        }
    ]
}
pool = obj(
    "SandboxSet",
    "cfs-pool",
    spec={
        "replicas": 2,
        "runtimes": [{"name": "agent-runtime"}, {"name": "csi"}],
        "template": {"metadata": {"labels": labels}, "spec": spec},
    },
)
pool["apiVersion"] = "agents.kruise.io/v1alpha1"
dump("pool.json", pool)
