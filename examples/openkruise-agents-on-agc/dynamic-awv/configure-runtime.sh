#!/usr/bin/env bash
set -euo pipefail
k=(kubectl --context "${KUBE_CONTEXT:?Set KUBE_CONTEXT}" -n "${AWV_NAMESPACE:-agc-openkruise-dynamic-awv}")
# The stock hook logs to PID 1. A shared Cube PID namespace has its own PID 1,
# so write envd's log to a location owned by the workload container instead.
"${k[@]}" get cm sandbox-injection-config -o json | jq -c '
    .data["agent-runtime"] | fromjson |
    .mainContainer.lifecycle.postStart.exec.command = [
      "bash", "-ec",
      "sed s@/proc/1/fd/1@/tmp/awv-envd.log@g /mnt/envd/envd-run.sh >/tmp/awv-envd-run.sh; bash /tmp/awv-envd-run.sh"
    ] | {data:{"agent-runtime":tojson}}' |
    "${k[@]}" patch cm sandbox-injection-config --type=merge --patch-file /dev/stdin
