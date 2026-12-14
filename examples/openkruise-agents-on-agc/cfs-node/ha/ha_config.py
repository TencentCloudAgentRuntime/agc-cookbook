import hashlib,json,os,secrets
from pathlib import Path
from resources import obj
s=Path(os.environ["CFS_STATE"])
spec=json.loads((s/"manager.json").read_text())
manager,svc=spec["items"]
manager["spec"]["replicas"]=2
p=manager["spec"]["template"]["spec"]
p.pop("nodeSelector",None)
p["affinity"]={"nodeAffinity":json.loads((s/"ds.json").read_text())["items"][0]["spec"]["template"]["spec"]["affinity"]["nodeAffinity"],
  "podAntiAffinity":{"requiredDuringSchedulingIgnoredDuringExecution":[dict(labelSelector=dict(matchLabels=dict(app="cfs-direct-manager")),topologyKey="kubernetes.io/hostname")]}}
env=p["containers"][0]["env"]
env.extend([dict(name="AGC_CFS_NS",value=os.environ["AWV_NAMESPACE"]),dict(name="AGC_CFS_VM",value="0")])
if os.environ.get("CFS_VM") == "yes":
    next(e for e in env if e["name"] == "AGC_CFS_VM")["value"] = "1"
    env.append(dict(name="AGC_CFS_SLOT", value=os.environ["AGC_CFS_SLOT"]))
for a in 'ab':
    path=s/("proof-"+a)
    with path.open("x") as out:
        out.write(secrets.token_hex(32))
    env.append(dict(name="AGC_FOLDER_"+a.upper(),value=hashlib.sha256(path.read_bytes()).hexdigest()))
    lease=obj("Lease","cfs-direct-agent-"+a,"coordination.k8s.io/v1",spec={})
    lease["metadata"].update(labels={"app":"cfs-direct-manager"},annotations={"phase":"free"})
    spec["items"].append(lease)
(s/"manager.json").write_text(json.dumps(spec))
