#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
test "${CONFIRM_DEDICATED_MANAGER:-}" = yes
k get sandboxset cfs-pool -o json | jq -e --slurpfile pool .build/pool.json \
  '.spec.runtimes == $pool[0].spec.runtimes and .spec.template.spec.runtimeClassName == "cube"'
k get sandbox -o json | jq -e 'all(.items[] | select(.metadata.name | startswith("cfs-pool-")); .metadata.labels["agents.kruise.io/sandbox-claimed"] == "false")'
k patch sandboxset cfs-pool --type=merge -p '{"spec":{"replicas":0}}'
for ((i=0;i<60;i++)); do
  if k get pods -l app.kubernetes.io/name=cfs-pool -o json | jq -e '.items | length==0' >/dev/null &&
     k get sandbox -o json | jq -e 'all(.items[]; .metadata.name | startswith("cfs-pool-") | not)' >/dev/null; then
    echo "cfs-pool drained"
    exit 0
  fi
  sleep 2
done
echo "Timed out waiting for cfs-pool to drain" >&2
exit 1
