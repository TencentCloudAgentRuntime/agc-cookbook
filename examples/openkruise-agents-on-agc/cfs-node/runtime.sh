#!/usr/bin/env bash
# Only for the dedicated lab installation. Guard both writes with resourceVersion.
set -euo pipefail
k() { kubectl --context "${KUBE_CONTEXT:?}" -n "${AWV_NAMESPACE:?}" "$@"; }
case "${1:-install}" in
install)
  test ! -e "$CFS_STATE/hook.json" || { echo 'Preserve the previous hook backup' >&2; exit 1; }
  k get cm sandbox-injection-config -o json | jq -ec --arg repo "${CFS_RUNTIME_REPO:-}" '
    .metadata.resourceVersion as $rv |
    .data["agent-runtime"] as $old | $old | fromjson |
    select(.mainContainer.lifecycle.postStart.exec.command == ["bash","/mnt/envd/envd-run.sh"]) |
    if $repo != "" then
      (.csiSidecar[] | select(.name=="agent-runtime") | .image) |=
        (if test("@sha256:[a-f0-9]{64}$") then $repo + "@" + split("@")[1] else error("Pinned runtime digest required") end)
    else . end |
    .mainContainer.lifecycle.postStart.exec.command = [
      "bash","-ec","if test -d /mnt/awv; then sed s@/proc/1/fd/1@/tmp/cfs-envd.log@g /mnt/envd/envd-run.sh >/tmp/cfs-envd-run.sh; bash /tmp/cfs-envd-run.sh; else exec bash /mnt/envd/envd-run.sh; fi"
    ] | {metadata:{resourceVersion:$rv},data:{"agent-runtime":tojson},old:$old}' > "$CFS_STATE/hook.json"
  jq 'del(.old)' "$CFS_STATE/hook.json" | k patch cm sandbox-injection-config --type=merge --patch-file /dev/stdin ;;
restore)
  k get cm sandbox-injection-config -o json | jq -ec --slurpfile h "$CFS_STATE/hook.json" '
    select(.data["agent-runtime"] == $h[0].data["agent-runtime"]) |
    {metadata:{resourceVersion:.metadata.resourceVersion},data:{"agent-runtime":$h[0].old}}' |
    k patch cm sandbox-injection-config --type=merge --patch-file /dev/stdin ;;
*) exit 2 ;;
esac
