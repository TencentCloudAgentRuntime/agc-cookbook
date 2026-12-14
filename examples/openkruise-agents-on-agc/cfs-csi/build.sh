#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${CFS_SERVER:?private mount IPv4 required}"
python3 -c 'import ipaddress,sys; assert ipaddress.IPv4Address(sys.argv[1]).is_private' "$CFS_SERVER"
mkdir -p .build
src="${CFS_AGENTS_SRC:-$PWD/.build/agents}"
if [[ ! -f "$src/go.mod" ]];then
  git clone --depth=1 -b v0.6.0 https://github.com/openkruise/agents.git "$src"
fi
test "$(git -C "$src" rev-parse HEAD)" = a1e0811323b71fd9a54efe26b0f4baf19106c84e
test -z "$(git -C "$src" status --porcelain)"
here=$PWD
tree=$(mktemp -d "$here/.build/source.XXXXXX")
git -C "$src" archive HEAD |tar -x -C "$tree"
cd "$tree"
python3 - "$here" <<'PY'
import json,sys,pathlib
d=pathlib.Path(sys.argv[1])
json.dump({"Replace":{str(pathlib.Path("pkg/agent-runtime/storage-cli/provider_cfs.go").resolve()):str(d/"provider.go"),str(pathlib.Path("pkg/agent-runtime/storage-cli/bridge_cfs.go").resolve()):str(d/"bridge.go")}},open(d/".build/overlay.json","w"))
PY
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -overlay="$here/.build/overlay.json" -mod=readonly -p 5 -trimpath -ldflags="-s -w -X main.allowedHost=$CFS_SERVER" -o "$here/.build/sandbox-runtime-storage" ./pkg/agent-runtime/storage-cli
