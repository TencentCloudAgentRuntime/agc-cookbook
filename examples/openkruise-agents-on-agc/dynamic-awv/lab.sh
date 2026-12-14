#!/usr/bin/env bash
# Run from the example root. Only for a dedicated, disposable lab.
set -euo pipefail
unset PYTHONOPTIMIZE
umask 077
export AWV_NAMESPACE="${NAMESPACE:?Set NAMESPACE}" KUBE_CONTEXT="${KUBE_CONTEXT:?Set KUBE_CONTEXT}"
: "${AWV_NODE:?Set AWV_NODE}" "${AWV_TARGET_NODE:?Set AWV_TARGET_NODE}"
test "$AWV_NODE" != "$AWV_TARGET_NODE"
test "$KUBE_CONTEXT" = "$(kubectl config current-context)"
state="${DEMO_STATE:?Set DEMO_STATE}"
mkdir -p "$state"
state="$(cd "$state" && pwd)"
test -s "$state/admin-key"
export AWV_KEYS="$state/keys.json" AWV_API=http://127.0.0.1:38281 AWV_DATA=http://127.0.0.1:37788 E2B_UPSTREAM=http://127.0.0.1:38280
k=(kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE")
pids=()
stop_forwards() {
  for pid in "${pids[@]:-}"; do kill "$pid" 2>/dev/null || true; done
  pids=()
}
trap stop_forwards EXIT
forward() {
  local file="$state/$1.log" pid
  "${k[@]}" port-forward --address 127.0.0.1 "svc/$1" "$2" >"$file" 2>&1 &
  pid=$!
  pids+=("$pid")
  for i in {1..40}; do
    kill -0 "$pid" || { cat "$file"; return 1; }
    grep -q 'Forwarding from' "$file" && return 0
    sleep 1
  done
  return 1
}
ready() {
  local pvc pv
  for pvc in awv-a awv-b; do
    pv=$("${k[@]}" get pvc "$pvc" -o jsonpath='{.spec.volumeName}')
    for i in {1..45}; do
      if "${k[@]}" get pv "$pv" -o json | jq -e '.metadata.annotations |
        .["agent-workspace.tke.cloud.tencent.com/placement-phase"]=="RemoteReady" and
        ((.["agent-workspace.tke.cloud.tencent.com/placement-owner-node"] // "")=="")' >/dev/null; then
        echo "$pvc $pv RemoteReady"
        break
      fi
      if [ "$i" = 45 ]; then return 1; fi
      sleep 2
    done
  done
}
case "${1:-all}" in
all|deploy)
  uv venv --python 3.12 "$state/venv"
  uv pip install --system-certs --python "$state/venv/bin/python" -r requirements-sdk.txt
  (cd dynamic-awv/csi-probe && CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -o "$state/awv-csi" .)
  bin="$state/kubectl-linux-amd64"
  if [ ! -s "$bin" ]; then
    curl -fsSL --retry 3 https://dl.k8s.io/release/v1.34.1/bin/linux/amd64/kubectl -o "$bin"
  fi
  echo "7721f265e18709862655affba5343e85e1980639395d5754473dafaadcaa69e3  $bin" | shasum -a 256 -c -
  python3 dynamic-awv/resources.py seed | "${k[@]}" create -f -
  "${k[@]}" wait --for=condition=Ready pod/seed-a pod/seed-b --timeout=180s
  "${k[@]}" get pod seed-a seed-b -o custom-columns=NAME:.metadata.name,UID:.metadata.uid,NODE:.spec.nodeName
  "${k[@]}" delete pod seed-a seed-b --wait
  ready
  bash dynamic-awv/configure-runtime.sh
  python3 dynamic-awv/resources.py pool | "${k[@]}" create -f -
  "${k[@]}" wait --for=condition=Ready pod/awv-node-source pod/awv-node-target --timeout=180s
  for node in source target; do
    "${k[@]}" exec -i "awv-node-$node" -- sh -ec 'cat >/tmp/awv-csi; chmod 700 /tmp/awv-csi' < "$state/awv-csi"
  done
  forward sandbox-manager 38280:8080
  python3 dynamic-awv/create_validation_keys.py "$state"
  stop_forwards
  python3 dynamic-awv/deploy_gateway.py "$state/owners.json" | "${k[@]}" create -f -
  "${k[@]}" wait --for=jsonpath='{.status.phase}'=Running pod/awv-e2b --timeout=180s
  "${k[@]}" exec -i awv-e2b -- sh -ec 'cat >/tmp/kubectl; chmod 700 /tmp/kubectl' < "$bin"
  "${k[@]}" wait --for=condition=Ready pod/awv-e2b --timeout=120s
  "${k[@]}" apply -f dynamic-awv/manager-network-policy.yaml
  if [ "${1:-all}" = deploy ]; then exit 0; fi
  ;;
verify) ;;
*) exit 2 ;;
esac
forward awv-e2b 38281:8081
forward sandbox-gateway 37788:7788
"$state/venv/bin/python" dynamic-awv/verify.py | tee "$state/sdk.jsonl"
"${k[@]}" logs awv-e2b > "$state/adapter.jsonl"
ready
python3 dynamic-awv/resources.py readback a b | "${k[@]}" create -f -
"${k[@]}" wait --for=condition=Ready pod/readback-a pod/readback-b --timeout=180s
for a in a b; do
  "${k[@]}" exec "readback-$a" -- cat "/workspace/$a-write" > "$state/$a-write"
done
"${k[@]}" exec readback-b -- cat /workspace/b-progress > "$state/b-progress"
"${k[@]}" exec readback-a -- cat /workspace/checkpoint > "$state/checkpoint"
"$state/venv/bin/python" dynamic-awv/audit.py "$state"
"${k[@]}" delete pod readback-a readback-b --wait
ready
