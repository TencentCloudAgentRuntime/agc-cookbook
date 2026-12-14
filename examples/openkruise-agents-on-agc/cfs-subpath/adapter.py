"""Single-process validation adapter, loopback only. Never expose to tenants."""

import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
import uuid

from awv_gateway import (
    Gateway,
    OWNERS,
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


def bind(entry, remove=False):
    uid = str(uuid.UUID(entry["uid"]))
    agent = entry["agent"]
    if agent not in ("a", "b"):
        raise ValueError("Test directories only")
    broker = f"cfs-broker-{NODES.index(entry['node'])}"
    if get("pod", broker)["spec"]["nodeName"] != entry["node"]:
        raise RuntimeError("Unexpected broker node")
    target = f"/slots/{uid}/workspace"
    source = f"/rootvol/agent-{agent}"
    if remove:
        cmd = f"""umount {target}
if grep -q ' {target} ' /proc/self/mountinfo; then exit 1; fi
rmdir {target}"""
    else:
        cmd = f"""test -d {source}
test ! -L {source}
test -d /slots/{uid}
test ! -L /slots/{uid}
mkdir {target}
mount -o bind {source} {target}
grep ' {target} ' /proc/self/mountinfo
test "$(cat {target}/{agent}-only)" = seed-{agent}"""
    info = kube("exec", broker, "--", "sh", "-ec", cmd)
    log(
        "slot_unbound" if remove else "slot_bound",
        agent=agent,
        uid=uid,
        info=info.decode().strip(),
    )


def release(key, agent):
    entry = active[agent]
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
    expected = [{"name": "workspace", "subPath": "agent-" + agent}]
    if (
        body.get("templateID") != "workspace-pool"
        or body.get("volumeMounts")
        or set(meta) != {"x-mounts"}
        or json.loads(meta["x-mounts"]) != expected
        or body.get("secure") is not True
        or body.get("autoPause")
        or body.get("autoResume")
    ):
        raise Rejected(403, "Workspace denied")
    if agent in active:
        raise Rejected(409, "Directory in use")
    body.pop("metadata")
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
    active[agent] = entry
    save()
    log("selected", **entry)
    bind(entry)
    mounted(name)
    marker = kube(
        "exec", name, "-c", "sandbox", "--", "cat", f"/workspace/{agent}-only"
    )
    if marker.strip() != ("seed-" + agent).encode():
        raise RuntimeError("Unexpected directory")
    log("guest_checked_deliver", **entry)
    return status, ct, data


class CFS(Gateway):
    def execute(self):
        key = self.headers.get("X-API-Key", "")
        assigned = OWNERS.get(hashlib.sha256(key.encode()).hexdigest())
        if assigned not in ("agent-a", "agent-b"):
            raise Rejected(401, "Unknown validation key")
        agent = assigned[-1]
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
    ThreadingHTTPServer(("127.0.0.1", 39281), CFS).serve_forever()
