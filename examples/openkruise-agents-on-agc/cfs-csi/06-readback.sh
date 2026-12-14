#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
jq -se 'map(.event)==["warm","mounted","mounted","write","released","B_continues","released","complete"]' .build/final.jsonl
python3 seed.py readback |k create -f -
k wait pod/cfs-lab-readback --for=jsonpath='{.status.phase}'=Succeeded --timeout=100s
k logs cfs-lab-readback |tee .build/readback.log
for a in a b; do
 sha=$(jq -er --arg a "$a" 'select(.event=="write")|.sha256[$a]' .build/final.jsonl)
 grep -F "$sha  /cfs/agent-$a/sdk-concurrent" .build/readback.log
done
grep -Fx continued-ok .build/readback.log
