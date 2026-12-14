# source from the cfs-node directory on the trusted admin host
set -euo pipefail
umask 077
: "${KUBE_CONTEXT:?}" "${NAMESPACE:?}" "${CFS_NODE:?}" "${CFS_TARGET_NODE:?}" "${CFS_SERVER:?}"
test "$CFS_NODE" != "$CFS_TARGET_NODE"
test -z "${PYTHONOPTIMIZE:-}"
export CFS_STATE="$PWD/.lab" PYTHONPATH="$PWD/../dynamic-awv"
mkdir -p "$CFS_STATE"
export AWV_NODE="$CFS_NODE" AWV_TARGET_NODE="$CFS_TARGET_NODE" AWV_NAMESPACE="$NAMESPACE"
# No AWV volumes or Manager key provisioning. Reuse the shared helper module.
export AWV_OWNERS="$CFS_STATE/owners.json"
echo '{}' > "$AWV_OWNERS"
export E2B_UPSTREAM=http://127.0.0.1:41980 E2B_SANDBOX_URL=http://127.0.0.1:41988
export NO_PROXY="127.0.0.1,localhost,${NO_PROXY:-}"
k() { kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" "$@"; }
