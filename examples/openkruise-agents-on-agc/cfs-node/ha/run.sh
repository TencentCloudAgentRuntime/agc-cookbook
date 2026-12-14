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
"$PY" ha/check.py race | tee .lab/race.jsonl
if test "${CONFIRM_MANAGER_FAILOVER:-}" = yes; then
  bash ha/failover.sh
else
  "$PY" ha/check.py expire | tee .lab/expire.jsonl
fi
k get lease -l app=cfs-direct-manager -o json | jq -e '(.items | length)==2 and all(.items[]; .metadata.annotations.phase=="free")'
