#!/usr/bin/env bash
cd "$(dirname "$0")"
source env.sh
test "${CONFIRM_DEDICATED_MANAGER:-}" = yes
test ! -e .lab/leases.json
for name in pool reader; do
  python3 manifests.py "$name" >".lab/$name.json"
  k create --dry-run=server -f ".lab/$name.json"
done
bash runtime.sh install
k create -f .lab/reader.json
k create -f .lab/pool.json
k wait --for=condition=Ready pod/cfs-operator-0 pod/cfs-operator-1 pod/cfs-node-reader --timeout=120s
bash build.sh
k wait sandboxset/workspace-pool --for=jsonpath='{.status.availableReplicas}'=2 --timeout=150s
k get pods -l placement=cfs-workload -o wide
