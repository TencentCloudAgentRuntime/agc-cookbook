#!/usr/bin/env bash
set -euo pipefail
umask 077
: "${KUBE_CONTEXT:?}" "${NAMESPACE:?}" "${CFS_FS_ID:?}" "${CFS_VPC_ID:?}" "${TENCENTCLOUD_REGION:?}" "${CFS_NODE:?}" "${CFS_TARGET_NODE:?}"
CFS_SERVER=$(python3 cloud_cfs.py --cached)
export CFS_SERVER
export PYIMAGE="${PYIMAGE:-docker.io/library/python@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d}"
test "$CFS_NODE" != "$CFS_TARGET_NODE"
k(){ kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" "$@"; }
