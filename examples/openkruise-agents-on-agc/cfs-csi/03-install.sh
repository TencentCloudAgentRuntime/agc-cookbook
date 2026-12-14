#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
test "${CONFIRM_DEDICATED_MANAGER:-}" = yes
test "$(k get pv pv-cfs-workspace -o jsonpath='{.spec.csi.volumeAttributes.host}')" = "$CFS_SERVER"
k get cm sandbox-injection-config -o json | jq -e --slurpfile old .build/before.json '.metadata.uid==$old[0].metadata.uid and .data==$old[0].data'
k get deploy sandbox-manager -o json |jq -e '.spec.template.spec.containers|length==1 and all(.[0].env[]?;.name!="DYNAMIC_STORAGE_DRIVER_LIST")'
k patch cm sandbox-injection-config --type=merge --patch-file .build/patch.json --dry-run=server
count=$(jq -e 'length | select(. > 0)' .build/parts.json)
for ((i=0;i<count;i++)); do
  k create -f "$(printf '.build/part-%02d.json' "$i")"
done
k patch cm sandbox-injection-config --type=merge --patch-file .build/patch.json
k set env deployment/sandbox-manager DYNAMIC_STORAGE_DRIVER_LIST=com.tencent.cloud.csi.cfs
k rollout status deployment/sandbox-manager --timeout=180s
k get cm sandbox-injection-config -o json |jq -e --slurpfile want .build/cfs-csi.json '(.data.csi|fromjson)==$want[0]'
k get deploy sandbox-manager -o json | jq -e 'any(.spec.template.spec.containers[0].env[]; .name=="DYNAMIC_STORAGE_DRIVER_LIST" and .value=="com.tencent.cloud.csi.cfs")'
