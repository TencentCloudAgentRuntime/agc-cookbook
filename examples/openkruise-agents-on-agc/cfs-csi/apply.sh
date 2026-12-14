#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
for step in 01-prepare 02-storage 03-build 03-install 04-pool;do
 bash "$step.sh"
done
