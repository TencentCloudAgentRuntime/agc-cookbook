#!/usr/bin/env python3
"""Move an idle AWV-backed Open Terminal between healthy Cube nodes."""
import argparse
import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("namespace")
parser.add_argument("workspace", choices=("a", "b"))
parser.add_argument("target_node")
parser.add_argument("--endpoint", required=True, help="The existing Open WebUI URL via port-forward")
parser.add_argument("--state", type=Path, required=True, help="State directory from deploy.py and setup-users.py")
parser.add_argument("--evidence", type=Path)
args = parser.parse_args()
name = f"terminal-{args.workspace}"
lock = f"handoff-{name}"


def kube(*cmd, namespace=args.namespace, data=None):
    return subprocess.run(
        ["kubectl", "--request-timeout=25s", "-n", namespace, *cmd],
        input=data, text=True, capture_output=True, check=True,
    ).stdout


def get(*cmd, namespace=args.namespace):
    return json.loads(kube("get", *cmd, "-o", "json", namespace=namespace))


def check_node(node):
    obj = get("node", node)
    if not any(c["type"] == "Ready" and c["status"] == "True" for c in obj["status"]["conditions"]):
        raise RuntimeError(f"Node {node} is unavailable. An operator must confirm fencing before any takeover.")
    return obj["metadata"]["labels"]["topology.kubernetes.io/zone"]


def volume():
    claim = get("pvc", f"workspace-{args.workspace}")
    pv = get("pv", claim["spec"]["volumeName"])
    return {"pvc_uid": claim["metadata"]["uid"], "pv_name": pv["metadata"]["name"],
            "pv_uid": pv["metadata"]["uid"], "handle": pv["spec"]["csi"]["volumeHandle"]}


def checksums(pod):
    return kube("exec", pod, "-c", "terminal", "--", "sh", "-ec",
                "cd /home/user; sha256sum sales.csv summary.csv")


def require_idle():
    user, password = args.workspace, (args.state / f"{args.workspace}.password").read_text().strip()
    body = json.dumps({"email": f"{user}@example.com", "password": password}).encode()
    base = args.endpoint.rstrip("/")
    session = (args.state / f"{user}.chat").read_text().strip()
    signin = Request(base + "/api/v1/auths/signin", data=body,
                     headers={"Content-Type": "application/json"})
    try:
        with urlopen(signin, timeout=9) as response:
            token = json.load(response)["token"]
        request = Request(base + f"/api/v1/machines/{name}/execute",
                          headers={"Authorization": "Bearer " + token, "X-Session-ID": session})
        with urlopen(request, timeout=9) as response:
            jobs = json.load(response)
    except (URLError, TimeoutError, ValueError, KeyError):
        raise RuntimeError("The source process state is unavailable. Handoff was not started.") from None
    if not isinstance(jobs, list) or any(j.get("status") not in ("done", "killed", "failed") for j in jobs):
        raise RuntimeError("Wait for terminal jobs to finish before handoff.")


def main():
    ns = get("namespace", args.namespace)
    if ns["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") != "open-webui-on-agc":
        raise RuntimeError("Namespace is outside the Open WebUI example.")
    lease = {"apiVersion": "coordination.k8s.io/v1", "kind": "Lease",
             "metadata": {"name": lock}, "spec": {"holderIdentity": f"{socket.gethostname()}-{os.getpid()}"}}
    kube("create", "-f", "-", data=json.dumps(lease))
    try:
        pods = get("pod", "-l", f"app={name}")["items"]
        if len(pods) != 1:
            raise RuntimeError("Exactly one running source Pod is required.")
        source = pods[0]
        node = source["spec"]["nodeName"]
        if node == args.target_node or check_node(node) != check_node(args.target_node):
            raise RuntimeError("Select a different healthy Cube node in the same availability zone.")
        require_idle()
        before = volume()
        hashes = checksums(source["metadata"]["name"])
        csi = get("pod", "-l", "app=agent-workspace-volume-csi-node",
                  "--field-selector", f"spec.nodeName={node}", namespace="kube-system")["items"]
        if len(csi) != 1:
            raise RuntimeError("Source AWV CSI node pod could not be identified.")
        csi_name = csi[0]["metadata"]["name"]
        since = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        start = time.monotonic()
        kube("scale", f"deployment/{name}", "--replicas=0")
        deadline = time.monotonic() + 270
        uid = source["metadata"]["uid"]
        handle = before["handle"]
        while time.monotonic() < deadline:
            check_node(node)
            pods = get("pod", "-l", f"app={name}")["items"]
            if not pods:
                lines = kube("logs", csi_name, "-c", "agent-workspace-volume-csi-node",
                             f"--since-time={since}", namespace="kube-system").splitlines()
                released = any(uid in line and handle in line and "node_unpublish_done" in line for line in lines)
                published = any(handle in line and "runtime_close_remote_ready" in line for line in lines)
                if released and published:
                    break
            time.sleep(4)
        else:
            raise RuntimeError("Volume handoff wasn't confirmed. The deployment remains stopped.")
        patch = {"spec": {"template": {"spec": {"nodeSelector": {"kubernetes.io/hostname": args.target_node}}}}}
        kube("patch", f"deployment/{name}", "--type=merge", "-p", json.dumps(patch))
        kube("scale", f"deployment/{name}", "--replicas=1")
        deadline = time.monotonic() + 205
        while time.monotonic() < deadline:
            listed = get("pod", "-l", f"app={name}")["items"]
            if len(listed) == 1:
                item = listed[0]
                if any(c["type"] == "Ready" and c["status"] == "True" for c in item["status"].get("conditions", [])):
                    break
            time.sleep(4)
        else:
            raise RuntimeError("Replacement didn't become ready.")
        if item["spec"]["nodeName"] != args.target_node or item["metadata"]["uid"] == uid or volume() != before:
            raise RuntimeError("Unexpected replacement node, Pod, or PVC identity.")
        if checksums(item["metadata"]["name"]) != hashes:
            raise RuntimeError("The replacement terminal changed workspace file checksums.")
        result = {"from_node": node, "to_node": args.target_node, "old_pod_uid": uid,
                  "new_pod_uid": item["metadata"]["uid"], "same_awv": True, "same_file_checksums": True,
                  "awv_unpublished_and_persisted": True, "seconds": round(time.monotonic() - start, 1)}
        if args.evidence:
            args.evidence.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result))
    finally:
        kube("delete", f"lease/{lock}", "--ignore-not-found")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr.strip()) from None
