#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
test "${CONFIRM_DEDICATED_MANAGER:-}" = yes
k get sandboxset cfs-pool -o json | jq -e '.spec.replicas==0'
k get sandbox -o json | jq -e 'all(.items[]; .metadata.name|startswith("cfs-pool-")|not)'
k get pods -l app.kubernetes.io/name=cfs-pool -o json | jq -e '.items|length==0'
k get deploy sandbox-manager -o json |jq -e 'any(.spec.template.spec.containers[0].env[]; .name=="DYNAMIC_STORAGE_DRIVER_LIST" and .value=="com.tencent.cloud.csi.cfs")'
k get cm sandbox-injection-config -o json >.build/live.json
jq -e --slurpfile b .build/before.json --slurpfile p .build/patch.json '
 ($b[0].data|has("csi")|not) and .metadata.uid==$b[0].metadata.uid and .data==($b[0].data+$p[0].data)' .build/live.json
jq --slurpfile b .build/before.json '{metadata:{resourceVersion:.metadata.resourceVersion},data:{"agent-runtime":$b[0].data["agent-runtime"],csi:null}}' .build/live.json >.build/restore.json
k patch cm sandbox-injection-config --type=merge --patch-file .build/restore.json
k set env deployment/sandbox-manager DYNAMIC_STORAGE_DRIVER_LIST-
k rollout status deployment/sandbox-manager --timeout=180s
k get cm sandbox-injection-config -o json |jq -e --slurpfile b .build/before.json '.data==$b[0].data'
