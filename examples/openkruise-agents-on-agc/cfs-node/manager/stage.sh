set -euo pipefail
S=${CFS_STATE:?}
k(){ kubectl --context "${KUBE_CONTEXT:?}" -n "${AWV_NAMESPACE:?}" "$@"; }
k get po -o wide | grep -E 'cfs-|workspace-pool'
for i in {1..90}; do
 pod=$(k get po -l app=cfs-direct-manager -o json|jq -er '.items[]|select(.status.initContainerStatuses[]?|.name=="stage-binary" and .state.running!=null)|.metadata.name' || true)
 if [[ -n "$pod" ]]; then break; fi
 sleep 2
done
test -n "$pod"
sha=$(shasum -a 256 "$S/manager"|cut -d' ' -f1)
k exec -i "$pod" -c stage-binary -- python -c 'import gzip,sys,pathlib,hashlib; b=gzip.decompress(sys.stdin.buffer.read()); assert hashlib.sha256(b).hexdigest()==sys.argv[1]; p=pathlib.Path("/test/manager.tmp"); p.write_bytes(b); p.chmod(0o555); p.rename("/test/manager")' "$sha" <"$S/manager.gz"
k rollout status deployment/cfs-direct-manager --timeout=120s
