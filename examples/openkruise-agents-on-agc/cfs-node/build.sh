#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/probe"
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -mod=readonly -trimpath -ldflags='-s -w' -o "$CFS_STATE/cfs-csi" .
sha=$(shasum -a 256 "$CFS_STATE/cfs-csi" | awk '{print $1}')
for i in 0 1; do
    gzip -1 -c "$CFS_STATE/cfs-csi" | kubectl --context "$KUBE_CONTEXT" -n "$AWV_NAMESPACE" exec -i "cfs-operator-$i" -- sh -ec 'gzip -d > /tmp/cfs-csi.new; chmod 500 /tmp/cfs-csi.new; echo "$1  /tmp/cfs-csi.new" | sha256sum -c -; mv -f /tmp/cfs-csi.new /tmp/cfs-csi' sh "$sha"
done
