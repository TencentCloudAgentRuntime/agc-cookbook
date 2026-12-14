#!/usr/bin/env bash
# Run only after confirming release for all claims made during this installation.
cd "$(dirname "$0")"
source env.sh
test "${CONFIRM_ALL_RELEASED:-}" = yes
test -s .lab/target
test "$(cat .lab/target)" = "$(k get namespace "$NAMESPACE" -o jsonpath='{.metadata.uid}')"
k get sandbox -o json | jq -e '[.items[]| select(.metadata.name|startswith("workspace-pool-")) |
  select(.metadata.labels["agents.kruise.io/sandbox-claimed"]!="false")]|length==0'
k get pod -l placement=cfs-workload -o json | jq -e 'all(.items[];
  .metadata.labels["agents.kruise.io/sandbox-claimed"]=="false" or .metadata.labels["agents.kruise.io/sandbox-claimed"]==null)'
if test -e .lab/proof-a; then
  k get lease -l app=cfs-direct-manager -o json | jq -e '(.items|length)==2 and all(.items[]; .metadata.annotations.phase=="free")'
fi
k delete -f .lab/manager.json --timeout=120s
k delete -f .lab/pool.json --cascade=foreground --timeout=120s
k delete -f .lab/ds.json -f .lab/reader.json --timeout=120s
k delete secret cfs-direct-guest cfs-direct-node
k delete configmap cfs-direct-worker
for chunk in .lab/chunk??; do k delete configmap "cfs-direct-${chunk##*/}"; done
bash runtime.sh restore
mv .lab/target .lab/released
