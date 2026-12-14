#!/usr/bin/env bash
# Build only. The operator owns the image, RBAC and Controller rollout.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${CFS_STATE:?}" "${NAMESPACE:?}"
[[ "$NAMESPACE" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ && ${#NAMESPACE} -le 63 ]]
test "$NAMESPACE" != default
upstream=a1e0811323b71fd9a54efe26b0f4baf19106c84e
src=${AGENTS_SRC:-"$CFS_STATE/upstream"}
if test ! -d "$src"; then
  git clone --depth 1 -b v0.6.0 https://github.com/openkruise/agents.git "$src"
fi
test "$(git -C "$src" rev-parse HEAD)" = "$upstream"
work=$(mktemp -d "$CFS_STATE/controller.XXXXXXXX")
git -C "$src" archive "$upstream" | tar -xf - -C "$work"
sed "s/REPLACE_AGC_NAMESPACE/$NAMESPACE/g" vm/controller.patch > "$CFS_STATE/local-controller.patch"
cd "$work"
git init -q
git apply --check "$CFS_STATE/local-controller.patch"
git apply "$CFS_STATE/local-controller.patch"
go test -mod=readonly ./pkg/controller/sandbox ./pkg/controller/sandbox/core -run '^Test(AGCVM|CubeImageGuard)'
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -mod=readonly -trimpath -ldflags='-s -w' \
  -o "$CFS_STATE/controller" ./cmd/agent-sandbox-controller
shasum -a 256 "$CFS_STATE/controller"
