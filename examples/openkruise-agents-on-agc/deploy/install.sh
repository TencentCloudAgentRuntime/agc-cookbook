#!/bin/sh
set -eu
umask 077
here="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
namespace="$1"
state="$2"
kubectl get runtimeclass cube
crds="$(kubectl get crd -o name)"
if printf '%s\n' "$crds" | grep -q '\.agents\.kruise\.io$'; then
    printf '%s\n' 'This install needs a cluster without an OpenKruise Agents control plane.' >&2
    exit 1
fi
kubectl create namespace "$namespace"
kubectl label namespace "$namespace" app.kubernetes.io/part-of=openkruise-agents-on-agc
if [ -n "${IMAGE_MIRROR:-}" ]; then
    : "${IMAGE_PULL_CONFIG:?Set IMAGE_PULL_CONFIG to a pull-only Docker config for the mirror.}"
    kubectl -n "$namespace" create secret generic image-mirror --type=kubernetes.io/dockerconfigjson \
        --from-file=".dockerconfigjson=$IMAGE_PULL_CONFIG"
    kubectl -n "$namespace" patch serviceaccount default --type=merge \
        -p '{"imagePullSecrets":[{"name":"image-mirror"}]}'
fi
python3 - "$state/admin-key" <<'PY'
from pathlib import Path
import secrets
import sys

path = Path(sys.argv[1])
if not path.exists():
    path.write_text(secrets.token_urlsafe(32))
PY
set --
if [ -n "${IMAGE_MIRROR:-}" ]; then
    set -- --set-string "agentRuntime.image.repository=$IMAGE_MIRROR/agent-runtime"
fi
if [ -n "${CONTROLLER_OVERRIDES:-}" ]; then set -- "$@" -f "$CONTROLLER_OVERRIDES"; fi
helm install agents-sandbox-controller "$state/charts/agents-sandbox-controller-0.6.0.tgz" \
    -n "$namespace" -f "$here/controller-values.yaml" "$@"
kubectl -n "$namespace" get deployment agents-sandbox-controller -o json | python3 -c '
import json, sys
obj = json.load(sys.stdin)
ns = obj["metadata"]["namespace"]
container, = obj["spec"]["template"]["spec"]["containers"]
args = container["args"] + ["--leader-elect-namespace=" + ns]
env = [
    {"name": "POD_NAMESPACE", "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}},
    {"name": "SANDBOX_CONTROLLER_USERNAME", "value": "system:serviceaccount:" + ns + ":agents-sandbox-controller"},
]
print(json.dumps({"spec": {"template": {"spec": {"containers": [{"name": container["name"], "args": args, "env": env}]}}}}))
' | kubectl -n "$namespace" patch deployment agents-sandbox-controller --type=strategic --patch-file /dev/stdin
kubectl -n "$namespace" rollout status deployment/agents-sandbox-controller --timeout=210s
set --
if [ -n "${IMAGE_MIRROR:-}" ]; then
    set -- --set-string "gateway.image.repository=$IMAGE_MIRROR/sandbox-gateway" \
        --set-string "controller.repository=$IMAGE_MIRROR/sandbox-manager" \
        --set-string 'imagePullSecrets[0].name=image-mirror'
fi
if [ -n "${MANAGER_OVERRIDES:-}" ]; then set -- "$@" -f "$MANAGER_OVERRIDES"; fi
helm install agents-sandbox-manager "$state/charts/agents-sandbox-manager-0.6.0.tgz" -n "$namespace" \
    -f "$here/manager-values.yaml" --set-file "e2b.adminApiKey=$state/admin-key" \
    --post-renderer "$here/clusterip-only.py" --wait --timeout 260s "$@"
kubectl -n "$namespace" get deployments,services,ingresses
