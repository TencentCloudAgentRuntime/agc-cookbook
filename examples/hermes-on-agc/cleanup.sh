#!/usr/bin/env bash
set -euo pipefail
: "${HERMES_NAMESPACE:?Set HERMES_NAMESPACE to the test namespace.}"
ns="$HERMES_NAMESPACE"
owner=$(kubectl --request-timeout=15s get namespace "$ns" \
  --ignore-not-found -o 'jsonpath={.metadata.labels.app\.kubernetes\.io/part-of}')
if [[ "$owner" != hermes-agc-validation ]]; then
  echo "Expected a namespace owned by this example." >&2
  exit 1
fi
if [[ -n "$(kubectl -n "$ns" get deployments -o name)" ]]; then
  kubectl -n "$ns" scale deployment --all --replicas=0
fi
kubectl -n "$ns" delete pod --all --wait=true --timeout=120s
kubectl delete namespace "$ns" --wait=true --timeout=150s
if [[ -n "${HERMES_KEY_FILE:-}" ]]; then
  rm -f -- "$HERMES_KEY_FILE"
fi
