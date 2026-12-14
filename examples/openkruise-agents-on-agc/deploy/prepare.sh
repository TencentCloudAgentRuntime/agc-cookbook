#!/bin/sh
set -eu
umask 077
here="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
state="$1"
mkdir -p "$state/charts"
for chart in agents-sandbox-controller agents-sandbox-manager; do
    name="$chart-0.6.0.tgz"
    if [ ! -s "$state/charts/$name" ]; then
        curl -fsSL --retry 3 "https://github.com/openkruise/charts/releases/download/$chart-0.6.0/$name" \
            -o "$state/charts/$name"
    fi
done
python3 - "$state" <<'PY'
import hashlib
from pathlib import Path
import sys

root = Path(sys.argv[1])
charts = {
    "agents-sandbox-controller-0.6.0.tgz": "974660fa77ac41043c0349d1bfde645c0936533ef0fd31db1dd5a7b800f82adb",
    "agents-sandbox-manager-0.6.0.tgz": "9032331af4dac12f877049ea2a3d3fa1f87fca92b049738d3d4e58a40006a440",
}
for filename, expected in charts.items():
    observed = hashlib.sha256((root/"charts"/filename).read_bytes()).hexdigest()
    if observed != expected:
        raise SystemExit(f"Chart digest mismatch for {filename}")
PY
layer="$(mktemp -d "$state/.sdk.XXXXXX")"
mkdir -p "$layer/opt/sdk"
uv pip install --system-certs --target "$layer/opt/sdk" --python-version 3.12 \
    --python-platform x86_64-manylinux_2_28 --only-binary :all: -r "$here/../requirements-sdk.txt"
python3 - "$layer" "$state/client-layer.tar.gz" <<'PY'
from pathlib import Path
import shutil
import sys
import tarfile

layer, destination = map(Path, sys.argv[1:])
with tarfile.open(destination, "w:gz") as archive:
    archive.add(layer / "opt", arcname="opt")
shutil.rmtree(layer)
PY
