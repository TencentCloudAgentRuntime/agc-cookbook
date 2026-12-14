#!/usr/bin/env bash
cd "$(dirname "$0")"
source env.sh
: "${E2B_API_KEY:?Set the existing Manager key}"
test "${CONFIRM_DEDICATED_MANAGER:-}" = yes
test ! -e .lab/hook.json
test ! -e .lab/leases.json
test ! -e .lab/target
if test "${CFS_VM:-no}" = yes; then
  test "${CFS_HA:-no}" = yes
  test "${CONFIRM_VM_CONTROLLER:-}" = yes
  [[ "$AGC_CFS_SLOT" =~ ^/agc-slot-[0-9a-f]{12}$ ]]
  k get pvc cfs-slot -o json | jq -e '.status.phase=="Bound" and .spec.volumeName=="pv-cfs-slot"'
  k get pv pv-cfs-slot -o json | jq -e --arg s "$AGC_CFS_SLOT" --arg host "$CFS_SERVER" --arg ns "$NAMESPACE" '
    .spec.claimRef.namespace==$ns and .spec.claimRef.name=="cfs-slot" and .spec.mountOptions==["nosharecache"]
    and .spec.csi.driver=="com.tencent.cloud.csi.cfs" and .spec.csi.volumeAttributes.path==$s
    and .spec.csi.volumeAttributes.host==$host and .spec.csi.volumeAttributes.vers=="4"'
fi
k get deployment sandbox-manager -o json >.lab/deployment.json
jq -e '.spec.template.spec.containers | length==1 and (.[0].args|index("--e2b-enable-auth=true")!=null)' .lab/deployment.json
k get namespace "$NAMESPACE" -o jsonpath='{.metadata.uid}' >.lab/target
bash build.sh
bash manager/prepare.sh
if test "${CFS_HA:-no}" = yes; then
  bash ha/stage.sh
else
  bash manager/stage.sh
fi
k wait sandboxset/workspace-pool --for=jsonpath='{.status.availableReplicas}'=2 --timeout=180s
k get pod -l placement=cfs-workload -o wide
