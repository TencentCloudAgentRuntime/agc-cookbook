import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from secrets import token_hex
from urllib.request import urlopen

import yaml

namespace = sys.argv[1]
node = os.getenv("OPENCLAW_NODE_HOSTNAME", "")
root = Path(__file__).resolve().parent
openclaw_image = os.getenv(
    "OPENCLAW_IMAGE",
    "docker.io/openclaw/openclaw:2026.12.2@sha256:637028e73da513f64b779efe8c40911f9e050e14ba28c88601d6f34dce20c15b",
)
fixture_image = "docker.io/library/node:24.16.0-bookworm-slim@sha256:2c87ef9bd3c6a3bd4b472b4bec2ce9d16354b0c574f736c476489d09f560a203"
labels = {"app.kubernetes.io/part-of": "openclaw-agc-verify"}
local_port = int(os.getenv("OPENCLAW_LOCAL_PORT", "19271"))
lifecycle = os.getenv("OPENCLAW_LIFECYCLE", "deployment")
if lifecycle not in {"deployment", "checkpoint"}:
    raise SystemExit("OPENCLAW_LIFECYCLE must be deployment or checkpoint.")
checkpoint = lifecycle == "checkpoint"
checkpoint_storage = os.getenv("OPENCLAW_CHECKPOINT_STORAGE", "rootfs")
if checkpoint_storage not in {"rootfs", "awv"} or (
    not checkpoint and checkpoint_storage != "rootfs"
):
    raise SystemExit(
        "Set OPENCLAW_CHECKPOINT_STORAGE=awv with OPENCLAW_LIFECYCLE=checkpoint."
    )
checkpoint_awv = checkpoint_storage == "awv"
workspace = (
    "/workspace" if not checkpoint or checkpoint_awv else "/tmp/openclaw-workspace"
)
lifecycle_label = "agc.cloud.tencent.com/openclaw-lifecycle"


def item(kind, name, api="v1", **spec):
    return {
        "apiVersion": api,
        "kind": kind,
        "metadata": {"name": name, "namespace": namespace, "labels": labels},
        **spec,
    }


def pvc(name, storage, mode, size):
    return item(
        "PersistentVolumeClaim",
        name,
        spec={
            "storageClassName": storage,
            "accessModes": [mode],
            "resources": {"requests": {"storage": size}},
        },
    )


if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", namespace):
    raise SystemExit("Use a Kubernetes namespace name.")


def get_instance(kind, name, namespace=None):
    scope = ["-n", namespace] if namespace else []
    response = subprocess.check_output(
        ["kubectl", *scope, "get", kind, name, "--ignore-not-found", "-o", "json"],
        text=True,
    )
    return json.loads(response) if response else None


existing = get_instance("namespace", namespace)
if existing and any(
    existing["metadata"].get("labels", {}).get(key) != value
    for key, value in labels.items()
):
    raise SystemExit("Choose a namespace owned by this example or an unused namespace.")

if existing and (
    checkpoint or existing["metadata"]["labels"].get(lifecycle_label) == "checkpoint"
):
    raise SystemExit("Choose a new namespace for the checkpoint example.")

if checkpoint:
    resources = subprocess.check_output(
        ["kubectl", "api-resources", "--api-group=agc.cloud.tencent.com", "-o", "name"],
        text=True,
    ).splitlines()
    if not {
        "podsnapshots.agc.cloud.tencent.com",
        "podrestores.agc.cloud.tencent.com",
    }.issubset(resources):
        raise SystemExit(
            "Select an AGC cluster with the PodSnapshot and PodRestore APIs."
        )

objects = [
    {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {
            "name": namespace,
            "labels": {**labels, lifecycle_label: lifecycle} if checkpoint else labels,
        },
    }
]
old_secret = get_instance("secret", "openclaw-secrets", namespace) if existing else None
if not old_secret:
    objects.append(
        item(
            "Secret",
            "openclaw-secrets",
            type="Opaque",
            stringData={"OPENCLAW_GATEWAY_TOKEN": token_hex(32)},
        )
    )
if not checkpoint:
    objects.append(
        pvc(
            "openclaw-home-pvc",
            os.environ["CBS_STORAGE_CLASS"],
            "ReadWriteOnce",
            "10Gi",
        )
    )
if not checkpoint or checkpoint_awv:
    objects.append(
        pvc(
            "workspace",
            os.getenv("AWV_STORAGE_CLASS", "awv-btrfs"),
            "ReadWriteOncePod",
            "10Gi",
        )
    )

config = {
    "gateway": {
        "mode": "local",
        "bind": "lan",
        "port": 18789,
        "auth": {"mode": "token"},
        "controlUi": {
            "enabled": True,
            "allowedOrigins": [f"http://127.0.0.1:{local_port}"],
        },
    },
    "agents": {
        "defaults": {
            "workspace": workspace,
            "model": {"primary": "agc-fixture/agc-smoke"},
            "sandbox": {"mode": "off"},
        }
    },
    "tools": {
        "codeMode": False,
        "allow": ["exec"],
        "exec": {"host": "gateway", "security": "full", "ask": "off"},
        "elevated": {"enabled": False},
    },
    "models": {
        "mode": "replace",
        "providers": {
            "agc-fixture": {
                "baseUrl": f"http://openclaw-fixture.{namespace}.svc.cluster.local:8080/v1",
                "api": "openai-completions",
                "apiKey": "fixture-only",
                "models": [
                    {
                        "id": "agc-smoke",
                        "name": "Deterministic AGC test",
                        "input": ["text"],
                        "reasoning": False,
                        "contextWindow": 32768,
                        "maxTokens": 2048,
                        "cost": {
                            "input": 0,
                            "output": 0,
                            "cacheRead": 0,
                            "cacheWrite": 0,
                        },
                    }
                ],
            }
        },
    },
    "cron": {"enabled": False},
}
files = {
    "openclaw.json": json.dumps(config),
    "AGENTS.md": "# AGC fixture\nUse the exec tool for the requested local test and report its actual output.\n",
    "sum.cjs": "exports.sum = (a, b) => a - b;\n",
    "sum.test.cjs": "const test = require('node:test');\nconst assert = require('node:assert/strict');\nconst {sum}=require('./sum.cjs');\ntest('adds numbers',()=>assert.equal(sum(19,23),42));\n",
}
objects += [
    item("ConfigMap", "openclaw-config", data=files),
    item(
        "ConfigMap",
        "openclaw-fixture",
        data={"smoke-model.mjs": (root / "smoke-model.mjs").read_text()},
    ),
]
fixture_labels = {"app": "openclaw-fixture"}
objects += [
    item(
        "Service",
        "openclaw-fixture",
        spec={"selector": fixture_labels, "ports": [{"port": 8080}]},
    ),
    item(
        "Deployment",
        "openclaw-fixture",
        "apps/v1",
        spec={
            "selector": {"matchLabels": fixture_labels},
            "template": {
                "metadata": {"labels": fixture_labels},
                "spec": {
                    "automountServiceAccountToken": False,
                    "containers": [
                        {
                            "name": "model",
                            "image": fixture_image,
                            "command": ["node", "/fixture/smoke-model.mjs"],
                            "ports": [{"containerPort": 8080}],
                            "readinessProbe": {
                                "httpGet": {"path": "/health", "port": 8080}
                            },
                            "resources": {
                                "requests": {"cpu": "30m", "memory": "48Mi"},
                                "limits": {"cpu": "250m", "memory": "128Mi"},
                            },
                            "volumeMounts": [
                                {
                                    "name": "fixture",
                                    "mountPath": "/fixture",
                                    "readOnly": True,
                                }
                            ],
                        }
                    ],
                    "volumes": [
                        {"name": "fixture", "configMap": {"name": "openclaw-fixture"}}
                    ],
                },
            },
        },
    ),
]
if checkpoint:
    fixture = objects[-1]["spec"]["template"]["spec"]["containers"][0]
    fixture["env"] = [{"name": "OPENCLAW_WORKSPACE", "value": workspace}]

url = "https://raw.githubusercontent.com/openclaw/openclaw/v2026.12.2/scripts/k8s/manifests/deployment.yaml"
with urlopen(url, timeout=30) as response:
    upstream = response.read()
if (
    hashlib.sha256(upstream).hexdigest()
    != "bf1a996605e2da9ab585572b08427c8c154b3b1172ca45fe7c37c555e07d8408"
):
    raise SystemExit(
        "The upstream v2026.12.2 manifest does not match the verified file."
    )
dep = yaml.safe_load(upstream)
dep["metadata"]["namespace"] = namespace
pod = dep["spec"]["template"]["spec"]
pod["runtimeClassName"] = "cube"
pod["nodeSelector"] = {"agc.cloud.tencent.com/cube-ready": "true"}
if node:
    pod["nodeSelector"]["kubernetes.io/hostname"] = node
gateway = pod["containers"][0]
gateway["image"] = openclaw_image
gateway["resources"]["limits"]["memory"] = "3Gi"
if checkpoint:
    # Pause removes the source Pod. A standalone workload avoids a replacement
    # from the Deployment controller while the snapshot is being taken.
    state = "/tmp/openclaw-workspace/.openclaw-state"
    pod.pop("initContainers")
    pod["volumes"] = [volume for volume in pod["volumes"] if volume["name"] == "config"]
    gateway["volumeMounts"] = [
        {"name": "config", "mountPath": "/config", "readOnly": True},
    ]
    if checkpoint_awv:
        pod["volumes"].append(
            {"name": "workspace", "persistentVolumeClaim": {"claimName": "workspace"}}
        )
        gateway["volumeMounts"].append({"name": "workspace", "mountPath": workspace})
    gateway["securityContext"]["readOnlyRootFilesystem"] = False
    gateway.pop("livenessProbe", None)
    gateway["env"] = [
        env
        for env in gateway["env"]
        if env["name"] not in {"OPENCLAW_CONFIG_DIR", "XDG_CACHE_HOME"}
    ]
    gateway["env"].extend(
        [
            {"name": "OPENCLAW_WORKSPACE", "value": workspace},
            {"name": "OPENCLAW_STATE_DIR", "value": state},
            {"name": "OPENCLAW_CONFIG_PATH", "value": f"{state}/openclaw.json"},
            {"name": "XDG_CACHE_HOME", "value": f"{state}/.cache"},
        ]
    )
    gateway["command"] = [
        "sh",
        "-ec",
        """umask 077
mkdir -p "$OPENCLAW_STATE_DIR"
for file in sum.cjs sum.test.cjs AGENTS.md; do
  test -e "$OPENCLAW_WORKSPACE/$file" || cp "/config/$file" "$OPENCLAW_WORKSPACE/$file"
done
test -e "$OPENCLAW_CONFIG_PATH" || cp /config/openclaw.json "$OPENCLAW_CONFIG_PATH"
exec node /app/dist/index.js gateway run
""",
    ]
else:
    pod["volumes"].append(
        {"name": "workspace", "persistentVolumeClaim": {"claimName": "workspace"}}
    )
    for c in pod["initContainers"] + pod["containers"]:
        c["volumeMounts"].append({"name": "workspace", "mountPath": "/workspace"})
    init = pod["initContainers"][0]
    cmd = init["command"][-1]
    cmd = cmd.replace("/home/node/.openclaw/workspace", "/workspace")
    cmd = cmd.replace(
        "/home/node/.openclaw/openclaw.json", "/home/node/.openclaw/state/openclaw.json"
    )
    cmd = cmd.replace(
        "set -eu", "set -eu\numask 077\nmkdir -p /home/node/.openclaw/state"
    )
    cmd += (
        "\numask 077\n"
        "for file in sum.cjs sum.test.cjs; do\n"
        '  [ -e "/workspace/$file" ] || cp "/config/$file" "/workspace/$file"\n'
        "done\n"
    )
    init["command"][-1] = cmd
    init["image"] = (
        "docker.io/library/busybox:1.38@sha256:f97baa533a26513c453a362be331a43eb60214302f449c16571b23cea141dce4"
    )
    next(m for m in gateway["volumeMounts"] if m["name"] == "openclaw-home")[
        "subPath"
    ] = "state"
pod["terminationGracePeriodSeconds"] = 90
if os.getenv("REGISTRY_AUTH_FILE"):
    data = base64.b64encode(
        Path(os.environ["REGISTRY_AUTH_FILE"]).read_bytes()
    ).decode()
    objects.append(
        item(
            "Secret",
            "openclaw-registry",
            type="kubernetes.io/dockerconfigjson",
            data={".dockerconfigjson": data},
        )
    )
    pod["imagePullSecrets"] = [{"name": "openclaw-registry"}]

objects.append(
    item(
        "Service",
        "openclaw-gateway",
        spec={"selector": {"app": "openclaw"}, "ports": [{"port": 18789}]},
    )
)
relay_labels = {"app": "openclaw-access"}
relay_code = """const net=require('node:net');
net.createServer(client=>{
  const server=net.connect(18789,'openclaw-gateway');
  client.on('error',()=>server.destroy());
  server.on('error',()=>client.destroy());
  client.on('close',()=>server.destroy());
  client.pipe(server).pipe(client);
}).listen(18800,'0.0.0.0');"""
objects.append(
    item(
        "Deployment",
        "openclaw-access",
        "apps/v1",
        spec={
            "selector": {"matchLabels": relay_labels},
            "template": {
                "metadata": {"labels": relay_labels},
                "spec": {
                    "automountServiceAccountToken": False,
                    "containers": [
                        {
                            "name": "relay",
                            "image": fixture_image,
                            "command": ["node", "-e", relay_code],
                            "ports": [{"containerPort": 18800}],
                            "readinessProbe": {"tcpSocket": {"port": 18800}},
                            "resources": {
                                "requests": {"cpu": "20m", "memory": "32Mi"},
                                "limits": {"cpu": "100m", "memory": "96Mi"},
                            },
                        }
                    ],
                },
            },
        },
    )
)
if checkpoint:
    source = item("Pod", "openclaw", spec=pod)
    source["metadata"]["labels"] = {
        **labels,
        **dep["spec"]["template"]["metadata"]["labels"],
    }
    objects.append(source)
else:
    objects.append(dep)
objects.append(
    item(
        "NetworkPolicy",
        "tool-egress",
        "networking.k8s.io/v1",
        spec={
            "podSelector": {"matchLabels": {"app": "openclaw"}},
            "policyTypes": ["Ingress", "Egress"],
            "ingress": [
                {
                    "from": [{"podSelector": {"matchLabels": relay_labels}}],
                    "ports": [{"protocol": "TCP", "port": 18789}],
                }
            ],
            "egress": [
                {
                    "to": [{"podSelector": {"matchLabels": fixture_labels}}],
                    "ports": [{"protocol": "TCP", "port": 8080}],
                },
                {
                    "to": [
                        {
                            "namespaceSelector": {
                                "matchLabels": {
                                    "kubernetes.io/metadata.name": "kube-system"
                                }
                            }
                        }
                    ],
                    "ports": [
                        {"protocol": "UDP", "port": 53},
                        {"protocol": "TCP", "port": 53},
                    ],
                },
            ],
        },
    )
)
manifest = {"apiVersion": "v1", "kind": "List", "items": objects}
subprocess.run(
    ["kubectl", "apply", "-f", "-"], input=json.dumps(manifest), text=True, check=True
)
