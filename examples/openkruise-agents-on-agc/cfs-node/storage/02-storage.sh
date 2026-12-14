#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
python3 storage.py
k create --dry-run=server -f .build/storage.json
k create -f .build/storage.json
k wait pvc/cfs-shared --for=jsonpath='{.status.phase}'=Bound --timeout=60s
k get pv pv-cfs-workspace
k get pvc cfs-shared
