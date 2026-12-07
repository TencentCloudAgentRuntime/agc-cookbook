#!/usr/bin/env python3
"""Deploy two private OpenCode workspaces, or one standalone checkpoint target."""
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMESPACE = sys.argv[1]
if not re.fullmatch(r"[a-z][a-z0-9-]{0,60}[a-z0-9]", NAMESPACE):
    raise SystemExit("Invalid test namespace")
MODE = os.getenv("OPENCODE_MODE", "ha")
if MODE not in {"ha", "checkpoint"}:
    raise SystemExit("OPENCODE_MODE must be ha or checkpoint")
RUNTIME = os.getenv("OPENCODE_RUNTIME_CLASS", "cube")
IMAGE = os.environ["OPENCODE_RUNTIME_IMAGE"]
FIXTURE = os.getenv("OPENCODE_FIXTURE_IMAGE", "docker.io/library/node:24.16.0-bookworm-slim@sha256:2c87ef9bd3c6a3bd4b472b4bec2ce9d16354b0c574f736c476489d09f560a203")
EDGE = os.getenv("OPENCODE_EDGE_IMAGE", "docker.io/library/caddy:2.11.2-alpine@sha256:834468128c7696cec0ceea6172f7d692daf645ae51983ca76e39da54a97c570d")
CONFIG = Path(os.environ.get("OPENCODE_CONFIG_FILE", HERE / "opencode.json"))
PASSWORDS = Path(os.getenv("OPENCODE_PASSWORD_DIR", f".state/{NAMESPACE}"))
CLAIMS = {"workspace": (os.getenv("AWV_STORAGE_CLASS", "awv-btrfs"), "ReadWriteOncePod"),
          "data": (os.environ["CBS_STORAGE_CLASS"], "ReadWriteOnce")} if MODE == "ha" else {
              "workspace": (os.getenv("AWV_STORAGE_CLASS", "awv-btrfs"), "ReadWriteOncePod")}
BASE = {"app.kubernetes.io/part-of": "opencode-on-agc"}
SECURITY = {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]},
            "runAsUser": 1000, "runAsGroup": 1000, "runAsNonRoot": True}


def kubectl(*args, input_=None):
    return subprocess.run(["kubectl", "--request-timeout=35s", *args], input=input_, check=True)


def ns_object(api, kind, name, **fields):
    metadata = {"name": name, "labels": BASE} if kind == "Namespace" else {
        "name": name, "namespace": NAMESPACE, "labels": BASE}
    return {"apiVersion": api, "kind": kind, "metadata": metadata, **fields}


def service(name, selector, ports):
    return ns_object("v1", "Service", name, spec={"selector": selector, "ports": ports})


def port(name, number):
    return {"name": name, "port": number, "targetPort": number, "protocol": "TCP"}


def secret(workspace):
    target = PASSWORDS / f"{workspace}.password"
    if not target.exists():
        target.write_text(secrets.token_urlsafe(30))
        target.chmod(0o600)
    return ns_object("v1", "Secret", f"opencode-{workspace}", type="Opaque",
                     stringData={"password": target.read_text().strip()})


def deployment(name, labels, pod, replicas=1, recreate=False):
    spec = {"replicas": replicas, "selector": {"matchLabels": labels},
            "template": {"metadata": {"labels": labels}, "spec": pod}}
    if recreate:
        spec["strategy"] = {"type": "Recreate"}
    return ns_object("apps/v1", "Deployment", name, spec=spec)


def workspace_resources(name):
    labels = {"app": f"opencode-{name}", "workspace": name, **BASE}
    resources = [secret(name), service(f"opencode-{name}", labels, [port("http", 4096)])]
    volumes = [{"name": "demo", "configMap": {"name": "opencode-example"}}]
    mounts = [{"name": "demo", "mountPath": "/opt/demo", "readOnly": True}]
    for ident, (storage, access) in CLAIMS.items():
        resource_name = f"{name}-{ident}"
        resources.append(ns_object("v1", "PersistentVolumeClaim", resource_name, spec={
            "storageClassName": storage, "accessModes": [access],
            "resources": {"requests": {"storage": "10Gi"}}}))
        volumes.append({"name": ident, "persistentVolumeClaim": {"claimName": resource_name}})
        mounts.append({"name": ident, "mountPath": "/workspace" if ident == "workspace" else "/var/lib/opencode"})
    track = {"home": "/home/opencode", "config": "/opt/demo/opencode.json",
             "data": "/var/lib/opencode" if MODE == "ha" else "/home/opencode/.local/share"}
    home_env = [{"name": key, "value": value} for key, value in {
        "HOME": track["home"], "XDG_DATA_HOME": track["data"], "OPENCODE_CONFIG": track["config"],
        "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_MODELS_FETCH": "1",
    }.items()]
    placement = os.getenv(f"OPENCODE_NODE_{name.upper()}")
    pod = {
        "runtimeClassName": RUNTIME, "automountServiceAccountToken": False,
        "securityContext": {"fsGroup": 1000, "fsGroupChangePolicy": "OnRootMismatch",
                            "seccompProfile": {"type": "RuntimeDefault"}},
        "volumes": volumes,
        "initContainers": [{
            "name": "seed", "image": IMAGE, "command": ["/bin/sh", "-ec", (HERE / "seed.sh").read_text()],
            "securityContext": SECURITY, "volumeMounts": mounts,
        }],
        "containers": [{
            "name": "opencode", "image": IMAGE, "workingDir": "/workspace/repo",
            "command": ["opencode", "serve", "--hostname", "0.0.0.0", "--port", "4096"],
            "env": [*home_env, {"name": "OPENCODE_PASSWORD", "valueFrom": {
                "secretKeyRef": {"name": f"opencode-{name}", "key": "password"}}}],
            "ports": [{"name": "http", "containerPort": 4096}], "securityContext": SECURITY,
            "volumeMounts": mounts,
            "resources": {"requests": {"cpu": "100m", "memory": "256Mi"}, "limits": {"cpu": "1", "memory": "1536Mi"}},
            "readinessProbe": {"tcpSocket": {"port": 4096}, "periodSeconds": 3},
        }],
    }
    pull = os.getenv("OPENCODE_PULL_SECRET")
    if pull:
        pod["imagePullSecrets"] = [{"name": pull}]
    model_secret = os.getenv("OPENCODE_MODEL_SECRET")
    if model_secret:
        pod["containers"][0]["envFrom"] = [{"secretRef": {"name": model_secret}}]
    if placement:
        pod["nodeSelector"] = {"kubernetes.io/hostname": placement}
    if MODE == "checkpoint":
        # VM snapshots restore the main process; keep seed and startup in that container.
        pod.pop("initContainers")
        pod["containers"][0]["workingDir"] = "/workspace"
        pod["containers"][0]["command"] = [
            "/bin/sh", "-ec", (HERE / "seed.sh").read_text() +
            "\ncd /workspace/repo\nexec opencode serve --hostname 0.0.0.0 --port 4096",
        ]
        standalone = ns_object("v1", "Pod", f"opencode-{name}", spec=pod)
        standalone["metadata"]["labels"] = labels
        resources.append(standalone)
    else:
        resources.append(deployment(f"opencode-{name}", labels, pod, recreate=True))
    return resources


def shared_resources():
    data = {name: (HERE / name).read_text() for name in ("sum.sh", "sum.test.sh", "smoke-model.mjs")}
    data["opencode.json"] = CONFIG.read_text()
    resources = [ns_object("v1", "ConfigMap", "opencode-example", data=data)]
    if os.getenv("OPENCODE_USE_FIXTURE", "1") == "1":
        labels = {"app": "smoke-model"}
        resources.extend([
            service("smoke-model", labels, [port("http", 8080)]),
            deployment("smoke-model", labels, {"automountServiceAccountToken": False,
                "volumes": [{"name": "demo", "configMap": {"name": "opencode-example"}}],
                "containers": [{"name": "model", "image": FIXTURE,
                    "command": ["node", "/opt/demo/smoke-model.mjs"],
                    "volumeMounts": [{"name": "demo", "mountPath": "/opt/demo", "readOnly": True}],
                    "securityContext": SECURITY, "readinessProbe": {"httpGet": {"path": "/health", "port": 8080}}}]}),
        ])
    if MODE == "ha":
        labels = {"app": "opencode-entry"}
        resources.extend([
            ns_object("v1", "ConfigMap", "opencode-edge", data={"Caddyfile": (HERE / "Caddyfile").read_text()}),
            service("opencode-entry", labels, [port("workspace-a", 8081), port("workspace-b", 8082)]),
            deployment("opencode-entry", labels, {"automountServiceAccountToken": False,
                "topologySpreadConstraints": [{"maxSkew": 1, "topologyKey": "kubernetes.io/hostname",
                    "whenUnsatisfiable": "DoNotSchedule", "labelSelector": {"matchLabels": labels}}],
                "volumes": [{"name": "config", "configMap": {"name": "opencode-edge"}}],
                "containers": [{"name": "caddy", "image": EDGE, "ports": [{"containerPort": 8081}, {"containerPort": 8082}],
                    "readinessProbe": {"httpGet": {"path": "/edge-health", "port": 8081}},
                    "volumeMounts": [{"name": "config", "mountPath": "/etc/caddy", "readOnly": True}]}]}, replicas=2),
        ])
    return resources


def main():
    os.umask(0o077)
    PASSWORDS.mkdir(parents=True, exist_ok=True)
    ns_data = json.dumps(ns_object("v1", "Namespace", NAMESPACE)).encode()
    kubectl("apply", "-f", "-", input_=ns_data)
    resources = shared_resources()
    for name in (("a", "b") if MODE == "ha" else ("pause",)):
        resources.extend(workspace_resources(name))
    kubectl("apply", "-f", "-", input_=json.dumps({"apiVersion": "v1", "kind": "List", "items": resources}).encode())
    print(f"Password files are under {PASSWORDS}", flush=True)


if __name__ == "__main__":
    main()
