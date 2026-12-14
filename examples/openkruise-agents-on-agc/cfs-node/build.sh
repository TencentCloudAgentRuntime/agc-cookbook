#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
S=${CFS_STATE:?}
upstream=a1e0811323b71fd9a54efe26b0f4baf19106c84e
if [[ -z "${AGENTS_SRC:-}" ]]; then
  AGENTS_SRC="$S/upstream"
  if [[ ! -d "$AGENTS_SRC/.git" ]]; then
    git clone --depth 1 -b v0.6.0 https://github.com/openkruise/agents.git "$AGENTS_SRC"
  fi
fi
test "$(git -C "$AGENTS_SRC" rev-parse HEAD)" = "$upstream"
work=$(mktemp -d "$S/build.XXXXXXXX")
git -C "$AGENTS_SRC" archive "$upstream" | tar -xf - -C "$work"
patch="$PWD/manager/manager.patch"
ha_patch="$PWD/ha/leases.patch"
export CGO_ENABLED=0 GOOS=linux GOARCH=amd64
(cd "$work"
 git init -q
 git apply --check "$patch"
 git apply "$patch"
 if test "${CFS_HA:-no}" = yes; then
   git apply --check "$ha_patch"
   git apply "$ha_patch"
 fi
 test -s pkg/servers/e2b/agc_cfs.go
 go build -mod=readonly -trimpath -ldflags='-s -w' -o "$S/manager" ./cmd/sandbox-manager)
gzip -1c "$S/manager" > "$S/manager.gz"
(cd probe; go build -mod=readonly -trimpath -ldflags='-s -w' -o "$S/probe" .)
gzip -9c "$S/probe" | split -b 700000 - "$S/chunk"
