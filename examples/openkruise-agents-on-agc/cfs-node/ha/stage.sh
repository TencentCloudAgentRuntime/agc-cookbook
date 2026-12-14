set -euo pipefail
S=${CFS_STATE:?}
k(){ kubectl --context "${KUBE_CONTEXT:?}" -n "${AWV_NAMESPACE:?}" "$@"; }
sha=$(shasum -a 256 "$S/manager"|cut -d' ' -f1)
for i in {1..90};do
 pods=$(k get po -l app=cfs-direct-manager -o json|jq -r '.items[]|select(.metadata.deletionTimestamp==null and (.status.initContainerStatuses[]?|.name=="stage-binary" and .state.running!=null))|.metadata.name')
 if test "$(echo "$pods"|grep -c '^cfs-direct-')" = "${STAGE_COUNT:-2}"; then break;fi
 sleep 2
done
test "$(echo "$pods"|grep -c '^cfs-direct-')" = "${STAGE_COUNT:-2}"
for pod in $pods;do
 k exec -i "$pod" -c stage-binary -- python -c 'import gzip,sys,pathlib,hashlib; b=gzip.decompress(sys.stdin.buffer.read()); assert hashlib.sha256(b).hexdigest()==sys.argv[1]; p=pathlib.Path("/test/manager.tmp"); p.write_bytes(b); p.chmod(0o555); p.rename("/test/manager")' "$sha" <"$S/manager.gz" &
 pids+=("$!")
done
for p in "${pids[@]}"; do wait "$p"; done
k rollout status deployment/cfs-direct-manager --timeout=160s
k get po -l app=cfs-direct-manager -o wide
