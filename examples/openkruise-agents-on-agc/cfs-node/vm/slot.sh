#!/usr/bin/env bash
# Use an unused, random directory on the SAME lab CFS. No tenant data here.
cd "$(dirname "$0")/.."
source env.sh
test "${CONFIRM_NEW_SLOT:-}" = yes
S=$CFS_STATE
test ! -e "$S/slot.json"
k get pv pv-cfs-workspace -o json | jq -e --arg ns "$NAMESPACE" --arg host "$CFS_SERVER" '
  .status.phase=="Bound" and .spec.claimRef.namespace==$ns and .spec.claimRef.name=="cfs-shared"
  and .spec.csi.driver=="com.tencent.cloud.csi.cfs" and .spec.csi.volumeAttributes.host==$host'
[[ "$AGC_CFS_SLOT" =~ ^/agc-slot-[0-9a-f]{12}$ ]]
"$PY" "$B/cfs-node/manifests.py" reader | jq --arg d "/check$AGC_CFS_SLOT" '.items[0]|.metadata.name="cfs-fix-init"|.spec.automountServiceAccountToken=false|.spec.restartPolicy="Never"|.spec.volumes[0].persistentVolumeClaim.readOnly=false|.spec.containers[0].volumeMounts[0].readOnly=false|.spec.containers[0].command=["sh","-ec","umask 022; mkdir \"$1\"; mkdir \"$1/workspace\"; chmod 0555 \"$1/workspace\" \"$1\"","sh",$d]|del(.spec.containers[0].args)' > "$S/init.json"
jq -n --arg ns "$NAMESPACE" --arg host "$CFS_SERVER" --arg path "$AGC_CFS_SLOT" '{apiVersion:"v1",kind:"List",items:[
{apiVersion:"v1",kind:"PersistentVolume",metadata:{name:"pv-cfs-slot"},spec:{accessModes:["ReadWriteMany"],capacity:{storage:"1Gi"},mountOptions:["nosharecache"],storageClassName:"",persistentVolumeReclaimPolicy:"Retain",claimRef:{name:"cfs-slot",namespace:$ns},csi:{driver:"com.tencent.cloud.csi.cfs",volumeHandle:($ns+"-"+$path[1:]),volumeAttributes:{host:$host,path:$path,vers:"4"}}}},
{apiVersion:"v1",kind:"PersistentVolumeClaim",metadata:{namespace:$ns,name:"cfs-slot"},spec:{volumeName:"pv-cfs-slot",storageClassName:"",accessModes:["ReadWriteMany"],resources:{requests:{storage:"1Gi"}}}}
]}' > "$S/slot.json"
k create --dry-run=server -f "$S/slot.json"
k create --dry-run=server -f "$S/init.json"
k create -f "$S/init.json"
k wait pod/cfs-fix-init --for=jsonpath='{.status.phase}'=Succeeded --timeout=80s
k create -f "$S/slot.json"
k wait pvc/cfs-slot --for=jsonpath='{.status.phase}'=Bound --timeout=60s
k delete -f "$S/init.json" --wait
