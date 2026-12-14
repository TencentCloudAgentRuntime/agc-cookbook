#!/usr/bin/env bash
cd "$(dirname "$0")"
source env.sh
: "${E2B_API_KEY:?Set the existing Manager key}"
test "${CONFIRM_DEDICATED_MANAGER:-}" = yes
test ! -e .lab/hook.json
test ! -e .lab/leases.json
test ! -e .lab/target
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
