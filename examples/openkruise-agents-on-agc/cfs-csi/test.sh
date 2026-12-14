#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
WAIT_TO_RELEASE=no bash 05-claim.sh
bash 06-readback.sh
