#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
k get cm sandbox-injection-config -o json |jq -e --slurpfile want .build/cfs-csi.json '(.data.csi|fromjson)==$want[0]'
k create --dry-run=server -f .build/pool.json
k create -f .build/pool.json
k wait sandboxset cfs-pool --for=jsonpath='{.status.availableReplicas}'=2 --timeout=180s
k get pods -l app.kubernetes.io/name=cfs-pool -o wide
k get pods -l app.kubernetes.io/name=cfs-pool -o json | jq -e '(.items|length)==2 and ([.items[].spec.nodeName]|unique|length)==2 and all(.items[];any(.status.initContainerStatuses[]; .name=="cfs-node" and .ready==true))'
