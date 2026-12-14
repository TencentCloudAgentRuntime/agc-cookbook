"""E2B create/kill adapter for a single trusted AGC validation namespace."""
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

from settings import DRIVER, LABEL, NAMESPACE as NS, kubectl_args, selected_node, target_node

OPERATORS = {selected_node(): "awv-node-source", target_node(): "awv-node-target"}
TEMPLATE = "awv-pool"
LEASE = "validation.agc.tencent.com/awv-lease"
PHASE = "agent-workspace.tke.cloud.tencent.com/placement-phase"
MANAGER = os.environ.get("E2B_UPSTREAM", "http://127.0.0.1:18280")
KUBE = kubectl_args()
OWNERS = json.loads(Path(os.environ["AWV_OWNERS"]).read_text())
OPENER = build_opener(ProxyHandler({}))
POOL_NAME = re.compile(r"awv-pool-[a-z0-9]+\Z")


class Rejected(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def log(event, **fields):
    print(json.dumps({"event": event, "time_ns": time.time_ns(), **fields}), flush=True)


def kube(*args, data=None, timeout=35):
    result = subprocess.run([*KUBE, *args], input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace").strip())
    return result.stdout


def get(kind, name):
    return json.loads(kube("get", kind, name, "-o", "json"))


def lease(pvc):
    value = pvc["metadata"].get("annotations", {}).get(LEASE, "")
    return json.loads(value) if value else {}


def update_lease(pvc, entry):
    name = pvc["metadata"]["name"]
    annotations = pvc["metadata"].get("annotations", {}).copy()
    if entry:
        annotations[LEASE] = json.dumps(entry, separators=(",", ":"))
    else:
        annotations.pop(LEASE, None)
    body = {
        "metadata": {
            "resourceVersion": pvc["metadata"]["resourceVersion"],
            "annotations": {LEASE: annotations.get(LEASE)},
        }
    }
    try:
        kube("patch", "pvc", name, "--type=merge", "--patch-file", "/dev/stdin",
             data=json.dumps(body).encode())
    except RuntimeError as exc:
        if "object has been modified" in str(exc) or "Conflict" in str(exc):
            raise Rejected(HTTPStatus.CONFLICT, "AWV allocation changed concurrently") from exc
        raise


def resolve(name):
    pvc = get("pvc", name)
    if pvc["status"]["phase"] != "Bound":
        raise Rejected(HTTPStatus.CONFLICT, "AWV PVC is waiting for binding")
    if pvc["metadata"]["labels"].get(LABEL) != NS:
        raise Rejected(HTTPStatus.FORBIDDEN, "AWV is outside this validation namespace")
    pv = get("pv", pvc["spec"]["volumeName"])
    ref = pv["spec"]["claimRef"]
    csi = pv["spec"]["csi"]
    if (ref["namespace"], ref["name"], ref["uid"], csi["driver"]) != (
        NS, name, pvc["metadata"]["uid"], DRIVER
    ):
        raise Rejected(HTTPStatus.FORBIDDEN, "AWV binding identity mismatch")
    return pvc, pv


def remote_ready(pv):
    annotations = pv["metadata"]["annotations"]
    return (annotations.get(PHASE) == "RemoteReady"
            and not annotations.get("agent-workspace.tke.cloud.tencent.com/placement-owner-node"))


def backend(method, path, key, body=None):
    headers = {"X-API-Key": key, "Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = Request(MANAGER + path, data=body, headers=headers, method=method)
    try:
        with OPENER.open(req, timeout=35) as response:
            return response.status, response.headers.get("Content-Type"), response.read()
    except HTTPError as response:
        return response.code, response.headers.get("Content-Type"), response.read()


def pod_name(sid):
    prefix = NS + "--"
    name = sid.removeprefix(prefix)
    if name == sid or not POOL_NAME.fullmatch(name):
        raise Rejected(HTTPStatus.NOT_FOUND, "Unknown sandbox")
    return name


def check_pod(name, uid=None):
    pod = get("pod", name)
    spec = pod["spec"]
    actual = pod["metadata"]
    if (actual["labels"].get(LABEL) != NS
            or spec["nodeName"] not in OPERATORS or spec["runtimeClassName"] != "cube"
            or (uid is not None and actual["uid"] != uid)
            or actual.get("deletionTimestamp")
            or not any(c["type"] == "Ready" and c["status"] == "True"
                       for c in pod["status"]["conditions"])):
        raise RuntimeError("Selected Pod identity or readiness changed")
    return pod


def node_csi(action, pod, pv):
    csi = pv["spec"]["csi"]
    descriptor = dict(handle=csi["volumeHandle"], fsType=csi["fsType"],
                      attributes=csi["volumeAttributes"], podUID=pod["metadata"]["uid"],
                      podName=pod["metadata"]["name"])
    node = pod["spec"]["nodeName"]
    operator = OPERATORS[node]
    if get("pod", operator)["spec"]["nodeName"] != node:
        raise RuntimeError("Node operator placement mismatch")
    kube("exec", "-i", operator, "--", "/tmp/awv-csi", action,
         data=json.dumps(descriptor).encode(), timeout=62)


def mounted(pod):
    kube("exec", pod, "-c", "sandbox", "--", "sh", "-ec",
         'ls -A /workspace >/dev/null; grep " /mnt/awv/workspace " /proc/self/mountinfo | grep " - virtiofs "')


def guest_unmount(name):
    # The read-only executable invocation below originates at the trusted
    # administration API. The synthetic workload keeps this entrypoint alive.
    # Locate its process in this Cube's PID namespace without accepting a PID
    # or filesystem path from the E2B caller.
    script = '''set -eu
pid=
for p in /proc/[0-9]*; do
    args=$(tr '\\000' ' ' < "$p/cmdline" 2>/dev/null) || continue
    if [ "$args" = 'tail -f /proc/self/stat ' ]; then
        test -z "$pid"
        pid=${p##*/}
    fi
done
test -n "$pid"
awk '$5 == "/mnt/awv/workspace" { found=1 } END { exit !found }' "/proc/$pid/mountinfo" || exit 0
nsenter -t "$pid" -m -r -w/ -- /bin/umount /mnt/awv/workspace
! grep ' /mnt/awv/workspace ' "/proc/$pid/mountinfo"
'''
    kube("exec", name, "-c", "guest-mount-admin", "--", "sh", "-ec", script)


def wait_remote(pv_name):
    deadline = time.monotonic() + 70
    while time.monotonic() < deadline:
        if remote_ready(get("pv", pv_name)):
            return
        time.sleep(1)
    raise RuntimeError("AWV has not reached RemoteReady")


def recover_claim(disk, key, pv, entry):
    # Keep the lease if any cleanup step fails. A retry or an operator can
    # complete release before the PV is eligible for another writer.
    if not entry.get("sandbox"):
        update_lease(get("pvc", disk), None)
        return
    if not entry.get("uid"):
        raise RuntimeError("Inspect the uncertain sandbox claim before clearing its lease")
    name = pod_name(entry["sandbox"])
    if entry.get("published"):
        pod = check_pod(name, entry["uid"])
        guest_unmount(name)
        log("guest_unmount", disk=disk, sandbox=entry["sandbox"])
        node_csi("unpublish", pod, pv)
        log("node_unpublish", disk=disk, sandbox=entry["sandbox"])
        wait_remote(pv["metadata"]["name"])
        log("remote_ready", disk=disk, sandbox=entry["sandbox"])
        entry["published"] = False
        update_lease(get("pvc", disk), entry)
    status, _, _ = backend("DELETE", "/sandboxes/" + entry["sandbox"], key)
    if status not in (200, 204, 404):
        raise RuntimeError(f"Upstream sandbox deletion returned {status}")
    update_lease(get("pvc", disk), None)


def claim(key, disk, body):
    if body.get("templateID") != TEMPLATE:
        raise Rejected(HTTPStatus.BAD_REQUEST, "Choose the awv-pool template")
    if body.get("volumeMounts") != [{"name": disk, "path": "/workspace"}]:
        raise Rejected(HTTPStatus.FORBIDDEN, "Mount the workspace assigned to this API key at /workspace")
    if body.get("metadata") or body.get("autoPause") or body.get("autoResume") or body.get("secure") is not True:
        raise Rejected(HTTPStatus.BAD_REQUEST, "This validation API requires a secure warm claim without lifecycle overrides")
    pvc, pv = resolve(disk)
    if lease(pvc) or not remote_ready(pv):
        raise Rejected(HTTPStatus.CONFLICT, "AWV already allocated or still being released")
    entry = {"phase": "reserving"}
    update_lease(pvc, entry)
    payload = dict(body)
    del payload["volumeMounts"]
    try:
        status, headers, response = backend("POST", "/sandboxes", key, json.dumps(payload).encode())
    except (TimeoutError, OSError):
        # Upstream may have allocated a sandbox after the connection dropped.
        log("upstream_claim_uncertain", disk=disk)
        raise
    if not 200 <= status < 300:
        update_lease(get("pvc", disk), None)
        return status, headers, response

    try:
        entry["sandbox"] = json.loads(response)["sandboxID"]
        update_lease(get("pvc", disk), entry)
        name = pod_name(entry["sandbox"])
        pod = check_pod(name)
        entry.update(uid=pod["metadata"]["uid"], published=True)
        update_lease(get("pvc", disk), entry)
        log("selected", disk=disk, sandbox=entry["sandbox"], uid=entry["uid"],
            node=pod["spec"]["nodeName"], pv=pv["metadata"]["name"])
        node_csi("publish", pod, pv)
        log("node_publish", disk=disk, sandbox=entry["sandbox"], uid=entry["uid"])
        mounted(name)
        entry["phase"] = "ready"
        update_lease(get("pvc", disk), entry)
        log("delivered", disk=disk, sandbox=entry["sandbox"], uid=entry["uid"])
        return status, headers, response
    except Exception:
        log("mount_failed_nondelivery", disk=disk, sandbox=entry.get("sandbox"))
        recover_claim(disk, key, pv, entry)
        raise


def error_response(status, message):
    return status, "application/json", json.dumps({"code": status, "message": message}).encode()


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, status, content_type, body):
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def execute(self):
        key = self.headers.get("X-API-Key", "")
        disk = OWNERS.get(hashlib.sha256(key.encode()).hexdigest())
        if not disk:
            raise Rejected(HTTPStatus.UNAUTHORIZED, "Invalid AWV validation API key")
        if self.command == "POST" and self.path == "/sandboxes":
            size = int(self.headers.get("Content-Length", "0"))
            if size < 1 or size > 32768:
                raise Rejected(HTTPStatus.BAD_REQUEST, "Invalid create body size")
            return claim(key, disk, json.loads(self.rfile.read(size)))

        match = re.fullmatch(r"/sandboxes/([^/?]+)(/connect)?", self.path)
        if match and (self.command, match[2]) in (("GET", None), ("DELETE", None), ("POST", "/connect")):
            sid = match[1]
            pod_name(sid)
            pvc, pv = resolve(disk)
            entry = lease(pvc)
            if entry.get("sandbox") != sid:
                raise Rejected(HTTPStatus.NOT_FOUND, "Unknown sandbox")
            if self.command == "DELETE":
                if entry["phase"] not in ("ready", "release-failed"):
                    raise Rejected(HTTPStatus.CONFLICT, "AWV release is pending; inspect the lease before retry")
                entry["phase"] = "releasing"
                update_lease(pvc, entry)
                try:
                    recover_claim(disk, key, pv, entry)
                except Exception:
                    entry["phase"] = "release-failed"
                    update_lease(get("pvc", disk), entry)
                    raise
                return 204, None, b""
            if entry["phase"] == "ready":
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= 32768:
                    raise Rejected(HTTPStatus.BAD_REQUEST, "Invalid request body size")
                data = self.rfile.read(length) if length else None
                return backend(self.command, self.path, key, data)
        raise Rejected(HTTPStatus.NOT_FOUND, "Unsupported AWV validation operation")

    def dispatch(self):
        try:
            response = self.execute()
        except Rejected as exc:
            log("request_rejected", status=exc.status, message=str(exc))
            response = error_response(exc.status, str(exc))
        except (TypeError, ValueError):
            response = error_response(400, "Invalid request")
        except Exception as exc:
            log("operation_failed", type=type(exc).__name__, detail=str(exc)[:480])
            response = error_response(500, "AWV lifecycle operation failed")
        self.reply(*response)

    do_GET = do_POST = do_DELETE = dispatch


if __name__ == "__main__":
    address = os.environ.get("BIND", "127.0.0.1")
    port = int(os.environ.get("PORT", "18281"))
    ThreadingHTTPServer((address, port), Gateway).serve_forever()
