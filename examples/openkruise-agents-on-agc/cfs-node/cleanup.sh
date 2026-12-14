#!/usr/bin/env bash
cd "$(dirname "$0")"
source env.sh
jq -e 'length == 0' .lab/leases.json
k get sandbox -o json | jq -e '[.items[]|select(.metadata.name|startswith("workspace-pool-")) |
  select(.metadata.labels["agents.kruise.io/sandbox-claimed"]!="false")]|length==0'
k delete -f .lab/pool.json -f .lab/reader.json --timeout=120s
bash runtime.sh restore
