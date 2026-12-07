import argparse
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
HERMES = "docker.io/nousresearch/hermes-agent@sha256:1baa7699ef3578af3292b740558f413459adb486b546192367da782877e7d547"
PYTHON = "/opt/hermes/.venv/bin/python"
OWNER = "hermes-agc-validation"

p = argparse.ArgumentParser()
p.add_argument("action", choices=["model", "runtime", "claim"])
p.add_argument("name", nargs="?", default="hermes-a")
p.add_argument("--namespace", required=True)
p.add_argument("--node")
p.add_argument("--image", default=os.getenv("HERMES_IMAGE", HERMES))
p.add_argument("--pull-secret", default=os.getenv("HERMES_PULL_SECRET"))
p.add_argument("--runtime-class", default="cube")
p.add_argument("--storage-class", default="awv-btrfs")
args = p.parse_args()


def object_(kind, name, api="v1", **data):
    return {
        "apiVersion": api,
        "kind": kind,
        "metadata": {
            "name": name,
            "namespace": args.namespace,
            "labels": {"app.kubernetes.io/part-of": OWNER},
        },
        **data,
    }


def deployment(name, spec):
    labels = {"app": name}
    if args.pull_secret:
        spec["imagePullSecrets"] = [{"name": args.pull_secret}]
    return object_(
        "Deployment",
        name,
        "apps/v1",
        spec={
            "replicas": 1,
            "strategy": {"type": "Recreate"},
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {"automountServiceAccountToken": False, **spec},
            },
        },
    )


def mount(name, path, **kwargs):
    return {"name": name, "mountPath": path, **kwargs}


def config(name):
    return {"name": name, "configMap": {"name": name}}


def fixture():
    handler = {
        "name": "model",
        "image": args.image,
        "command": [PYTHON, "/fixture/smoke-model.py"],
        "securityContext": {
            "runAsUser": 10000,
            "runAsNonRoot": True,
            "allowPrivilegeEscalation": False,
        },
        "readinessProbe": {"httpGet": {"path": "/health", "port": 8080}},
        "resources": {
            "requests": {"cpu": "50m", "memory": "64Mi"},
            "limits": {"memory": "256Mi"},
        },
        "volumeMounts": [mount("smoke-model", "/fixture", readOnly=True)],
    }
    return [
        object_(
            "ConfigMap",
            "smoke-model",
            data={"smoke-model.py": (HERE / "smoke-model.py").read_text()},
        ),
        object_(
            "ConfigMap",
            "hermes-config",
            data={"config.yaml": (HERE / "config.yaml").read_text()},
        ),
        object_(
            "Service",
            "smoke-model",
            spec={"selector": {"app": "smoke-model"}, "ports": [{"port": 8080}]},
        ),
        deployment(
            "smoke-model", {"containers": [handler], "volumes": [config("smoke-model")]}
        ),
    ]


def runtime():
    selector = {
        "agc.cloud.tencent.com/cube-ready": "true",
        "kubernetes.io/arch": "amd64",
    }
    if args.node:
        selector["kubernetes.io/hostname"] = args.node
    home = mount("home", "/opt/data")
    init = {
        "name": "initialize",
        "image": args.image,
        "command": ["/bin/sh", "-ec"],
        "args": [
            (
                "if [ ! -f /opt/data/config.yaml ]; then cp /config/config.yaml /opt/data/config.yaml; fi\n"
                "install -d -o 10000 -g 10000 -m 0750 /opt/data/workspace"
            )
        ],
        "volumeMounts": [home, mount("hermes-config", "/config", readOnly=True)],
    }
    probe = {
        "exec": {
            "command": [
                PYTHON,
                "-c",
                "from urllib.request import urlopen; urlopen('http://127.0.0.1:8642/health', timeout=2).close()",
            ]
        },
        "timeoutSeconds": 3,
        "periodSeconds": 5,
    }
    hermes = {
        "name": "hermes",
        "image": args.image,
        "args": ["gateway", "run"],
        "ports": [{"name": "api", "containerPort": 8642}],
        "env": [
            {"name": "API_SERVER_ENABLED", "value": "true"},
            {"name": "API_SERVER_HOST", "value": "0.0.0.0"},
            {"name": "HERMES_WRITE_SAFE_ROOT", "value": "/workspace"},
            {
                "name": "API_SERVER_KEY",
                "valueFrom": {
                    "secretKeyRef": {"name": f"{args.name}-api", "key": "key"}
                },
            },
        ],
        "startupProbe": {**probe, "failureThreshold": 40},
        "readinessProbe": probe,
        "resources": {
            "requests": {"cpu": "500m", "memory": "768Mi"},
            "limits": {"cpu": "2", "memory": "2Gi"},
        },
        "volumeMounts": [home, mount("home", "/workspace", subPath="workspace")],
    }
    return deployment(
        args.name,
        {
            "runtimeClassName": args.runtime_class,
            "nodeSelector": selector,
            "securityContext": {"fsGroup": 10000},
            "initContainers": [init],
            "containers": [hermes],
            "volumes": [
                {"name": "home", "persistentVolumeClaim": {"claimName": args.name}},
                config("hermes-config"),
            ],
        },
    )


def claim():
    return object_(
        "PersistentVolumeClaim",
        args.name,
        spec={
            "accessModes": ["ReadWriteOncePod"],
            "storageClassName": args.storage_class,
            "resources": {"requests": {"storage": "2Gi"}},
        },
    )


if __name__ == "__main__":
    scope = ["kubectl", "--request-timeout=20s"]
    owner = subprocess.check_output(
        [
            *scope,
            "get",
            "ns",
            args.namespace,
            "-o",
            r"jsonpath={.metadata.labels.app\.kubernetes\.io/part-of}",
        ],
        text=True,
    )
    if owner != OWNER:
        raise SystemExit(
            f"Namespace {args.namespace} must have app.kubernetes.io/part-of={OWNER}."
        )
    items = {
        "model": fixture,
        "claim": lambda: [claim()],
        "runtime": lambda: [runtime()],
    }[args.action]()
    subprocess.run(
        [*scope, "apply", "-f", "-"],
        input=json.dumps({"apiVersion": "v1", "kind": "List", "items": items}),
        text=True,
        check=True,
    )
