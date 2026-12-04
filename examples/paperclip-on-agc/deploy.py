#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import subprocess

HERE = Path(__file__).resolve().parent
APP = os.getenv("PAPERCLIP_NAMESPACE", "paperclip-cookbook")
RUN = os.getenv("PAPERCLIP_RUN_NAMESPACE", f"{APP}-run")
PULL = "paperclip-cookbook-pull"
AUTH_SECRET = "paperclip-cookbook-auth"
SERVER_IMAGE = os.getenv("SERVER_IMAGE", "")
ORIGIN = os.getenv("PAPERCLIP_URL", "http://127.0.0.1:19104")
CONTROL = f"paperclip-server.{APP}.svc.cluster.local"
NODE = "node:24.16.0-bookworm-slim@sha256:2c87ef9bd3c6a3bd4b472b4bec2ce9d16354b0c574f736c476489d09f560a203"
POSTGRES = "postgres:17-bookworm@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7"
owner = {"app.kubernetes.io/part-of": "paperclip-agc-cookbook"}


def kube(*args, **kwargs):
    return subprocess.run(["kubectl", *args], check=True, **kwargs)


def resource(kind, name, namespace=None, api="v1", labels=None, **spec):
    metadata = {"name": name, "labels": owner | (labels or {})}
    if namespace is not None:
        metadata["namespace"] = namespace
    return {"apiVersion": api, "kind": kind, "metadata": metadata, **spec}


def apply(*objects):
    document = {"apiVersion": "v1", "kind": "List", "items": objects}
    kube("apply", "-f", "-", input=json.dumps(document), text=True)


def lookup(kind, name, namespace=None):
    scope = ["-n", namespace] if namespace else []
    result = kube(*scope, "get", kind, name, "--ignore-not-found", "-o", "json", capture_output=True)
    return json.loads(result.stdout or "{}")


def namespace(name, restricted=False):
    row = lookup("namespace", name)
    if row and row.get("metadata", {}).get("labels", {}).get("app.kubernetes.io/part-of") != owner["app.kubernetes.io/part-of"]:
        raise SystemExit(f"Namespace {name} already belongs to a different deployment.")
    labels = {"pod-security.kubernetes.io/enforce": "restricted"} if restricted else {}
    apply(resource("Namespace", name, labels=labels))


def env(name, value=None):
    if value is not None:
        return {"name": name, "value": value}
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": AUTH_SECRET, "key": name}}}


def mount(name, path, **options):
    return {"name": name, "mountPath": path, **options}


def container(name, image, port, **options):
    return {"name": name, "image": image, "ports": [{"containerPort": port}], **options}


def workload(name, process, token=False, volumes=(), security=None):
    labels = {"app": name}
    pod = {"containers": [process], "volumes": list(volumes), "automountServiceAccountToken": token}
    if token:
        pod["serviceAccountName"] = "paperclip-server"
        pod["imagePullSecrets"] = [{"name": PULL}] if os.getenv("REGISTRY_AUTH_FILE") else []
    if security:
        pod["securityContext"] = security
    return resource("Deployment", name, APP, api="apps/v1", spec={
        "replicas": 1, "strategy": {"type": "Recreate"}, "selector": {"matchLabels": labels},
        "template": {"metadata": {"labels": labels}, "spec": pod},
    })


def service(name, port):
    return resource("Service", name, APP, spec={"selector": {"app": name}, "ports": [{"port": port}]})


def persistent(name):
    spec = {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "10Gi"}}}
    if "STORAGE_CLASS" in os.environ:
        spec["storageClassName"] = os.environ["STORAGE_CLASS"]
    return resource("PersistentVolumeClaim", name, APP, spec=spec)


def volume(name):
    return {"name": "data", "persistentVolumeClaim": {"claimName": name}}


def limits(cpu, memory, maximum_cpu, maximum_memory):
    return {"requests": {"cpu": cpu, "memory": memory}, "limits": {"cpu": maximum_cpu, "memory": maximum_memory}}


def rule(group, things, verbs, **extra):
    return {"apiGroups": [group], "resources": things, "verbs": verbs, **extra}


def permissions():
    rbac = "rbac.authorization.k8s.io/v1"
    role_name = f"{APP}-namespace-reader"
    actor = [{"kind": "ServiceAccount", "name": "paperclip-server", "namespace": APP}]
    def binding(kind, name, owner_namespace, role_kind, role):
        return resource(kind, name, owner_namespace, api=rbac, subjects=actor,
                        roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": role_kind, "name": role})
    return (
        resource("ServiceAccount", "paperclip-server", APP),
        resource("ClusterRole", role_name, api=rbac, rules=[rule("", ["namespaces"], ["get"], resourceNames=[RUN])]),
        binding("ClusterRoleBinding", role_name, None, "ClusterRole", role_name),
        resource("Role", "paperclip-runner", RUN, api=rbac, rules=[
            rule("", ["serviceaccounts", "resourcequotas", "limitranges"], ["get", "create"]),
            rule("", ["pods"], ["get", "list", "watch"]),
            rule("", ["pods/exec"], ["get", "create"]),
            rule("", ["pods/log"], ["get"]),
            rule("", ["secrets"], ["create", "delete"]),
            rule("rbac.authorization.k8s.io", ["roles", "rolebindings"], ["get", "create"]),
            rule("networking.k8s.io", ["networkpolicies"], ["get", "create", "delete"]),
            rule("agents.x-k8s.io", ["sandboxes"], ["get", "list", "create", "delete"]),
        ]),
        binding("RoleBinding", "paperclip-runner", RUN, "Role", "paperclip-runner"),
    )


def network_policy():
    destinations = []
    for app, port in (("paperclip-server", 3100), ("paperclip-smoke-model", 8080)):
        destinations.append({"to": [{
            "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": APP}},
            "podSelector": {"matchLabels": {"app": app}},
        }], "ports": [{"protocol": "TCP", "port": port}]})
    return resource("NetworkPolicy", "paperclip-cookbook-services", RUN, api="networking.k8s.io/v1", spec={
        "podSelector": {"matchLabels": {"paperclip.io/role": "agent"}},
        "policyTypes": ["Egress"], "egress": destinations,
    })


def deploy():
    dns_label = re.compile(r"[a-z][a-z0-9-]{0,43}[a-z0-9]")
    if not dns_label.fullmatch(APP) or not dns_label.fullmatch(RUN) or APP == RUN:
        raise SystemExit("Choose separate lowercase DNS names of 2–45 characters for the two namespaces.")
    prefix, separator, slug = RUN.rpartition("-")
    if not separator or len(prefix) > 31 or len(slug) > 32:
        raise SystemExit("Choose a run namespace with a prefix and suffix separated by a hyphen, each at most 32 characters.")
    if not SERVER_IMAGE:
        raise SystemExit("Set SERVER_IMAGE to the built, accessible server image.")
    kube("get", "runtimeclass", "cube")
    kube("get", "--raw", "/apis/agents.x-k8s.io/v1alpha1", stdout=subprocess.DEVNULL)
    namespace(APP)
    namespace(RUN, restricted=True)

    if not lookup("secret", AUTH_SECRET, APP):
        password = token_hex(24)
        apply(resource("Secret", AUTH_SECRET, APP, type="Opaque", stringData={
            "POSTGRES_PASSWORD": password,
            "DATABASE_URL": f"postgresql://paperclip:{password}@postgres:5432/paperclip",
            "BETTER_AUTH_SECRET": token_hex(32),
            "PAPERCLIP_AGENT_JWT_SECRET": token_hex(32),
            "PAPERCLIP_TOOL_ACTION_SIGNING_SECRET": token_hex(32),
        }))
    if auth_file := os.getenv("REGISTRY_AUTH_FILE"):
        config = Path(auth_file).read_text()
        if not any(item.get("auth") for item in json.loads(config).get("auths", {}).values()):
            raise SystemExit("REGISTRY_AUTH_FILE must contain inline pull credentials for the registry.")
        import base64
        payload = base64.b64encode(config.encode()).decode()
        for name in (APP, RUN):
            apply(resource("Secret", PULL, name, type="kubernetes.io/dockerconfigjson", data={".dockerconfigjson": payload}))

    uid = {"runAsUser": 1000, "runAsGroup": 1000, "fsGroup": 1000}
    apply(*permissions(), network_policy(), persistent("paperclip-data"), persistent("postgres-data"))
    postgres = container("postgres", POSTGRES, 5432,
        env=[env("POSTGRES_USER", "paperclip"), env("POSTGRES_DB", "paperclip"),
             env("PGDATA", "/var/lib/postgresql/data/pgdata"), env("POSTGRES_PASSWORD")],
        readinessProbe={"exec": {"command": ["pg_isready", "-U", "paperclip", "-d", "paperclip"]}},
        resources=limits("100m", "256Mi", "1", "1Gi"), volumeMounts=[mount("data", "/var/lib/postgresql/data")])
    apply(service("postgres", 5432), workload("postgres", postgres, volumes=[volume("postgres-data")]))

    fixture_config = resource("ConfigMap", "paperclip-smoke-model", APP, data={
        "smoke-model.mjs": (HERE / "smoke-model.mjs").read_text(),
    })
    fixture = container("fixture", NODE, 8080, command=["node", "/fixture/smoke-model.mjs"],
        readinessProbe={"httpGet": {"path": "/health", "port": 8080}},
        resources=limits("50m", "64Mi", "250m", "128Mi"), volumeMounts=[mount("fixture", "/fixture", readOnly=True)])
    apply(fixture_config, service("paperclip-smoke-model", 8080), workload("paperclip-smoke-model", fixture, security=uid,
        volumes=[{"name": "fixture", "configMap": {"name": "paperclip-smoke-model"}}]))
    kube("-n", APP, "rollout", "status", "deployment/postgres", "--timeout=240s")

    server = container("server", SERVER_IMAGE, 3100, env=[
        env("HOST", "0.0.0.0"), env("PORT", "3100"), env("HOME", "/paperclip"), env("PAPERCLIP_HOME", "/paperclip"),
        env("PAPERCLIP_DEPLOYMENT_MODE", "authenticated"), env("PAPERCLIP_DEPLOYMENT_EXPOSURE", "private"),
        env("PAPERCLIP_PUBLIC_URL", ORIGIN), env("PAPERCLIP_AUTH_BASE_URL_MODE", "explicit"),
        env("BETTER_AUTH_TRUSTED_ORIGINS", ORIGIN), env("PAPERCLIP_ALLOWED_HOSTNAMES", f"localhost,127.0.0.1,{CONTROL}"),
        env("PAPERCLIP_API_URL", f"http://{CONTROL}:3100"), env("PAPERCLIP_TELEMETRY_DISABLED", "1"),
        env("OPENCODE_DISABLE_MODELS_FETCH", "true"), env("OPENCODE_DISABLE_DEFAULT_PLUGINS", "true"),
        *[env(key) for key in ("DATABASE_URL", "BETTER_AUTH_SECRET", "PAPERCLIP_AGENT_JWT_SECRET", "PAPERCLIP_TOOL_ACTION_SIGNING_SECRET")],
    ], command=["node", "/opt/paperclip/node_modules/@paperclipai/server/dist/index.js"],
        workingDir="/paperclip", readinessProbe={"tcpSocket": {"port": 3100}, "periodSeconds": 5},
        resources=limits("300m", "512Mi", "2", "3Gi"), volumeMounts=[mount("data", "/paperclip")])
    apply(service("paperclip-server", 3100),
          workload("paperclip-server", server, token=True, volumes=[volume("paperclip-data")], security=uid))
    for name in ("paperclip-smoke-model", "paperclip-server"):
        kube("-n", APP, "rollout", "status", f"deployment/{name}", "--timeout=300s")
    print(f"kubectl -n {APP} port-forward svc/paperclip-server 19104:3100")


if __name__ == "__main__":
    deploy()
