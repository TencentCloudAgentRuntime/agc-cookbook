#!/usr/bin/env bash
# Add or remove only the CFS runtime template used by the warm Cube demo.
set -euo pipefail
umask 077

if [[ $# != 2 || ( $1 != install && $1 != rollback ) || ! -d $2 ]]; then
  echo "Usage: bash cfs-injection.sh install|rollback STATE_DIRECTORY" >&2
  exit 2
fi

record="$2/installed.json"
cluster=(kubectl -n "${NAMESPACE:?}")
cm=sandbox-injection-config

if [[ $1 == rollback ]]; then
  patch=$(jq -ce 'select(.metadata.uid and .data.csi) | [
    {op:"test", path:"/metadata/uid", value:.metadata.uid},
    {op:"test", path:"/data/csi", value:.data.csi},
    {op:"remove", path:"/data/csi"}
  ]' "$record")
  "${cluster[@]}" patch cm "$cm" --type=json -p "$patch"
  exit 0
fi

: "${STORAGE_IMAGE:?}" "${CFS_PV:?}" "${CFS_HOST:?}" "${CFS_BASE:?}" "${PV_ROOT:?}"
if [[ "$CFS_BASE" != "${PV_ROOT%/}/agents" ]]; then
  echo "CFS_BASE must be the agents directory under PV_ROOT" >&2
  exit 1
fi
if [[ -e $record ]]; then
  echo "Installation record already exists: $record" >&2
  exit 1
fi

# Build the nested JSON with jq so injected values remain strings.
template=$(jq -cn '{
  mainContainer: {
    volumeMounts: [{name:"cfs-slot", mountPath:"/workspace", readOnly:true}]
  },
  csiSidecar: [
    {
      name:"install-cfs-cli",
      image:env.STORAGE_IMAGE,
      imagePullPolicy:"IfNotPresent",
      securityContext:{runAsUser:0, allowPrivilegeEscalation:false, capabilities:{drop:["ALL"]}},
      volumeMounts:[
        {name:"envd-volume", mountPath:"/mnt/envd"},
        {name:"cfs-tool", mountPath:"/tool"}
      ]
    },
    {
      name:"cfs-node",
      image:"ccr.ccs.tencentyun.com/tkeimages/csi-tencentcloud-cfs:v2.0.6",
      imagePullPolicy:"IfNotPresent",
      restartPolicy:"Always",
      command:["/tool/cfs-bridge"],
      startupProbe:{
        exec:{command:["sh","-ec","test -S /tmp/cfs-private.sock"]},
        periodSeconds:1, failureThreshold:15
      },
      env:[
        {name:"POD_UID", valueFrom:{fieldRef:{fieldPath:"metadata.uid"}}},
        {name:"CFS_HOST", value:env.CFS_HOST},
        {name:"CFS_BASE", value:env.CFS_BASE},
        {name:"CFS_PV", value:env.CFS_PV},
        {name:"CFS_FSID", value:(env.CFS_FSID // "")},
        {name:"CFS_CREATE_ROOT", value:(env.PV_ROOT | if . == "/" then . else rtrimstr("/") end)},
        {name:"CFS_CREATE_OWNER", value:"1000:1000"}
      ],
      securityContext:{
        runAsUser:0, allowPrivilegeEscalation:false,
        capabilities:{drop:["ALL"], add:["SYS_ADMIN","SYS_CHROOT","DAC_OVERRIDE","CHOWN"]}
      },
      volumeMounts:[
        {name:"cfs-tool", mountPath:"/tool", readOnly:true},
        {name:"cfs-slot", mountPath:"/run/cfs-slot"}
      ]
    }
  ],
  volume:[{name:"cfs-tool", emptyDir:{}}, {name:"cfs-slot", emptyDir:{}}]
}')

# Test the version in the same request that adds the key.
patch=$("${cluster[@]}" get cm "$cm" -o json | jq -ce --arg template "$template" '
  if .data | has("csi") then error("data.csi already exists, leaving it unchanged")
  elif .data["agent-runtime"] == null then error("missing data.agent-runtime")
  else [
    {op:"test", path:"/metadata/resourceVersion", value:.metadata.resourceVersion},
    {op:"add", path:"/data/csi", value:$template}
  ] end')

# A failed patch must not leave an empty installation record.
pending=$(mktemp "$2/.install.XXXXXXXX")
trap 'rm -f -- "$pending"' EXIT
"${cluster[@]}" patch cm "$cm" --type=json -p "$patch" -o json > "$pending"
mv -- "$pending" "$record"
printf 'demo_dir=%q\n' "$2"
jq -er '.data.csi | fromjson | .csiSidecar[] | [.name, .image] | @tsv' "$record"
