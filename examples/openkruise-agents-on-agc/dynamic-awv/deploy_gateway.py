#!/usr/bin/env python3
"""Render cluster-local AWV adapter and bounded Kubernetes permissions."""
from pathlib import Path
import json
import subprocess
import sys

from settings import NAMESPACE as NS, PYTHON_IMAGE, kubectl_args, selected_node, target_node
NAME = "awv-e2b"
RBAC = "rbac.authorization.k8s.io/v1"
KUBE = kubectl_args()
DISKS = ["awv-a", "awv-b"]
VOLUMES = [
    subprocess.check_output([*KUBE, "get", "pvc", disk, "-o", "jsonpath={.spec.volumeName}"], text=True)
    for disk in DISKS
]
assert all(VOLUMES) and len(set(VOLUMES)) == 2
HERE = Path(__file__).parent
SOURCE = {name: (HERE / name).read_text() for name in ("awv_gateway.py", "settings.py")}


def resource(kind, spec=None, api="v1", cluster=False, **fields):
    meta = {"name": NS + "-" + NAME if cluster else NAME}
    if not cluster:
        meta["namespace"] = NS
    return {"apiVersion": api, "kind": kind, "metadata": meta, **fields,
            **({"spec": spec} if spec is not None else {})}


def bind(cluster):
    kind = "ClusterRole" if cluster else "Role"
    target = NS + "-" + NAME if cluster else NAME
    return resource(kind + "Binding", api=RBAC, cluster=cluster,
                    subjects=[{"kind": "ServiceAccount", "name": NAME, "namespace": NS}],
                    roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": kind, "name": target})


manifest = [
    resource("ServiceAccount"),
    resource("Role", api=RBAC, rules=[
        {"apiGroups": [""], "resources": ["persistentvolumeclaims"], "resourceNames": DISKS,
         "verbs": ["get", "patch"]},
        {"apiGroups": [""], "resources": ["pods"], "verbs": ["get"]},
        {"apiGroups": [""], "resources": ["pods/exec"], "verbs": ["create", "get"]},
    ]),
    bind(False),
    resource("ClusterRole", api=RBAC, cluster=True, rules=[
        {"apiGroups": [""], "resources": ["persistentvolumes"], "resourceNames": VOLUMES, "verbs": ["get"]},
    ]),
    bind(True),
    resource("ConfigMap", data={**SOURCE, "owners.json": Path(sys.argv[1]).read_text()}),
    resource("Service", spec={"selector": {"app": NAME}, "ports": [{"port": 8081, "targetPort": 8081}]}),
    resource("Pod", spec={
        "serviceAccountName": NAME,
        "terminationGracePeriodSeconds": 5,
        "containers": [{
            "name": NAME, "image": PYTHON_IMAGE,
            "command": ["sh", "-ec", "until test -x /tmp/kubectl; do sleep 1; done; exec python /opt/awv/awv_gateway.py"],
            "env": [
                {"name": "AWV_NAMESPACE", "value": NS},
                {"name": "AWV_NODE", "value": selected_node()},
                {"name": "AWV_TARGET_NODE", "value": target_node()},
                {"name": "E2B_UPSTREAM", "value": "http://sandbox-manager:8080"},
                {"name": "BIND", "value": "0.0.0.0"},
                {"name": "PORT", "value": "8081"},
                {"name": "KUBECTL", "value": "/tmp/kubectl"},
                {"name": "AWV_OWNERS", "value": "/opt/awv/owners.json"},
            ],
            "volumeMounts": [{"name": "source", "mountPath": "/opt/awv", "readOnly": True}],
            "readinessProbe": {"tcpSocket": {"port": 8081}, "periodSeconds": 2},
        }],
        "nodeSelector": {"kubernetes.io/hostname": selected_node()},
        "volumes": [{"name": "source", "configMap": {"name": NAME}}],
    }),
]
manifest[-1]["metadata"]["labels"] = {"app": NAME}
print(json.dumps({"apiVersion": "v1", "kind": "List", "items": manifest}))
