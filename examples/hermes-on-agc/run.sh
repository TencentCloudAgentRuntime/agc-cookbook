#!/usr/bin/env bash
set -euo pipefail
: "${HERMES_NAMESPACE:?Set HERMES_NAMESPACE to the test namespace.}"
: "${HERMES_KEY_FILE:?Set HERMES_KEY_FILE to the private API key file.}"
test -s "$HERMES_KEY_FILE"
ns="$HERMES_NAMESPACE"
scope=(kubectl -n "$ns" --request-timeout=20s)

work=$(mktemp -d)
kubectl -n "$ns" port-forward --address=127.0.0.1 deployment/hermes-a :8642 > "$work/forward.log" 2>&1 &
forward_pid=$!
cleanup() {
  kill "$forward_pid" 2>/dev/null || true
  wait "$forward_pid" 2>/dev/null || true
  rm -f "$work/forward.log" "$work/task.log" "$work/summary.csv"
  rmdir "$work"
}
trap cleanup EXIT

port=""
for ((i=0; i<30; i++)); do
  port=$(sed -n 's/^Forwarding from 127\.0\.0\.1:\([0-9][0-9]*\) -> 8642$/\1/p' "$work/forward.log")
  if [[ -n "$port" ]]; then break; fi
  if ! kill -0 "$forward_pid" 2>/dev/null; then break; fi
  sleep 1
done
if [[ -z "$port" ]]; then
  cat "$work/forward.log" >&2
  exit 1
fi
url="http://127.0.0.1:$port"
curl -fsS --max-time 8 "$url/health"
printf '\n'
"${scope[@]}" exec -i deployment/hermes-a -c hermes -- /bin/sh -ec \
  'cat > /workspace/orders.csv; chown 10000:10000 /workspace/orders.csv' < orders.csv
python3 task.py total --url "$url" --key "$HERMES_KEY_FILE" | tee "$work/task.log"
python3 -c 'import json, sys; result = json.loads(sys.stdin.read()); expected = "Paid total 50."; sys.exit(0 if expected in result.get("output", "") else "Unexpected Hermes API result")' < <(tail -n 1 "$work/task.log")
"${scope[@]}" exec deployment/hermes-a -c hermes -- cat /workspace/summary.csv | tee "$work/summary.csv"
printf 'status,amount\npaid,50\n' | cmp - "$work/summary.csv"
