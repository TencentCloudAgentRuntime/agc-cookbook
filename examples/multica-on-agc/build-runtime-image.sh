#!/usr/bin/env bash
set -euo pipefail
umask 022

if [[ $# != 1 ]]; then
  printf 'Usage: %s REGISTRY/NAMESPACE/REPO:TAG\n' "$0" >&2
  exit 2
fi

target_image=$1
example_dir=$(cd -- "$(dirname -- "$0")" && pwd)
build_dir=$(mktemp -d)
trap 'rm -rf -- "$build_dir"' EXIT

multica_release=https://github.com/multica-ai/multica/releases/download/v0.14.0
opencode_release=https://github.com/anomalyco/opencode/releases/download/v1.19.6
node_image=docker.io/library/node@sha256:81ad3f93f122008a146891525948c689cfd8e9ff9f8cb8445cc95991d7a0251c

cd "$build_dir"
curl -fsSL --retry 3 "$multica_release/multica-cli-0.14.0-linux-amd64.tar.gz" -o multica.tar.gz
curl -fsSL --retry 3 "$opencode_release/opencode-linux-x64.tar.gz" -o opencode.tar.gz

if command -v sha256sum >/dev/null; then
  checksum=(sha256sum)
else
  checksum=(shasum -a 256)
fi
"${checksum[@]}" -c - <<'CHECKSUMS'
837440568d0b50220ef60647a8415546893ce6d75e0faede6d3a9be5aee36170  multica.tar.gz
47734e08968b30cc22a0bffb6d9feeed76ad4aa743213a12122040392d09a057  opencode.tar.gz
CHECKSUMS

mkdir -p root/opt/multica root/opt/opencode root/usr/local/bin
tar -xzf multica.tar.gz -C root/opt/multica multica LICENSE NOTICE
tar -xzf opencode.tar.gz -C root/usr/local/bin opencode
curl -fsSL --retry 3 https://raw.githubusercontent.com/anomalyco/opencode/v1.19.6/LICENSE -o root/opt/opencode/LICENSE
ln -s /opt/multica/multica root/usr/local/bin/multica
cp "$example_dir/start-runtime.sh" root/usr/local/bin/start-multica-runtime
chmod 0755 root/opt/multica/multica root/usr/local/bin/opencode root/usr/local/bin/start-multica-runtime

python3 - <<'PY'
import tarfile

def root_owned(entry):
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = "root"
    return entry

with tarfile.open("runtime-layer.tar.gz", "w:gz") as layer:
    for directory in ("opt", "usr"):
        layer.add(f"root/{directory}", arcname=directory, filter=root_owned)
PY

crane append --platform linux/amd64 --base "$node_image" \
  --new_layer runtime-layer.tar.gz --new_tag "$target_image"
crane digest "$target_image"
