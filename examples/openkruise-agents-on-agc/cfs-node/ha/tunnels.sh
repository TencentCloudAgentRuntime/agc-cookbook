set -euo pipefail
S=${CFS_STATE:?}
k(){ kubectl --context "${KUBE_CONTEXT:?}" -n "${AWV_NAMESPACE:?}" "$@"; }
pids=()
trap 'for pid in "${pids[@]}";do kill "$pid" 2>/dev/null || true;done' EXIT
k get pods -l app=cfs-direct-manager -o json|jq -r '.items|sort_by(.metadata.name)[]|select([.status.conditions[]?|select(.type=="Ready" and .status=="True")]|length==1)|.metadata.name' >"$S/live"
test "$(wc -l <"$S/live")" -eq 2
for pair in "pod/$(head -1 "$S/live"):42980:8080" "pod/$(tail -1 "$S/live"):42981:8080" svc/sandbox-gateway:42988:7788;do
 ports=${pair#*:}
 kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE" port-forward --address 127.0.0.1 "${pair%%:*}" "$ports" >"$S/pf-${ports%%:*}.log" 2>&1 &
 pids+=("$!")
done
for i in {1..50};do
 if test "$(grep -l 'Forwarding from' "$S"/pf-*.log|wc -l)" -eq 3;then break;fi
 sleep 1
done
test "$(grep -l 'Forwarding from' "$S"/pf-*.log|wc -l)" -eq 3
for pid in "${pids[@]}"; do kill -0 "$pid"; done
touch "$S/ready-$1"
while ! test -e "$S/stop-$1"; do sleep 2; done
