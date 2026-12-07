#!/usr/bin/env bash
set -euo pipefail
umask 077
: "${HERMES_NAMESPACE:?Set HERMES_NAMESPACE to an unused test namespace.}"
: "${HERMES_KEY_FILE:?Set HERMES_KEY_FILE to a private local file path.}"
scope=(kubectl --request-timeout=20s)
ns="$HERMES_NAMESPACE"
owner=hermes-agc-validation
label='jsonpath={.metadata.labels.app\.kubernetes\.io/part-of}'
if [[ -z "$("${scope[@]}" get namespace "$ns" --ignore-not-found -o name)" ]]; then
  "${scope[@]}" create -f - <<EOF
apiVersion: v1
kind: Namespace
metadata:
  name: $ns
  labels:
    app.kubernetes.io/part-of: $owner
EOF
fi
if [[ "$("${scope[@]}" get namespace "$ns" -o "$label")" != "$owner" ]]; then
  echo "Choose an unused namespace or a namespace owned by this example." >&2
  exit 1
fi

key_dir=$(mktemp -d)
trap 'rm -f "$key_dir/key"; rmdir "$key_dir"' EXIT
if [[ -z "$("${scope[@]}" -n "$ns" get secret hermes-a-api --ignore-not-found -o name)" ]]; then
  python3 -c 'from secrets import token_hex; print(token_hex(24), end="")' > "$key_dir/key"
  "${scope[@]}" -n "$ns" create secret generic hermes-a-api --from-file="key=$key_dir/key"
fi
"${scope[@]}" -n "$ns" get secret hermes-a-api -o 'jsonpath={.data.key}' \
  | python3 -c 'import base64, pathlib, sys; secret = base64.b64decode(sys.stdin.buffer.read(), validate=True); assert len(secret) >= 8; pathlib.Path(sys.argv[1]).write_bytes(secret)' "$key_dir/key"
install -m 600 "$key_dir/key" "$HERMES_KEY_FILE"

python3 deploy.py model --namespace "$ns"
python3 deploy.py claim hermes-a --namespace "$ns"
set -- --namespace "$ns"
if [[ -n "${HERMES_NODE_HOSTNAME:-}" ]]; then
  set -- "$@" --node "$HERMES_NODE_HOSTNAME"
fi
python3 deploy.py runtime hermes-a "$@"
kubectl -n "$ns" rollout status deployment/smoke-model --timeout=240s
kubectl -n "$ns" rollout status deployment/hermes-a --timeout=240s
