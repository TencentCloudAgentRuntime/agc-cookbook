#!/usr/bin/env python3
"""Move an idle OpenCode workload between healthy Cube nodes."""
import argparse
import base64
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
parser.add_argument("--endpoint", required=True, help="The existing workspace URL via the private entry")
parser.add_argument("--password", type=Path, required=True)
parser.add_argument("--evidence", type=Path)
args = parser.parse_args()
name = f"opencode-{args.workspace}"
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


def volumes():
    results = {}
    for item in ("data", "workspace"):
        claim = get("pvc", f"{args.workspace}-{item}")
        pv = get("pv", claim["spec"]["volumeName"])
        results[item] = {"pvc_uid": claim["metadata"]["uid"], "pv_name": pv["metadata"]["name"],
                         "pv_uid": pv["metadata"]["uid"], "handle": pv["spec"]["csi"]["volumeHandle"]}
    return results


def require_idle():
    password = args.password.read_text().strip()
    authorization = base64.b64encode(f"opencode:{password}".encode()).decode()
    request = Request(f"{args.endpoint.rstrip('/')}/api/session/active", headers={
        "Authorization": f"Basic {authorization}", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=9) as response:
            active = json.load(response)
    except (URLError, TimeoutError, ValueError):
        raise RuntimeError("The source session state is unavailable. Handoff was not started.") from None
    if isinstance(active, dict):
        active = active.get("data")
    if not isinstance(active, (dict, list)) or active:
        raise RuntimeError("Wait for the active OpenCode sessions to finish before handoff.")


def main():
    ns = get("namespace", args.namespace)
    if ns["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") != "opencode-on-agc":
        raise RuntimeError("Namespace is outside the OpenCode example.")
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
            raise RuntimeError("Select a different healthy Cube node in the CBS availability zone.")
        require_idle()
        before = volumes()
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
        handle = before["workspace"]["handle"]
        while time.monotonic() < deadline:
            check_node(node)
            pods = get("pod", "-l", f"app={name}")["items"]
            vol = get("volumeattachments")["items"]
            attached = any(v["spec"]["source"].get("persistentVolumeName") == before["data"]["pv_name"]
                           and v["spec"]["nodeName"] == node for v in vol)
            if not pods and not attached:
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
        if item["spec"]["nodeName"] != args.target_node or item["metadata"]["uid"] == uid or volumes() != before:
            raise RuntimeError("Unexpected replacement node, Pod, or PVC identity.")
        result = {"from_node": node, "to_node": args.target_node, "old_pod_uid": uid,
                  "new_pod_uid": item["metadata"]["uid"], "same_pvcs": True, "cbs_detached": True,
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
