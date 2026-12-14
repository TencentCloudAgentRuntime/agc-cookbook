#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
test "${CONFIRM_EMPTY_CFS:-}" = yes || { echo "Dedicated empty CFS required"; exit 1; }
test "${CONFIRM_DEDICATED_MANAGER:-}" = yes || { echo "Dedicated control plane required"; exit 1; }
test -z "${PYTHONOPTIMIZE:-}" || { echo "Unset PYTHONOPTIMIZE"; exit 1; }
test ! -e .build/before.json || { echo "Preserve the existing backup. Use a fresh directory."; exit 1; }
if [[ ! -f .build/cloud-cfs.json ]]; then python3 cloud_cfs.py; fi
source env.sh
python3 - <<'PY2'
import os,ipaddress
host=ipaddress.IPv4Address(os.environ["CFS_SERVER"])
if not any(host in ipaddress.ip_network(net) for net in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):
 raise SystemExit("Expected a private Tencent Cloud CFS mount IPv4")
PY2
k get configmap sandbox-injection-config -o json >.build/incoming.json
jq -e '(.data|has("csi")|not) and (.data["agent-runtime"]|fromjson|any(.volume[];.name=="envd-volume"))' .build/incoming.json
mv .build/incoming.json .build/before.json
jq -r '.data["agent-runtime"]' .build/before.json > .build/runtime.json
for res in pv/pv-cfs-workspace pvc/cfs-shared sandboxset/cfs-pool pod/cfs-lab-seed pod/cfs-lab-readback;do
  test -z "$(k get "$res" --ignore-not-found -o name)" || { echo "Conflict: $res"; exit 1; }
done
k get deploy sandbox-manager -o json |jq -e '.spec.template.spec.containers|length==1 and all(.[0].env[]?;.name!="DYNAMIC_STORAGE_DRIVER_LIST")'
k get runtimeclass cube
for n in "$CFS_NODE" "$CFS_TARGET_NODE";do
 k get nodes -l "kubernetes.io/hostname=$n,agc.cloud.tencent.com/cube-ready=true,kubernetes.io/arch=amd64" -o json|jq -e '.items|length==1'
done
python3 seed.py seed >.build/seed.json
k create --dry-run=server -f .build/seed.json
k create -f .build/seed.json
k wait pod/cfs-lab-seed --for=jsonpath='{.status.phase}'=Succeeded --timeout=100s
k logs cfs-lab-seed | grep -Fx seeded
python3 - <<'PY2'
import json,os
json.dump({k:os.environ[k] for k in ['KUBE_CONTEXT','NAMESPACE','CFS_SERVER','CFS_NODE','CFS_TARGET_NODE','PYIMAGE']},open('.build/settings.json','w'))
PY2
