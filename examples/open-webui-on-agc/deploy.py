"""Deploy a private Open WebUI and isolated Open Terminal workers on AGC."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("namespace")
parser.add_argument("--mode", choices=("dual", "checkpoint"), default="dual")
args = parser.parse_args()
if args.namespace in {"default", "kube-system", "kube-public", "kube-node-lease"}:
    parser.error("Choose a dedicated example namespace.")
os.umask(0o077)

NS = args.namespace
HERE = Path(__file__).resolve().parent
STATE = Path(os.environ.get("DEMO_STATE", ".state/" + NS))
STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
LABEL = {"app.kubernetes.io/part-of": "open-webui-on-agc"}
WEB = os.getenv("WEBUI_IMAGE", "ghcr.io/open-webui/open-webui@sha256:b94878231a6abb44b3679bdefe91730b2043d37d694adf9ecfc779383b7018f2")
TERMINAL = os.getenv("TERMINAL_IMAGE", "ghcr.io/open-webui/open-terminal@sha256:aa4eb1ea2fb9b63dd3159ae5a29eae2e18469772285ce04f84ffcf020688a0b2")
FIXTURE = os.getenv("FIXTURE_IMAGE", TERMINAL)
CBS = os.environ["CBS_STORAGE_CLASS"]
AWV = os.getenv("AWV_STORAGE_CLASS", "awv-btrfs")
BASE_POD = {"automountServiceAccountToken": False, "enableServiceLinks": False}


def kube(*cmd, data=None):
    subprocess.run(["kubectl", "--request-timeout=35s", *cmd], input=data, text=True, check=True)


def obj(kind, name, api="v1", **kwargs):
    meta = {"name": name, "labels": LABEL}
    if kind != "Namespace":
        meta["namespace"] = NS
    return {"apiVersion": api, "kind": kind, "metadata": meta, **kwargs}


def password(name):
    path = STATE / name
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32))
    return path.read_text().strip()


def env(values, secret_name=None, keys=()):
    public = [{"name": key, "value": str(value)} for key, value in values.items()]
    private = [{"name": key, "valueFrom": {"secretKeyRef": {"name": secret_name, "key": key}}} for key in keys]
    return public + private


def pod_settings():
    pod = {**BASE_POD, "nodeSelector": {"kubernetes.io/arch": "amd64"}}
    pull = os.getenv("IMAGE_PULL_SECRET")
    if pull:
        pod["imagePullSecrets"] = [{"name": pull}]
    return pod


def workload(name, pod, standalone=False):
    if standalone:
        resource = obj("Pod", name, spec=pod)
        resource["metadata"]["labels"] = {**LABEL, "app": name}
        return resource
    labels = {"app": name}
    return obj("Deployment", name, "apps/v1", spec={
        "replicas": 1, "strategy": {"type": "Recreate"}, "selector": {"matchLabels": labels},
        "template": {"metadata": {"labels": {**LABEL, **labels}}, "spec": pod},
    })


def service(name, port):
    return obj("Service", name, spec={"selector": {"app": name}, "ports": [{"name": "http", "port": port}]})


def pvc(name, storage, mode, size):
    return obj("PersistentVolumeClaim", name, spec={
        "storageClassName": storage, "accessModes": [mode],
        "resources": {"requests": {"storage": size}},
    })


def resources(cpu, memory, limit_cpu, limit_memory):
    return {"requests": {"cpu": cpu, "memory": memory}, "limits": {"cpu": limit_cpu, "memory": limit_memory}}


def terminal(key):
    name, claim = f"terminal-{key}", f"workspace-{key}"
    standalone = args.mode == "checkpoint"
    security = {"runAsNonRoot": True, "runAsUser": 1001, "runAsGroup": 1001,
                "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}
    pod = {
        **pod_settings(), "runtimeClassName": os.getenv("CUBE_RUNTIME_CLASS", "cube"),
        "securityContext": {"fsGroup": 1001, "fsGroupChangePolicy": "OnRootMismatch"},
        "containers": [{
            "name": "terminal", "image": TERMINAL,
            "args": ["run", "--cwd", "/home/user", "--host", "0.0.0.0", "--port", "8000"],
            "env": env({"OPEN_TERMINAL_ENABLE_BROWSER": "false", "OPEN_TERMINAL_ENABLE_DESKTOP": "false"},
                       name, ("OPEN_TERMINAL_API_KEY",)),
            "ports": [{"containerPort": 8000}],
            "securityContext": security, "readinessProbe": {"httpGet": {"path": "/health", "port": 8000}, "periodSeconds": 3},
            "resources": resources("100m", "128Mi", "1", "1024Mi"),
            "volumeMounts": [{"name": "home", "mountPath": "/home/user"},
                             {"name": "demo", "mountPath": "/opt/demo", "readOnly": True}],
        }],
        "volumes": [{"name": "home", "persistentVolumeClaim": {"claimName": claim}},
                    {"name": "demo", "configMap": {"name": "open-webui-demo"}}],
    }
    node = os.getenv("TERMINAL_NODE_" + key.upper())
    if node:
        if standalone:
            raise SystemExit("The checkpoint Pod must remain eligible for a different node")
        pod["nodeSelector"]["kubernetes.io/hostname"] = node
    policy = obj("NetworkPolicy", name, "networking.k8s.io/v1",
                 spec={"podSelector": {"matchLabels": {"app": name}}, "policyTypes": ["Ingress", "Egress"],
                       "ingress": [{"from": [{"podSelector": {"matchLabels": {"app": "webui"}}}],
                                    "ports": [{"protocol": "TCP", "port": 8000}]}], "egress": []})
    return [obj("Secret", name, stringData={"OPEN_TERMINAL_API_KEY": password(key + ".terminal")}),
            pvc(claim, AWV, "ReadWriteOncePod", "10Gi"), service(name, 8000),
            workload(name, pod, standalone=standalone), policy]


def web():
    pod = {
        **pod_settings(),
        "containers": [{
            "name": "webui", "image": WEB, "ports": [{"containerPort": 8080}],
            "env": env({"WEBUI_ADMIN_EMAIL": "admin@example.com",
                        "WEBUI_ADMIN_NAME": "AGC Admin",
                        "ENABLE_SIGNUP": "false", "ENABLE_OLLAMA_API": "false",
                        "ENABLE_OPENAI_API": "true", "OPENAI_API_BASE_URL": os.getenv("MODEL_URL", "http://fixture:8080/v1"),
                        "ENABLE_VERSION_UPDATE_CHECK": "false", "ENABLE_CODE_EXECUTION": "false",
                        "ENABLE_CODE_INTERPRETER": "false", "ENABLE_TOOL_SERVERS": "true",
                        "RAG_EMBEDDING_ENGINE": "openai", "OFFLINE_MODE": "true", "UVICORN_WORKERS": "1",
                        "ENABLE_TITLE_GENERATION": "false", "ENABLE_FOLLOW_UP_GENERATION": "false",
                        "ENABLE_TAGS_GENERATION": "false"},
                       "webui", ("WEBUI_SECRET_KEY", "WEBUI_ADMIN_PASSWORD", "OPENAI_API_KEY")),
            "volumeMounts": [{"name": "web-data", "mountPath": "/app/backend/data"}],
            "resources": resources("150m", "512Mi", "2", "3Gi"),
            "readinessProbe": {"httpGet": {"path": "/health", "port": 8080}, "periodSeconds": 4},
        }],
        "volumes": [{"name": "web-data", "persistentVolumeClaim": {"claimName": "web-data"}}],
    }
    admin = {"WEBUI_ADMIN_PASSWORD": password("admin.password"), "WEBUI_SECRET_KEY": password("web.secret"),
             "OPENAI_API_KEY": os.getenv("MODEL_API_KEY", "local-fixture")}
    return [obj("Secret", "webui", stringData=admin), service("webui", 8080),
            pvc("web-data", CBS, "ReadWriteOnce", "10Gi"), workload("webui", pod)]


def model_fixture():
    pod = {
        **pod_settings(), "securityContext": {"runAsUser": 1001, "runAsGroup": 1001, "runAsNonRoot": True},
        "containers": [{
            "name": "fixture", "image": FIXTURE, "command": ["python", "/opt/demo/fixture.py"],
            "ports": [{"containerPort": 8080}], "volumeMounts": [{"name": "demo", "mountPath": "/opt/demo", "readOnly": True}],
            "readinessProbe": {"httpGet": {"path": "/health", "port": 8080}}, "resources": resources("20m", "32Mi", "400m", "128Mi"),
        }],
        "volumes": [{"name": "demo", "configMap": {"name": "open-webui-demo"}}],
    }
    return [service("fixture", 8080), workload("fixture", pod)]


items = [obj("ConfigMap", "open-webui-demo", data={
    name: (HERE / name).read_text() for name in ("fixture.py", "summarize.py", "fd-probe.py")
}), *web()]
if not os.getenv("MODEL_URL"):
    items.extend(model_fixture())
for key in ("a", "b") if args.mode == "dual" else ("pause",):
    items.extend(terminal(key))
existing = subprocess.check_output(["kubectl", "--request-timeout=20s", "get", "namespace",
    NS, "--ignore-not-found", "-o", "json"], text=True)
if existing and json.loads(existing)["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") != LABEL["app.kubernetes.io/part-of"]:
    raise SystemExit("The existing namespace is outside this example.")
kube("apply", "-f", "-", data=json.dumps(obj("Namespace", NS)))
kube("apply", "-f", "-", data=json.dumps({"apiVersion": "v1", "kind": "List", "items": items}))
