"""Create a dedicated single Manager and one CSI client per chosen node."""
import os
import sys
import json
import hashlib
from pathlib import Path
from resources import obj, container
from settings import PYTHON_IMAGE

state = Path(os.environ["CFS_STATE"])
name = "cfs-direct-manager"
label = {"app": name, "agents.kruise.io/sandbox-manager-peer-finder": "cfs-direct"}
python = PYTHON_IMAGE


def mount(spec, c, name, target, **kwargs):
    spec.setdefault("volumes", []).append(dict(name=name, **kwargs))
    c.setdefault("volumeMounts", []).append(dict(name=name, mountPath=target, readOnly=True))


def worker(spec, c, role):
    mount(spec, c, "worker", "/worker", configMap=dict(name="cfs-direct-worker"))
    mount(spec, c, "auth", "/run/auth", secret=dict(secretName="cfs-direct-" + role))
    c.update(image=python, command=["python", "-B", "/worker/worker.py"],
             env=[dict(name="ROLE", value=role), dict(name="POD_UID", valueFrom=dict(
                 fieldRef=dict(fieldPath="metadata.uid")))],
             readinessProbe=dict(tcpSocket=dict(port=19473), periodSeconds=2))


def manager():
    spec = json.loads((state/"deployment.json").read_text())["spec"]["template"]["spec"]
    c, = spec["containers"]
    for role in ("node", "guest"):
        mount(spec, c, role, "/run/"+role, secret=dict(secretName="cfs-direct-"+role))
    c["env"].append(dict(name="AGC_CFS_KEY_SHA256", value=hashlib.sha256(
        os.environ["E2B_API_KEY"].encode()).hexdigest()))
    c["args"] = ["--peer-selector=agents.kruise.io/sandbox-manager-peer-finder=cfs-direct"
                 if x.startswith("--peer-selector=") else x for x in c["args"]]
    c["command"] = ["/test/manager"]
    mount(spec, c, "binary", "/test", emptyDir={})
    init = container("stage-binary", image=python,
                     command=["sh", "-ec", "until test -x /test/manager; do sleep 1; done"],
                     volumeMounts=[dict(name="binary", mountPath="/test")],
                     securityContext=dict(runAsUser=65532, allowPrivilegeEscalation=False,
                                          capabilities=dict(drop=["ALL"])))
    spec.setdefault("initContainers", []).append(init)
    return [obj("Deployment", name, "apps/v1", spec=dict(
        replicas=1, strategy=dict(type="Recreate"), selector=dict(matchLabels=label),
        template=dict(metadata=dict(labels=label), spec=spec))),
        obj("Service", name, spec=dict(selector=label, ports=[dict(port=8080, targetPort=8080)]))]


def render(mode):
    if mode == "manager":
        return manager()
    *clients, pool = json.load(sys.stdin)["items"]
    if mode == "pool":
        spec = pool["spec"]["template"]["spec"]
        if os.environ.get("CFS_VM") == "yes":
            assert spec["volumes"][0]["name"] == "cfs-host"
            spec["volumes"][0] = dict(name="cfs-host", persistentVolumeClaim=dict(claimName="cfs-slot"))
        worker(spec, spec["containers"][1], "guest")
        spec["containers"][1]["securityContext"]["runAsGroup"] = 1000
        return [pool]
    if mode == "ds":
        pod = clients[0]
        spec = pod["spec"]
        c, = spec["containers"]
        worker(spec, c, "node")
        pod["metadata"]["labels"] = {"app": "cfs-direct-node"}
        mount(spec, c, "binary", "/bin-lab", emptyDir={})
        sources = [dict(configMap=dict(name="cfs-direct-"+f.name)) for f in sorted(state.glob("chunk??"))]
        assert sources
        spec["volumes"].append(dict(name="parts", projected=dict(sources=sources)))
        sha = hashlib.sha256((state/"probe").read_bytes()).hexdigest()
        spec["initContainers"] = [container("assemble", image=python, command=["sh","-ec",
            "cat /parts/chunk?? | gzip -d >/out/probe; echo '"+sha+"  /out/probe' | sha256sum -c -; chmod 500 /out/probe"],
            volumeMounts=[dict(name="binary", mountPath="/out"), dict(name="parts", mountPath="/parts", readOnly=True)])]
        spec.pop("nodeSelector")
        spec["affinity"] = {"nodeAffinity":pool["spec"]["template"]["spec"]["affinity"]["nodeAffinity"]}
        return [obj("DaemonSet", "cfs-direct-node", "apps/v1", spec=dict(
            selector=dict(matchLabels=pod["metadata"]["labels"]),
            template=dict(metadata=dict(labels=pod["metadata"]["labels"]), spec=spec)))]
    raise ValueError(mode)


print(json.dumps(dict(apiVersion="v1", kind="List", items=render(sys.argv[1]))))
