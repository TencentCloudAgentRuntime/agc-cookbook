#!/bin/sh
set -eu
here="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
if [ "$#" -ne 1 ]; then
    printf '%s\n' 'Usage: sh prepare-image.sh NEW_BUILD_CONTEXT' >&2
    exit 2
fi
mkdir "$1"
context="$1"
uv pip install --target "$context/deps" --python-version 3.12 \
    --python-platform x86_64-manylinux_2_28 --only-binary :all: \
    -r "$here/requirements-linux-amd64.txt"
mkdir -p "$context/gateway/.venv/bin" "$context/workspace"
cp "$context/deps/agentscope/workspace/_mcp_gateway/_mcp_gateway_app.py" "$context/gateway/"
cp "$context/deps/agentscope/tool/_builtin/_scripts/_glob_helper.py" "$context/gateway/"
printf 'home = /usr/local/bin\ninclude-system-site-packages = true\n' > "$context/gateway/.venv/pyvenv.cfg"
ln -s /usr/local/bin/python3 "$context/gateway/.venv/bin/python"
cp "$here/Dockerfile" "$context/"
