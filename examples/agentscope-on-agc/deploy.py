"""Deploy the private AgentScope example to an existing demo namespace."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ns = os.environ["NAMESPACE"]
state = Path(os.environ["DEMO_STATE"])
state.mkdir(parents=True, exist_ok=True, mode=0o700)
os.umask(0o077)
part = {"app.kubernetes.io/part-of": "agentscope-on-agc"}
pull_name = os.getenv("IMAGE_PULL_SECRET")
pod_base = {"enableServiceLinks": False}
if pull_name:
    pod_base["imagePullSecrets"] = [{"name": pull_name}]


def resource(kind, name, api="v1", *, cluster=False, **fields):
    meta = {"name": name, "labels": part}
    if not cluster:
        meta["namespace"] = ns
    return {"apiVersion": api, "kind": kind, "metadata": meta, **fields}


def apply(items):
    manifest = json.dumps({"apiVersion": "v1", "kind": "List", "items": items})
    subprocess.run(["kubectl", "--request-timeout=35s", "apply", "-f", "-"],
                   input=manifest, text=True, check=True)


def value(name):
    path = state / name
    if not path.exists():
        path.write_text(secrets.token_urlsafe(24))
    return path.read_text().strip()


def secret_key(name):
    return {"name": name, "valueFrom": {
        "secretKeyRef": {"name": "agentscope-demo", "key": name},
    }}


def service(name, port):
    return resource("Service", name, spec={"selector": {"app": name}, "ports": [{"port": port}]})


def deployment(name, spec):
    labels = {"app": name}
    return resource("Deployment", name, "apps/v1", spec={
        "replicas": 1, "strategy": {"type": "Recreate"},
        "selector": {"matchLabels": labels},
        "template": {"metadata": {"labels": labels | part}, "spec": pod_base | spec},
    })


def policy(name, selector, spec):
    return resource("NetworkPolicy", name, "networking.k8s.io/v1", spec={
        "podSelector": {"matchLabels": selector}, **spec,
    })


rbac = "rbac.authorization.k8s.io/v1"
namespace = json.loads(subprocess.check_output(
    ["kubectl", "get", "namespace", ns, "-o", "json"], text=True,
))
if namespace["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") != "agentscope-on-agc":
    raise SystemExit("The target namespace must be tagged for this example.")

if sys.argv[1:] == ["redis"]:
    common = {
        key: value(key) for key in
        ("REDIS_PASSWORD", "DOWNLOAD_SECRET", "DEMO_TOKEN_A", "DEMO_TOKEN_B", "DEMO_TOKEN_OPS", "FIXTURE_TOKEN")
    }
    apply([
        resource("Secret", "agentscope-demo", stringData=common),
        resource("PersistentVolumeClaim", "redis-data", spec={
            "storageClassName": os.environ["CBS_STORAGE_CLASS"], "accessModes": ["ReadWriteOnce"],
            "resources": {"requests": {"storage": "10Gi"}},
        }),
        service("redis", 6379),
        deployment("redis", {
            "automountServiceAccountToken": False, "securityContext": {"fsGroup": 999},
            "containers": [{
                "name": "redis", "image": os.environ["REDIS_IMAGE"],
                "command": ["sh", "-ec", 'exec redis-server --appendonly yes --dir /data --requirepass "$REDIS_PASSWORD"'],
                "env": [secret_key("REDIS_PASSWORD")], "ports": [{"containerPort": 6379}],
                "securityContext": {"runAsUser": 999, "runAsGroup": 999, "allowPrivilegeEscalation": False},
                "readinessProbe": {"exec": {"command": ["sh", "-ec", 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli ping | grep -q PONG']}, "periodSeconds": 3},
                "resources": {"requests": {"cpu": "50m", "memory": "128Mi"}, "limits": {"cpu": "500m", "memory": "512Mi"}},
                "volumeMounts": [{"name": "data", "mountPath": "/data"}],
            }],
            "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": "redis-data"}}],
        }),
        policy("redis", {"app": "redis"}, {"policyTypes": ["Ingress"], "ingress": [{
            "from": [{"podSelector": {"matchLabels": {"app": "agentscope"}}}],
            "ports": [{"port": 6379, "protocol": "TCP"}],
        }]}),
    ])
elif sys.argv[1:] == ["service"]:
    image = os.environ["APP_IMAGE"]
    name = "agentscope-workspaces"
    parent = Path(__file__).resolve().parent
    plain = {
        "WORKSPACE_IMAGE": image, "IMAGE_PULL_SECRET": pull_name or "",
        "AWV_STORAGE_CLASS": os.getenv("AWV_STORAGE_CLASS", "awv-btrfs"),
        "CUBE_SOURCE_NODE": os.getenv("CUBE_SOURCE_NODE", ""),
        "CUBE_TARGET_NODES": os.getenv("CUBE_TARGET_NODES", ""),
    }
    apply([
        resource("ServiceAccount", "workspace", automountServiceAccountToken=False),
        resource("ServiceAccount", "agentscope"),
        resource("Role", name, rbac, rules=[
            {"apiGroups": [""], "resources": ["pods", "persistentvolumeclaims"], "verbs": ["get", "create", "delete"]},
            {"apiGroups": [""], "resources": ["pods/exec"], "verbs": ["get", "create"]},
        ]),
        resource("RoleBinding", name, rbac,
                 roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": name},
                 subjects=[{"kind": "ServiceAccount", "name": "agentscope", "namespace": ns}]),
        resource("ClusterRole", ns + "-read-namespace", rbac, cluster=True, rules=[
            {"apiGroups": [""], "resources": ["namespaces"], "resourceNames": [ns], "verbs": ["get"]},
        ]),
        resource("ClusterRoleBinding", ns + "-read-namespace", rbac, cluster=True,
                 roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": ns + "-read-namespace"},
                 subjects=[{"kind": "ServiceAccount", "name": "agentscope", "namespace": ns}]),
        resource("ConfigMap", "agentscope", data={f: (parent/f).read_text() for f in ("app.py", "fixture.py")}),
        service("agentscope", 8080),
        deployment("agentscope", {
            "serviceAccountName": "agentscope",
            "containers": [{
                "name": "app", "image": image,
                "command": ["python", "-m", "uvicorn", "app:app", "--app-dir", "/opt/demo", "--host", "0.0.0.0", "--port", "8080"],
                "env": ([{"name": k, "value": v} for k, v in plain.items()]
                        + [secret_key(k) for k in ("REDIS_PASSWORD", "DOWNLOAD_SECRET", "DEMO_TOKEN_A", "DEMO_TOKEN_B", "DEMO_TOKEN_OPS", "FIXTURE_TOKEN")]
                        + [{"name": "POD_NAMESPACE", "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}}]),
                "ports": [{"containerPort": 8080}],
                "readinessProbe": {"httpGet": {"path": "/health", "port": 8080}, "periodSeconds": 3},
                "resources": {"requests": {"cpu": "150m", "memory": "256Mi"}, "limits": {"cpu": "2", "memory": "1Gi"}},
                "volumeMounts": [{"name": "demo", "mountPath": "/opt/demo", "readOnly": True}],
            }],
            "volumes": [{"name": "demo", "configMap": {"name": "agentscope"}}],
        }),
        policy("workspaces", {"agentscope.workspace": "true"}, {
            "policyTypes": ["Ingress", "Egress"], "ingress": [], "egress": [],
        }),
    ])
else:
    raise SystemExit("Use: deploy.py redis|service")
