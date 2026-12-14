#!/usr/bin/env python3
"""Render the isolated AGC resources for the AWV/E2B validation."""
import json
import sys

from settings import DRIVER, LABEL, NAMESPACE as NS, PYTHON_IMAGE, STORAGE_CLASS, selected_node, target_node

NODE = selected_node()
IMAGE = "ccr.ccs.tencentyun.com/tkeimages/postgres:16-alpine"
RUN_LABELS = {LABEL: NS}
HOME_SLOT = "/mnt/awv"
WORK = "awv-host"


def obj(kind, name, api="v1", **kwargs):
    return {"apiVersion": api, "kind": kind, "metadata": {"name": name, "namespace": NS, "labels": RUN_LABELS}, **kwargs}


def base(*containers, cube=False, **kwargs):
    spec = dict(automountServiceAccountToken=False, nodeSelector={"kubernetes.io/hostname": NODE},
                containers=containers, terminationGracePeriodSeconds=5, **kwargs)
    if cube:
        spec["runtimeClassName"] = "cube"
    return spec


def container(name, *, image=IMAGE, command=None, **kwargs):
    return dict(name=name, image=image, imagePullPolicy="IfNotPresent",
                command=command or ["/bin/sh", "-ec", "exec tail -f /dev/null"],
                resources={"requests": {"cpu": "100m", "memory": "128Mi"}}, **kwargs)


def disk(agent):
    return f"awv-{agent}"


def consumer(agent, mode):
    name = f"{mode}-{agent}"
    script = (f'printf "%s\\n" "seed-{agent}" > /workspace/{agent}-only; chown 1000:1000 /workspace; chmod 0770 /workspace; sync; exec tail -f /dev/null'
              if mode == "seed" else "exec tail -f /dev/null")
    volume_mounts = [{"name": "existing", "mountPath": "/workspace"}]
    pod = base(container("work", command=["/bin/sh", "-ec", script], volumeMounts=volume_mounts,
                         readinessProbe={"exec": {"command": ["test", "-f", f"/workspace/{agent}-only"]}}),
               cube=True, volumes=[{"name": "existing", "persistentVolumeClaim": {"claimName": disk(agent)}}])
    return obj("Pod", name, spec=pod)


def pvc(agent):
    return obj("PersistentVolumeClaim", disk(agent), spec={
        "storageClassName": STORAGE_CLASS, "accessModes": ["ReadWriteOnce"],
        "resources": {"requests": {"storage": "1Gi"}},
    })


def slot_mount():
    return {"name": WORK, "mountPath": HOME_SLOT, "mountPropagation": "HostToContainer"}


def pool():
    sandbox = container("sandbox", image=PYTHON_IMAGE,
                        command=["/bin/sh", "-ec", "ln -s /mnt/awv/workspace /workspace; exec tail -f /proc/self/stat"],
                        volumeMounts=[slot_mount()],
                        readinessProbe={"tcpSocket": {"port": 49983}, "periodSeconds": 2})
    admin = container("guest-mount-admin", securityContext={
        "runAsUser": 0, "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"], "add": ["SYS_ADMIN", "SYS_PTRACE", "SYS_CHROOT"]},
    })
    pod = base(sandbox, admin, cube=True, shareProcessNamespace=True, volumes=[{"name": WORK, "emptyDir": {}}])
    return obj("SandboxSet", "awv-pool", "agents.kruise.io/v1alpha1", spec={
        "replicas": 2, "runtimes": [{"name": "agent-runtime"}],
        "template": {"metadata": {"labels": RUN_LABELS}, "spec": pod},
    })


def operator(node, suffix):
    mount = {"name": "socket", "mountPath": "/node-csi", "readOnly": True}
    socket = {"name": "socket", "hostPath": {"path": "/var/lib/kubelet/plugins/" + DRIVER, "type": "Directory"}}
    spec = base(container("operator", volumeMounts=[mount],
        env=[{"name": "AWV_NAMESPACE", "value": NS}]), volumes=[socket])
    spec["nodeSelector"]["kubernetes.io/hostname"] = node
    return obj("Pod", "awv-node-" + suffix, spec=spec)


if __name__ == "__main__":
    resources = {
        "seed": lambda: [pvc(agent) for agent in "ab"] + [consumer(agent, "seed") for agent in "ab"],
        "pool": lambda: [operator(NODE, "source"), operator(target_node(), "target"), pool()],
        "readback": lambda: [consumer(agent, "readback") for agent in sys.argv[2:]],
    }[sys.argv[1]]()
    print(json.dumps({"apiVersion": "v1", "kind": "List", "items": resources}))
