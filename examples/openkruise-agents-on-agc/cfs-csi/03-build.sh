#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
bash build.sh
python3 render.py
jq -e '.data.csi|fromjson|.csiSidecar|map(.name)==["install-cfs-cli","cfs-node"]' .build/patch.json
jq -r '.[].configMap.name' .build/parts.json
