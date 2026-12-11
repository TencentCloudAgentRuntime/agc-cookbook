"""Deploy two test templates and verify E2B against the live AGC services."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("namespace")
parser.add_argument("sdk_layer", type=Path)
parser.add_argument("--evidence", type=Path, required=True)
parser.add_argument("--storage-class", default=os.environ.get("AWV_STORAGE_CLASS", "awv-btrfs"))
args = parser.parse_args()
ns = args.namespace
SDK_IMAGE = "docker.io/library/python@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d"
COLD, WARM = ns + "-cold", ns + "-warm"
CLIENT = "e2b-sdk-client"
LABEL = {"app.kubernetes.io/part-of": "openkruise-agents-on-agc"}
DRIVER = "agent-workspace.tke.cloud.tencent.com"
CSI_NODE = "agent-workspace-volume-csi-node"
WORKSPACE = "orders-workspace"


def kube(*command, data=None, timeout=30):
    return subprocess.run(["kubectl", "-n", ns, *command], input=data, stdout=subprocess.PIPE,
                          check=True, timeout=timeout).stdout


def get(*command):
    return json.loads(kube("get", *command, "-o", "json"))


def make(kind, name, api="v1", **values):
    return {"apiVersion": api, "kind": kind,
            "metadata": {"name": name, "namespace": ns, "labels": LABEL}, **values}


def template(name, replicas, *, node=None):
    pod = {
        "runtimeClassName": "cube",
        "automountServiceAccountToken": False,
        "nodeSelector": {"agc.cloud.tencent.com/cube-ready": "true", "kubernetes.io/arch": "amd64"},
        "terminationGracePeriodSeconds": 1,
        "containers": [{
            "name": "sandbox", "image": SDK_IMAGE, "command": ["sleep", "infinity"],
            "readinessProbe": {"tcpSocket": {"port": 49983}, "periodSeconds": 2},
            "resources": {"requests": {"cpu": "1", "memory": "1Gi"}, "limits": {"cpu": "1", "memory": "1Gi"}},
        }],
    }
    if node:
        pod["nodeSelector"]["kubernetes.io/hostname"] = node
        pod["securityContext"] = {"fsGroup": 1000}
        pod["volumes"] = [{"name": "workspace", "persistentVolumeClaim": {"claimName": WORKSPACE}}]
        pod["containers"][0]["volumeMounts"] = [{"name": "workspace", "mountPath": "/workspace"}]
    return make("SandboxSet", name, "agents.kruise.io/v1alpha1", spec={
        "replicas": replicas, "runtimes": [{"name": "agent-runtime"}],
        "template": {"metadata": {"labels": LABEL}, "spec": pod},
    })


def apply():
    namespace = get("namespace", ns)
    assert namespace["metadata"]["labels"].get("app.kubernetes.io/part-of") == LABEL["app.kubernetes.io/part-of"]
    resources = [
        template(COLD, 0), template(WARM, 1),
        make("ConfigMap", CLIENT, data={"sdk-client.py": Path(__file__).with_name("sdk-client.py").read_text()}),
        make("Pod", CLIENT, spec={
            "automountServiceAccountToken": False, "restartPolicy": "Never",
            "nodeSelector": {"kubernetes.io/arch": "amd64"},
            "containers": [{
                "name": "sdk", "image": SDK_IMAGE, "command": ["sleep", "infinity"],
                "env": [{"name": "PYTHONPATH", "value": "/tmp/opt/sdk"},
                        {"name": "DEMO_NAMESPACE", "value": ns},
                        {"name": "DEMO_ADMIN_KEY", "valueFrom": {"secretKeyRef": {
                            "name": "sandbox-manager-runtime-config", "key": "E2B_ADMIN_KEY",
                        }}}],
                "volumeMounts": [{"name": "script", "mountPath": "/opt/demo", "readOnly": True}],
            }],
            "volumes": [{"name": "script", "configMap": {"name": CLIENT}}],
        }),
    ]
    print(kube("create", "-f", "-", data=json.dumps({"apiVersion": "v1", "kind": "List", "items": resources}).encode()).decode(), end="")


def until(action, label, seconds=150):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = action()
        if result:
            return result
        time.sleep(2)
    raise RuntimeError(f"Timed out waiting for {label}")


def pod_map():
    return {pod["metadata"]["name"]: pod for pod in get("pods")["items"]}


def absent(*names):
    wanted = set(names)
    sandboxes = {entry["metadata"]["name"] for entry in get("sandboxes.agents.kruise.io")["items"]}
    return not wanted.intersection(set(pod_map()) | sandboxes)


def pod_name(sandbox_id):
    scope, sep, name = sandbox_id.partition("--")
    assert sep and scope == ns and name, sandbox_id
    return name


def ready(pod):
    return any(c["type"] == "Ready" and c["status"] == "True"
               for c in pod["status"].get("conditions", []))


def warm_pool(exclude=""):
    if get("sandboxset", WARM).get("status", {}).get("availableReplicas") != 1:
        return None
    candidates = [pod for name, pod in pod_map().items() if name != exclude and name.startswith(WARM + "-") and ready(pod)]
    return candidates[0] if len(candidates) == 1 else None


def client(mode, *options):
    return json.loads(kube("exec", CLIENT, "--", "python", "/opt/demo/sdk-client.py", mode, *options, timeout=230))


def csi_nodes():
    return {pod["spec"]["nodeName"]: pod["metadata"]["name"]
            for pod in get("-n", "kube-system", "pods")["items"]
            if pod["metadata"]["name"].startswith(CSI_NODE + "-") and ready(pod)}


def storage_nodes():
    storage_class = get("storageclass", args.storage_class)
    if storage_class["provisioner"] != DRIVER:
        raise ValueError(f"{args.storage_class} does not use the AGC AWV CSI driver")
    drivers = csi_nodes()
    selector = "agc.cloud.tencent.com/cube-ready=true,kubernetes.io/arch=amd64"
    candidates = [node for node in get("nodes", "-l", selector)["items"]
                  if node["metadata"]["name"] in drivers and ready(node)
                  and not node["spec"].get("unschedulable")]
    if len(candidates) < 2:
        raise RuntimeError("Two Ready AMD64 Cube nodes with a Ready AWV CSI Pod are required")
    return [node["metadata"]["labels"]["kubernetes.io/hostname"] for node in candidates[:2]]


def create(resource):
    kube("create", "-f", "-", data=json.dumps(resource).encode())


def acquire_workspace():
    holder = uuid.uuid4().hex
    lease = make("Lease", WORKSPACE, "coordination.k8s.io/v1", spec={"holderIdentity": holder})
    create(lease)
    conflict = make("Lease", WORKSPACE, "coordination.k8s.io/v1", spec={"holderIdentity": uuid.uuid4().hex})
    retry = subprocess.run(["kubectl", "-n", ns, "create", "-f", "-"], input=json.dumps(conflict).encode(),
                           capture_output=True, timeout=30)
    assert retry.returncode and b"AlreadyExists" in retry.stderr, retry.stderr.decode()
    assert get("lease", WORKSPACE)["spec"]["holderIdentity"] == holder
    return holder


def workspace_volume():
    pvc = get("pvc", WORKSPACE)
    assert pvc["status"]["phase"] == "Bound"
    pv = get("pv", pvc["spec"]["volumeName"])
    driver = pv["spec"]["csi"]
    assert driver["driver"] == DRIVER
    assert pv["spec"]["claimRef"]["uid"] == pvc["metadata"]["uid"]
    return pvc["metadata"]["uid"], pv["metadata"]["name"], driver["volumeHandle"]


def await_unpublish(pod, handle):
    uid, node = pod["metadata"]["uid"], pod["spec"]["nodeName"]

    def has_completion():
        driver = csi_nodes().get(node)
        if not driver:
            return False
        logs = kube("-n", "kube-system", "logs", driver, "-c", CSI_NODE, "--since=10m")
        return any("node_unpublish_done" in line and uid in line and handle in line
                   for line in logs.decode().splitlines())

    return until(has_completion, "AWV NodeUnpublish completion matching both the Pod and volume", seconds=150)


def workspace_pass(name, hostname, phase):
    create(template(name, 0, node=hostname))
    result = client("workspace", name, phase)
    pod_id = pod_name(result.pop("id"))
    pod = get("pod", pod_id)
    assert ready(pod) and pod["spec"]["runtimeClassName"] == "cube"
    assert pod["spec"]["nodeSelector"]["kubernetes.io/hostname"] == hostname
    assert any(volume.get("persistentVolumeClaim", {}).get("claimName") == WORKSPACE
               for volume in pod["spec"]["volumes"])
    volume = workspace_volume()
    released = client("workspace-release")
    assert released["killed"] and pod_name(released["id"]) == pod_id
    until(lambda: absent(pod_id), "workspace Sandbox and Pod removal")
    await_unpublish(pod, volume[2])
    print(f"AWV {phase}: paid={result['paid']}, Sandbox and Pod removed, NodeUnpublish confirmed.", flush=True)
    return result, pod, volume


def verify_workspace(nodes):
    holder = acquire_workspace()
    create(make("PersistentVolumeClaim", WORKSPACE, spec={
        "storageClassName": args.storage_class, "accessModes": ["ReadWriteOnce"],
        "resources": {"requests": {"storage": "1Gi"}},
    }))
    first, old_pod, volume = workspace_pass(ns + "-workspace", nodes[0], "initial")
    assert workspace_volume() == volume
    resumed, new_pod, resumed_volume = workspace_pass(ns + "-workspace-resume", nodes[1], "resume")
    assert resumed_volume == workspace_volume() == volume
    assert new_pod["metadata"]["uid"] != old_pod["metadata"]["uid"]
    assert new_pod["spec"]["nodeName"] != old_pod["spec"]["nodeName"]
    assert resumed["restored_sha256"] == first["sha256"]
    assert get("lease", WORKSPACE)["spec"]["holderIdentity"] == holder
    kube("delete", "lease", WORKSPACE)
    return {
        "storage_class": args.storage_class, "driver": DRIVER,
        "first": first, "resumed": resumed, "same_pvc_pv_and_volume_handle": True,
        "different_node": True, "different_pod_uid": True, "csi_unpublish_confirmed": 2,
        "second_lease_acquisition_rejected": True,
    }


def run():
    nodes = storage_nodes()
    apply()
    kube("wait", "--for=condition=Ready", "pod/" + CLIENT, "--timeout=150s", timeout=170)
    kube("exec", "-i", CLIENT, "--", "tar", "-xzf", "-", "-C", "/tmp",
         data=args.sdk_layer.read_bytes(), timeout=60)
    initial = until(warm_pool, "one available warm Cube")
    assert initial["spec"]["runtimeClassName"] == "cube"
    assert not any(name.startswith(COLD + "-") for name in pod_map())
    print("One Cube is Ready before the warm claim. The cold template has no Pods.", flush=True)

    for deployment in ("sandbox-manager", "sandbox-gateway"):
        kube("rollout", "status", "deployment/" + deployment, "--timeout=120s", timeout=135)
    result = client("verify")
    print(json.dumps(result), flush=True)
    cold_name, warm_name = (pod_name(result[t]["id"]) for t in ("cold", "warm"))
    pods = pod_map()
    cold, warm = pods[cold_name], pods[warm_name]
    assert ready(cold) and ready(warm)
    assert cold["spec"]["runtimeClassName"] == warm["spec"]["runtimeClassName"] == "cube"
    assert cold["metadata"]["uid"] != warm["metadata"]["uid"]
    assert initial["metadata"]["uid"] == warm["metadata"]["uid"]
    assert initial["status"]["containerStatuses"][0]["containerID"] == warm["status"]["containerStatuses"][0]["containerID"]
    replacement = until(lambda: warm_pool(warm_name), "warm pool replenishment")
    assert replacement["metadata"]["uid"] != warm["metadata"]["uid"]
    print("The SDK claimed the same Pod and container from the warm pool. A replacement is Ready.", flush=True)

    release = client("release")
    until(lambda: absent(cold_name, warm_name), "deletion of the two claimed Sandboxes and Pods")
    ttl = client("ttl")
    ttl_name = pod_name(ttl["id"])
    ttl_pod = until(lambda: pod_map().get(ttl_name), "short-lived Cube Pod", seconds=12)
    assert ttl_pod["spec"]["runtimeClassName"] == "cube"
    until(lambda: absent(ttl_name), "TTL deletion of the short-lived Sandbox and Pod", seconds=120)

    workspace = verify_workspace(nodes)
    evidence = {"at_utc": datetime.now(timezone.utc).isoformat(), "sdk": result["sdk"],
                "cold": {k:v for k,v in result["cold"].items() if k!="id"},
                "warm": {k:v for k,v in result["warm"].items() if k!="id"},
                "runtime": "cube", "warm_pod_uid_same": True, "warm_container_id_same": True,
                "warm_pool_replenished": True, "reconnect": result["reconnect"],
                "wrong_manager_key_http": result["wrong_manager_key_http"],
                "wrong_envd_token_http": result["wrong_envd_token_http"],
                "kill": release["kill"], "kill_reconnect_rejected": release["reconnect_rejected"],
                "ttl_seconds": ttl["timeout"], "workspace": workspace}
    args.evidence.write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence), flush=True)


if __name__ == "__main__":
    run()
