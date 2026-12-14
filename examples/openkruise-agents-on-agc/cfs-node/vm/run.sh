#!/usr/bin/env bash
cd "$(dirname "$0")/.."
source env.sh
test -s .lab/proof-a && test -s .lab/proof-b
test "$(cat .lab/target)" = "$(k get namespace "$NAMESPACE" -o jsonpath='{.metadata.uid}')"
export E2B_API_URL=http://127.0.0.1:42980 E2B_SANDBOX_URL=http://127.0.0.1:42988
export CFS_SECOND=http://127.0.0.1:42981
token="$$-$RANDOM"
bash ha/tunnels.sh "$token" &
child=$!
trap 'touch "$CFS_STATE/stop-$token"; wait "$child" || true' EXIT
for i in {1..65}; do
  kill -0 "$child"
  test ! -e "$CFS_STATE/ready-$token" || break
  sleep 1
done
test -e "$CFS_STATE/ready-$token"
export PYTHONPATH="$PWD/ha:$PYTHONPATH"
jq -e '.items[0].spec.template.spec.volumes[0].persistentVolumeClaim.claimName=="cfs-slot"' .lab/pool.json
k wait sandboxset/workspace-pool --for=jsonpath='{.status.availableReplicas}'=2 --timeout=120s
"$PY" vm/pair.py | tee ".lab/vm-$token.jsonl"
jq -se '
  (map(select(.event=="paused"))[0].ts) as $start |
  (map(select(.event=="restored"))[0].ts) as $end |
  (map(select(.event=="peer_released"))[0]) as $peer |
  ($start != null and $end > $start and $peer.same_container and
   any($peer.completions[]; . > $start and . < $end))
' ".lab/vm-$token.jsonl"
k get lease -l app=cfs-direct-manager -o json | jq -e '(.items | length)==2 and all(.items[]; .metadata.annotations.phase=="free")'
