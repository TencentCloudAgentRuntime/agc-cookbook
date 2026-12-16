"""Send the same HTTP request before and after pausing a Cube Pod."""

import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
from ipaddress import IPv4Address
from pathlib import Path

POD = "ingress-counter"
SNAPSHOT = "ingress-counter-pause"
API = "agc.cloud.tencent.com/v1alpha1"
STATE = Path(".local/demo.json")


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def required(name):
    value = os.getenv(name)
    require(value, f"Set {name} first.")
    return value


def increment():
    # Only this call reaches the application. Never retry a write or follow redirects.
    context = ssl.create_default_context(cafile=os.getenv("AGC_CA_FILE"))
    conn = http.client.HTTPSConnection(host, timeout=120, context=context)
    print(f"POST https://{host}/increment", flush=True)
    try:
        # Use the CLB address before DNS is configured. Keep TLS SNI and HTTP Host.
        if "AGC_CLB_IP" in os.environ:
            address = str(IPv4Address(required("AGC_CLB_IP")))
            with socket.create_connection((address, 443), timeout=120) as tcp:
                conn.sock = context.wrap_socket(tcp, server_hostname=host)
        conn.request("POST", "/increment", body=b"")
        response = conn.getresponse()
        body = response.read(4096)
        if response.status != 200:
            code = re.fullmatch(rb'\{"error":"([a-z_]+)"\}\s*', body)
            reason = code[1].decode() if code else "Check the route and restore status."
            raise SystemExit(f"HTTP {response.status} {reason}")
        result = json.loads(body)
        require(
            isinstance(result, dict)
            and type(result.get("count")) is int
            and isinstance(result.get("boot_id"), str)
            and re.fullmatch(r"[0-9a-f]{32}", result["boot_id"]),
            "Invalid counter response.",
        )
        print(f"boot_id={result['boot_id']} count={result['count']}", flush=True)
        return {"count": result["count"], "boot_id": result["boot_id"]}
    finally:
        conn.close()


def kubectl(*args, body=None):
    return subprocess.check_output(
        ["kubectl", "--kubeconfig", kubeconfig, "-n", namespace, *args],
        input=json.dumps(body) if body is not None else None,
        text=True,
    )


def get(kind, name):
    raw = kubectl("get", kind, name, "--ignore-not-found", "-o", "json")
    return json.loads(raw) if raw.strip() else None


def create(kind, name, spec):
    obj = {
        "apiVersion": "v1" if kind == "Pod" else API,
        "kind": kind,
        "metadata": {"name": name, "namespace": namespace, "labels": {label: instance}},
        "spec": spec,
    }
    result = kubectl("create", "-f", "-", "-o", "json", body=obj)
    return json.loads(result)["metadata"]["uid"]


def save():
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state))
    temp.replace(STATE)


def setup():
    require(not STATE.exists(), "A demo already exists. Check .local/demo.json before starting again.")
    STATE.parent.mkdir(exist_ok=True)
    state["source"] = create(
        "Pod",
        POD,
        {
            "runtimeClassName": "cube",
            "nodeSelector": {"agc.cloud.tencent.com/cube-ready": "true"},
            "automountServiceAccountToken": False,
            "restartPolicy": "Never",
            "terminationGracePeriodSeconds": 0,
            "containers": [
                {
                    "name": "counter",
                    "image": os.getenv("COUNTER_IMAGE", "python:3.12-slim"),
                    "command": ["python3", "-u", "-c", Path("counter.py").read_text()],
                    "ports": [{"containerPort": 8080}],
                    "readinessProbe": {
                        "httpGet": {"path": "/healthz", "port": 8080},
                        "periodSeconds": 2,
                    },
                    "resources": {
                        "requests": {"cpu": "100m", "memory": "128Mi"},
                        "limits": {"cpu": "1", "memory": "512Mi"},
                    },
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": 65532,
                        "allowPrivilegeEscalation": False,
                    },
                }
            ],
        },
    )
    save()
    kubectl("wait", "--for=condition=Ready", f"pod/{POD}", "--timeout=180s")
    print(f"{namespace}/{POD} Ready  uid={state['source']}")


def source_pod():
    pod = get("pod", POD)
    require(pod and pod["metadata"]["uid"] == state["source"], "Source Pod was replaced or deleted.")
    require(pod["metadata"].get("labels", {}).get(label) == instance, "Check the Pod route label.")
    return pod


def warm():
    require("snapshot" not in state, "After pause, use make wake.")
    source_pod()
    state["before"] = increment()
    save()


def paused():
    snap = get("podsnapshot", SNAPSHOT)
    require(snap and snap["metadata"]["uid"] == state["snapshot"], "Snapshot was replaced or deleted.")
    status = snap.get("status", {})
    require(status.get("phase") != "Failed", f"Inspect podsnapshot/{SNAPSHOT} before proceeding.")
    if (
        status.get("phase") not in ("LocalReady", "Ready")
        or status.get("restorable") is not True
        or status.get("sourceState") != "Deleted"
    ):
        return False
    source = status["source"]
    require(
        source["podUID"] == state["source"]
        and source["pod"]["metadata"]["labels"].get(label) == instance
        and snap["metadata"].get("labels", {}).get(label) == instance,
        "Check snapshot identity and labels.",
    )
    return get("pod", POD) is None


def pause():
    require("before" in state and "snapshot" not in state, "Run make warm once before pausing.")
    require(not get("podsnapshot", SNAPSHOT), "Snapshot name already in use.")
    state["node"] = source_pod()["spec"]["nodeName"]
    state["snapshot"] = create(
        "PodSnapshot",
        SNAPSHOT,
        {
            "mode": "Pause",
            "snapshotType": "VM",
            "sourcePodRef": {"name": POD, "uid": state["source"]},
        },
    )
    save()
    deadline = time.monotonic() + 300
    while not paused():
        require(time.monotonic() < deadline, f"Pause timed out. Inspect podsnapshot/{SNAPSHOT}.")
        time.sleep(2)
    print(f"Paused  snapshot={SNAPSHOT} restorable=true sourceState=Deleted Pod=absent")


def unlabel():
    # Check both UID and current label in the same write.
    path = "/metadata/labels/" + label.replace("/", "~1")
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": state["snapshot"]},
        {"op": "test", "path": path, "value": instance},
        {"op": "remove", "path": path},
    ]
    kubectl("patch", "podsnapshot", SNAPSHOT, "--type=json", "-p", json.dumps(patch))


def restore():
    obj = get("podrestore", "agc-" + state["snapshot"])
    if obj:
        spec = obj["spec"]
        require(
            spec["snapshotRef"] == {"name": SNAPSHOT, "uid": state["snapshot"]}
            and spec["targetPod"]["name"] == POD
            and spec["targetPod"]["placement"]["policy"] == "SameNode"
            and spec["targetPod"]["labels"].get(label) == instance,
            "Unexpected PodRestore target.",
        )
    return obj


def wake():
    require(
        "snapshot" in state and not restore() and paused(), "Expected a paused instance with no restore."
    )
    after = increment()
    obj = restore()
    pod = get("pod", POD)
    require(obj and obj.get("status", {}).get("phase") == "Ready" and pod, "Check PodRestore readiness.")
    uid = pod["metadata"]["uid"]
    require(
        uid != state["source"]
        and obj["status"]["targetName"] == POD
        and obj["status"]["targetUID"] == uid
        and pod["spec"]["nodeName"] == state["node"],
        "Unexpected restored Pod identity or node.",
    )
    unlabel()
    print(f"Restored  uid={uid} node={state['node']} policy=SameNode")
    before = state["before"]
    require(
        after["boot_id"] == before["boot_id"] and after["count"] == before["count"] + 1,
        "Counter continuity check failed. Check for a process restart or other requests.",
    )
    print("PASS  New Pod UID, same process marker, count increased by one.")


def delete(kind, name, uid):
    # A UID precondition also protects replacements between GET and DELETE.
    prefix = "/api/v1" if kind == "pods" else f"/apis/{API}"
    path = f"{prefix}/namespaces/{namespace}/{kind}/{name}"
    kubectl(
        "delete",
        "--raw",
        path,
        "-f",
        "-",
        body={
            "apiVersion": "v1",
            "kind": "DeleteOptions",
            "preconditions": {"uid": uid},
        },
    )
    kubectl("wait", "--for=delete", f"{kind}/{name}", "--timeout=180s")


def cleanup():
    if "snapshot" in state:
        snap = get("podsnapshot", SNAPSHOT)
        if snap:
            require(snap["metadata"]["uid"] == state["snapshot"], "Snapshot UID changed. Stopping.")
            if label in snap["metadata"].get("labels", {}):
                unlabel()
        obj = restore()
        if obj:
            delete("podrestores", obj["metadata"]["name"], obj["metadata"]["uid"])
        if snap:
            delete("podsnapshots", SNAPSHOT, state["snapshot"])
    existing = get("pod", POD)
    if existing:
        require(existing["metadata"]["uid"] == state["source"], "Pod UID changed. Stopping.")
        delete("pods", POD, state["source"])
    STATE.unlink()
    print(f"Removed demo resources in {namespace}.")


if __name__ == "__main__":
    kubeconfig = required("KUBECONFIG")
    namespace = required("AGC_NAMESPACE")
    instance = required("AGC_ID")
    label = os.getenv("ROUTE_LABEL", "agc.cloud.tencent.com/pod-id")
    host = f"8080-{instance}.{required('AGC_DOMAIN')}"
    for part in [namespace, instance, *host.split(".")]:
        require(
            re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", part), "Invalid namespace, ID or domain."
        )
    action = sys.argv[1]
    try:
        # An empty namespace on a different cluster must not count as successful cleanup.
        context = kubectl(
            "config",
            "view",
            "--minify",
            "-o",
            'jsonpath={.current-context}{"|"}{.clusters[0].cluster.server}',
        )
        config = {
            "cluster": hashlib.sha256(context.encode()).hexdigest(),
            "namespace": namespace,
            "host": host,
            "label": label,
        }
        state = config.copy()
        if action != "setup":
            require(STATE.is_file(), "Start with make setup in this directory.")
            state = json.loads(STATE.read_text())
            require(
                all(state.get(k) == v for k, v in config.items()),
                "Use the same Kubernetes context and settings as make setup.",
            )
        {"setup": setup, "warm": warm, "pause": pause, "wake": wake, "cleanup": cleanup}[action]()
    except (
        OSError,
        http.client.HTTPException,
        subprocess.CalledProcessError,
        ValueError,
        KeyError,
    ) as error:
        sys.exit(f"{action} failed. {error}")
