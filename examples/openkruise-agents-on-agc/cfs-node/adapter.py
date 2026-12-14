"""Single-process validation adapter, loopback only. Never expose to tenants."""

import hmac
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
import uuid

from awv_gateway import (
    Gateway,
    Rejected,
    backend,
    check_pod,
    get,
    guest_unmount,
    kube,
    log,
    mounted,
)
from settings import NAMESPACE, selected_node, target_node

NODES = (selected_node(), target_node())
LEASES = Path(os.environ["CFS_STATE"]) / "leases.json"
active = {}
locks = {a: threading.Lock() for a in 'ab'}
save_lock = threading.Lock()


def save():
    tmp = LEASES.with_suffix(".tmp")
    with save_lock:
        tmp.write_text(json.dumps(active.copy()))
        tmp.replace(LEASES)


CSI = "e2b.agents.kruise.io/csi-volume-config"
NO_STOCK = "e2b.agents.kruise.io/create-on-no-stock"


def binding():
    pvc = get("pvc", "cfs-shared")
    pv = get("pv", "pv-cfs-workspace")
    ref = pv["spec"]["claimRef"]
    csi = pv["spec"]["csi"]
    if (pvc["status"]["phase"] != "Bound" or pvc["spec"]["volumeName"] != "pv-cfs-workspace"
            or (ref["namespace"], ref["name"], ref["uid"]) != (NAMESPACE, "cfs-shared", pvc["metadata"]["uid"])
            or csi["driver"] != "com.tencent.cloud.csi.cfs"
            or csi["volumeAttributes"] != {"host": os.environ["CFS_SERVER"], "path": "/", "vers": "4"}):
        raise RuntimeError("Unexpected CFS binding")
    return pv["metadata"]["uid"], csi["volumeHandle"]


def bind(entry, remove=False):
    uid = str(uuid.UUID(entry["uid"]))
    agent = entry["agent"]
    if agent not in ("a", "b") or binding() != BINDING:
        raise RuntimeError("Invalid agent or changed volume")
    op = f"cfs-operator-{NODES.index(entry['node'])}"
    if get("pod", op)["spec"]["nodeName"] != entry["node"]:
        raise RuntimeError("Unexpected operator node")
    pod = check_pod(entry["name"], uid)
    if not any(v["name"] == "cfs-host" and "emptyDir" in v for v in pod["spec"]["volumes"]):
        raise RuntimeError("Missing emptyDir")
    action = "unpublish" if remove else "publish"
    descriptor = dict(handle=BINDING[1], podUID=uid, podName=entry["name"],
                      attributes=dict(host=os.environ["CFS_SERVER"], path="/agent-" + agent))
    log("node_" + action + "_start", **entry)
    kube("exec", "-i", op, "--", "/tmp/cfs-csi", action,
         data=json.dumps(descriptor).encode(), timeout=65)
    log("node_" + action, **entry)


def release(key, agent):
    entry = active[agent]
    if entry["binding"] != list(BINDING):
        raise RuntimeError("Changed PV identity")
    name = entry["name"]
    check_pod(name, entry["uid"])
    guest_unmount(name)
    log("guest_unmount", **entry)
    bind(entry, remove=True)
    status, _, _ = backend("DELETE", "/sandboxes/" + entry["sid"], key)
    if status not in (200, 204, 404):
        raise RuntimeError("Manager delete failed")
    del active[agent]
    save()
    log("released", **entry)
    return 204, None, b""


def claim(key, agent, body):
    meta = body.get("metadata") or {}
    expected = [{"pvName":"pv-cfs-workspace","mountPath":"/workspace","readOnly":False, "subPath": "agent-" + agent}]
    if (
        body.get("templateID") != "workspace-pool"
        or body.get("volumeMounts")
        or set(meta) != {CSI, NO_STOCK} or meta[NO_STOCK] != "false"
        or json.loads(meta[CSI]) != expected
        or body.get("secure") is not True
        or body.get("autoPause")
        or body.get("autoResume")
    ):
        raise Rejected(403, "Workspace denied")
    if agent in active:
        raise Rejected(409, "Directory in use")
    body = {"templateID": "workspace-pool", "secure": True, "timeout": 600,
            "metadata": {NO_STOCK: "false"}}
    # Keep a reservation on uncertain failures. Never publish an unchecked mount.
    active[agent] = {"phase": "reserving"}
    save()
    status, ct, data = backend("POST", "/sandboxes", key, json.dumps(body).encode())
    if status not in (200, 201):
        del active[agent]
        save()
        return status, ct, data
    sid = json.loads(data)["sandboxID"]
    name = sid.removeprefix(NAMESPACE + "--")
    if name == sid or not re.fullmatch("workspace-pool-[a-z0-9]+", name):
        raise RuntimeError("Unexpected sandbox")
    pod = check_pod(name)
    entry = dict(
        agent=agent,
        sid=sid,
        name=name,
        uid=pod["metadata"]["uid"],
        node=pod["spec"]["nodeName"],
    )
    entry["binding"] = list(BINDING)
    active[agent] = entry
    save()
    log("selected", **entry)
    bind(entry)
    mounted(name)
    marker = kube(
        "exec", name, "-c", "sandbox", "--", "cat", "/workspace/.workspace-id"
    )
    if marker.strip() != ("agent-" + agent).encode():
        raise RuntimeError("Unexpected directory")
    log("guest_checked_deliver", **entry)
    return status, ct, data


class CFS(Gateway):
    def execute(self):
        key = self.headers.get("X-API-Key", "")
        if not hmac.compare_digest(key, os.environ["E2B_API_KEY"]):
            raise Rejected(401, "Unknown validation key")
        agent = self.server.agent
        if self.command == "POST" and self.path == "/sandboxes":
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 32768:
                raise Rejected(400, "Invalid request size")
            body = json.loads(self.rfile.read(size))
            with locks[agent]:
                return claim(key, agent, body)
        if self.command == "DELETE":
            with locks[agent]:
                sid = active.get(agent, {}).get("sid")
                if sid and self.path == "/sandboxes/" + sid:
                    return release(key, agent)
        raise Rejected(404, "Unsupported operation")


if __name__ == "__main__":
    if LEASES.exists() and json.loads(LEASES.read_text()):
        raise SystemExit("Inspect existing mounts and leases first")
    BINDING = binding()
    # Synthetic trusted clients. Neither port authenticates a tenant identity.
    servers = [ThreadingHTTPServer(("127.0.0.1", port), CFS) for port in (41981, 41982)]
    for server, agent in zip(servers, "ab"):
        server.agent = agent
    log("ready")
    threading.Thread(target=servers[0].serve_forever, daemon=True).start()
    servers[1].serve_forever()
