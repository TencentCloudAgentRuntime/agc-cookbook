set -euo pipefail
S=${CFS_STATE:?}
W=$(cd "$(dirname "$0")" && pwd)
k(){ kubectl --context "${KUBE_CONTEXT:?}" -n "${AWV_NAMESPACE:?}" "$@"; }
"$PY" "$W/check.py" start |tee "$S/start.jsonl"
first=$(head -1 "$S/live")
second=$(tail -1 "$S/live")
test "$first" != "$second"
for pod in "$first" "$second"; do
 k get po "$pod" -o json |jq -e '.metadata.labels.app=="cfs-direct-manager" and .status.containerStatuses[0].ready'
done
k get lease cfs-direct-agent-a -o json | jq -e --arg pod "$first" '.spec.holderIdentity==$pod and .metadata.annotations.phase=="active"'
k logs "$first" -c controller|jq -Rr 'fromjson?|.msg|select(startswith("CFS "))' >"$S/first.log"
test "${CONFIRM_MANAGER_FAILOVER:-}" = yes
k delete pod "$first" --wait --timeout=100s
"$PY" "$W/check.py" resume |tee "$S/resume.jsonl"
STAGE_COUNT=1 bash "$W/stage.sh"
"$PY" "$W/check.py" expire |tee "$S/expire.jsonl"
