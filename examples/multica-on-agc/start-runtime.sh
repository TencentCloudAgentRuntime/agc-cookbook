#!/bin/sh
set -eu
umask 077

mkdir -p "$HOME/workspaces"
multica login --token < /var/run/multica/pat
multica workspace switch "$MULTICA_WORKSPACE"
exec multica daemon start --foreground --no-auto-update \
  --device-name "$MULTICA_DEVICE_NAME" \
  --workspaces-root "$HOME/workspaces" \
  --max-concurrent-tasks 1
