set -euo pipefail
W=$(cd "$(dirname "$0")" && pwd)
S=${CFS_STATE:?}
k(){ kubectl --context "${KUBE_CONTEXT:?}" -n "${AWV_NAMESPACE:?}" "$@"; }
for mode in ds pool;do
 "$PY" "$B/cfs-node/manifests.py" pool | "$PY" "$W/render.py" "$mode" > "$S/$mode.json"
 k create --dry-run=server -f "$S/$mode.json"
done
"$PY" "$W/render.py" manager > "$S/manager.json"
if test "${CFS_HA:-no}" = yes; then
 "$PY" "$W/../ha/ha_config.py"
fi
k create --dry-run=server -f "$S/manager.json"
"$PY" "$B/cfs-node/manifests.py" reader > "$S/reader.json"
k create --dry-run=server -f "$S/reader.json"
for role in node guest;do
 openssl rand 32 | k create secret generic "cfs-direct-$role" --from-file=key=/dev/stdin
done
worker="$W/worker.py"
if test "${CFS_VM:-no}" = yes; then
  worker="$W/../vm/worker.py"
fi
k create configmap cfs-direct-worker --from-file="worker.py=$worker"
for chunk in "$S"/chunk??; do
 k create configmap "cfs-direct-${chunk##*/}" --from-file="$chunk"
done
k create -f "$S/ds.json"
k create -f "$S/manager.json"
k create -f "$S/reader.json"
k rollout status ds/cfs-direct-node --timeout=150s
k wait pod/cfs-node-reader --for=condition=Ready --timeout=120s
bash "$B/cfs-node/runtime.sh" install
k create -f "$S/pool.json"
