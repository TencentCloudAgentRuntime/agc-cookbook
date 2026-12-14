"""Render two node clients, one warm pool and an independent CSI reader."""
import json
import sys
from resources import NODE, base, container, obj, pool
from settings import target_node

hosts = (NODE, target_node())


def reader():
    mount = dict(name="data", mountPath="/check", readOnly=True)
    volume = dict(name="data", persistentVolumeClaim=dict(claimName="cfs-shared", readOnly=True))
    return obj("Pod", "cfs-node-reader", spec=base(
        container("reader", volumeMounts=[mount]), volumes=[volume]))


def broker(index):
    mount = dict(name="socket", mountPath="/node-csi", readOnly=True)
    socket = dict(name="socket", hostPath=dict(
        path="/var/lib/kubelet/plugins/com.tencent.cloud.csi.cfs", type="Directory"))
    spec = base(container("operator", volumeMounts=[mount],
                          securityContext={"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}),
                volumes=[socket])
    spec["nodeSelector"]["kubernetes.io/hostname"] = hosts[index]
    return obj("Pod", f"cfs-operator-{index}", spec=spec)


def warm():
    template = pool()
    template["spec"]["runtimes"] = [{"name": "agent-runtime"}]
    template["metadata"]["name"] = "workspace-pool"
    pod = template["spec"]["template"]
    pod["metadata"]["labels"] = {
        **pod["metadata"]["labels"],
        "placement": "cfs-workload",
    }
    spec = pod["spec"]
    spec["volumes"][0]["name"] = "cfs-host"
    work = spec["containers"][0]
    work["volumeMounts"][0]["name"] = "cfs-host"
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


items = {"pool": warm, "reader": lambda: [reader()]}[sys.argv[1]]()
print(json.dumps({"apiVersion": "v1", "kind": "List", "items": items}))
