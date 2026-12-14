#!/usr/bin/env bash
cd "$(dirname "$0")"
source env.sh
k -n kube-system rollout status ds/csi-nodeplugin-cfsplugin --timeout=120s
k get pvc cfs-shared -o json | jq -e '.status.phase=="Bound" and .spec.volumeName=="pv-cfs-workspace"'
k get pv pv-cfs-workspace -o json | jq -e --arg host "$CFS_SERVER" '.spec.csi | .driver=="com.tencent.cloud.csi.cfs" and .volumeAttributes=={host:$host,path:"/",vers:"4"}'
for n in "$CFS_NODE" "$CFS_TARGET_NODE"; do
  k get csinode "$n" -o json | jq -e 'any(.spec.drivers[];.name=="com.tencent.cloud.csi.cfs")'
  k get node "$n" -o json | jq -e --arg n "$n" '
    .metadata.labels["agc.cloud.tencent.com/cube-ready"]=="true" and
    .metadata.labels["kubernetes.io/arch"]=="amd64" and
    .metadata.labels["kubernetes.io/hostname"]==$n and
    any(.status.conditions[];.type=="Ready" and .status=="True")'
  for uid in 0 1000; do
    python3 manifests.py reader | jq --arg node "$n" --argjson id "$uid" '
      .items[0] | del(.metadata.name) | .metadata.generateName="cfs-preflight-" |
      .spec.nodeSelector["kubernetes.io/hostname"]=$node |
      .spec.securityContext={runAsUser:$id,runAsGroup:$id} |
      .spec.restartPolicy="Never" |
      .spec.containers[0].command=["sh","-ec","id; for x in agent-a agent-b; do test ! -L /check/$x; test \"$(cat /check/$x/.workspace-id)\" = \"$x\"; done"]' > .lab/preflight.json
    p=$(k create -f .lab/preflight.json -o name)
    echo "$n $uid $p"
    if ! k wait "$p" --for=jsonpath='{.status.phase}'=Succeeded --timeout=60s; then
      k logs "$p" || true
      exit 1
    fi
    k logs "$p"
    k delete "$p"
  done
done
