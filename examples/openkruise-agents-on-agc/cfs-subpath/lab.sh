#!/usr/bin/env bash
# Disposable test filesystem only. Run this script from the example root.
set -euo pipefail
unset PYTHONOPTIMIZE
umask 077
: "${CFS_SERVER:?Use the private IP of an empty test CFS NFS export}"
: "${AWV_NODE:?Source node name}" "${AWV_TARGET_NODE:?Second node name}"
export AWV_NAMESPACE="${NAMESPACE:?Set NAMESPACE}" KUBE_CONTEXT="${KUBE_CONTEXT:?Set KUBE_CONTEXT}"
test "$KUBE_CONTEXT" = "$(kubectl config current-context)"
export PYTHONPATH="$PWD/dynamic-awv"
state="$(cd "${DEMO_STATE:?Set DEMO_STATE}" && pwd)"
export CFS_STATE="$state/cfs"
mkdir "$CFS_STATE"
cp "$state/admin-key" "$CFS_STATE/admin-key"
export AWV_KEYS="$CFS_STATE/keys.json" AWV_OWNERS="$CFS_STATE/owners.json"
export E2B_UPSTREAM=http://127.0.0.1:39280 AWV_API=http://127.0.0.1:39281 AWV_DATA=http://127.0.0.1:39788
k=(kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE")
if [ ! -x "$state/venv/bin/python" ]; then uv venv --python 3.12 "$state/venv"; fi
py="$state/venv/bin/python"
uv pip install --system-certs --python "$py" -r requirements-sdk.txt
bash dynamic-awv/configure-runtime.sh
"${k[@]}" apply -f dynamic-awv/manager-network-policy.yaml
"$py" cfs-subpath/manifests.py seed | "${k[@]}" create -f -
"${k[@]}" wait --for=condition=Ready pod/cfs-seed --timeout=150s
"${k[@]}" logs cfs-seed | grep seeded
"${k[@]}" delete pod cfs-seed --wait
"$py" cfs-subpath/manifests.py pool | "${k[@]}" create -f -
"${k[@]}" wait --for=condition=Ready pod/cfs-broker-0 pod/cfs-broker-1 --timeout=150s
pids=()
trap 'for pid in "${pids[@]:-}"; do kill "$pid" 2>/dev/null || true; done' EXIT
for svc in sandbox-manager:39280:8080 sandbox-gateway:39788:7788; do
  file="$CFS_STATE/${svc%%:*}.log"
  "${k[@]}" port-forward --address 127.0.0.1 "svc/${svc%%:*}" "${svc#*:}" >"$file" 2>&1 &
  pid=$!
  pids+=("$pid")
  for i in {1..40}; do
    kill -0 "$pid" || { cat "$file"; exit 1; }
    grep -q Forwarding "$file" && break
    sleep 1
  done
  grep -q Forwarding "$file"
done
"$py" dynamic-awv/create_validation_keys.py "$CFS_STATE" cfs
"$py" -u cfs-subpath/adapter.py > "$CFS_STATE/adapter.jsonl" 2>&1 &
adapter=$!
pids+=("$adapter")
sleep 1
kill -0 "$adapter"
"$py" cfs-subpath/verify.py | tee "$CFS_STATE/sdk.jsonl"
test "$(cat "$CFS_STATE/leases.json")" = '{}'
"${k[@]}" delete sandboxset workspace-pool --cascade=foreground --wait
for pod in cfs-broker-0 cfs-broker-1; do
  "${k[@]}" exec "$pod" -- sh -ec '
    if grep -q " /slots/" /proc/self/mountinfo; then exit 1; fi
    for d in /slots/????????-????-????-????-????????????; do
      if [ -d "$d" ]; then rmdir "$d"; fi
    done'
  "${k[@]}" delete pod "$pod" --wait
done
"$py" cfs-subpath/manifests.py readback | "${k[@]}" create -f -
"${k[@]}" wait --for=condition=Ready pod/cfs-readback --timeout=150s
for a in a b; do
  "${k[@]}" exec cfs-readback -- cat "/workspace/agent-$a/$a-write" > "$CFS_STATE/$a-write"
  "${k[@]}" exec cfs-readback -- cat "/workspace/agent-$a/concurrent" > "$CFS_STATE/$a-concurrent"
done
"${k[@]}" exec cfs-readback -- cat /workspace/agent-b/b-progress > "$CFS_STATE/b-progress"
"${k[@]}" exec cfs-readback -- sh -ec 'test ! -e /workspace/agent-b/a-write; test ! -e /workspace/agent-a/b-write'
"$py" cfs-subpath/audit.py
"${k[@]}" delete pod cfs-readback --wait
