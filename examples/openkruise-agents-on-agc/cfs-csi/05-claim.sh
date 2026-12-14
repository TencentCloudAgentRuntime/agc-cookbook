#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
source env.sh
python3 check-env.py
: "${E2B_API_URL:?}" "${E2B_SANDBOX_URL:?}" "${E2B_API_KEY:?}"
test -z "$(k get pod/cfs-lab-readback --ignore-not-found -o name)"
test "$(k get pv pv-cfs-workspace -o jsonpath='{.spec.csi.volumeAttributes.host}')" = "$CFS_SERVER"
WAIT_TO_RELEASE="${WAIT_TO_RELEASE:-yes}" python3 -u verify.py |tee .build/final.jsonl
