#!/usr/bin/env python3
"""Pause an idle Open Terminal Cube and restore it on another node."""
import argparse
import datetime
import json
from pathlib import Path
import subprocess
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("namespace")
parser.add_argument("source_pod")
parser.add_argument("claim", help="AWV claim mounted by the source Pod")
parser.add_argument("snapshot")
parser.add_argument("target_pod")
parser.add_argument("--evidence", type=Path)
args = parser.parse_args()
restore = f"{args.snapshot}-restore"


def kubectl(*cmd, namespace=args.namespace, input_=None):
    return subprocess.run(["kubectl", "--request-timeout=25s", "-n", namespace, *cmd],
                          input=input_, text=True, check=True, capture_output=True).stdout


def get(*cmd, namespace=args.namespace):
    return json.loads(kubectl("get", *cmd, "-o", "json", namespace=namespace))


def submit(kind, name, spec):
    obj = {"apiVersion": "agc.cloud.tencent.com/v1alpha1", "kind": kind,
           "metadata": {"name": name}, "spec": spec}
    kubectl("create", "-f", "-", input_=json.dumps(obj))


def wait(resource, name, phase, seconds):
    deadline = time.monotonic() + seconds
    observed = None
    while time.monotonic() < deadline:
        obj = get(resource, name)
        status = obj.get("status", {})
        current = status.get("phase", "Pending")
        if current != observed:
            print(f"{resource} {current}", flush=True)
            observed = current
        if current == phase:
            return obj
        if current in {"Failed", "Cancelled", "Unsupported"}:
            raise RuntimeError(f"{resource} {current}: {status.get('conditions', [])}")
        time.sleep(4)
    raise RuntimeError(f"{resource} {name} did not reach {phase}.")


def disk():
    claim = get("pvc", args.claim)
    pv = get("pv", claim["spec"]["volumeName"])
    return (claim["metadata"]["uid"], pv["metadata"]["uid"], pv["spec"]["csi"]["volumeHandle"])


def identity(pod):
    return kubectl("exec", pod, "-c", "terminal", "--", "sh", "-ec",
                   "cat /proc/sys/kernel/random/boot_id; awk '{print $1, $22}' /proc/1/stat; "
                   "cd /home/user; sha256sum sales.csv summary.csv fd-sample.txt; cat /tmp/agc-fd-ready.json")


def main():
    ns = get("namespace", args.namespace)
    if ns["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") != "open-webui-on-agc":
        raise RuntimeError("Namespace is outside the example.")
    source = get("pod", args.source_pod)
    if source["metadata"].get("ownerReferences") or source["spec"].get("nodeSelector", {}).get("kubernetes.io/hostname"):
        raise RuntimeError("Use a standalone Cube Pod eligible for multiple nodes.")
    node = source["spec"]["nodeName"]
    uid = source["metadata"]["uid"]
    before_disk = disk()
    handle = before_disk[-1]
    csi = get("pods", "-l", "app=agent-workspace-volume-csi-node",
              "--field-selector", f"spec.nodeName={node}", namespace="kube-system")["items"]
    if len(csi) != 1:
        raise RuntimeError("Could not identify the source AWV CSI pod.")
    before = identity(args.source_pod)
    labels = {key: source["metadata"]["labels"][key] for key in ("app", "app.kubernetes.io/part-of")}
    since = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    start = time.monotonic()
    submit("PodSnapshot", args.snapshot, {"sourcePodRef": {"name": args.source_pod, "uid": uid},
                                        "snapshotType": "VM", "mode": "Pause"})
    snapshot = wait("podsnapshot", args.snapshot, "Ready", 430)
    if not snapshot["status"].get("restorable"):
        raise RuntimeError("The published snapshot is not restorable.")
    for _ in range(42):
        source_name = kubectl("get", "pod", args.source_pod, "--ignore-not-found", "-o", "name")
        if not source_name.strip():
            logs = kubectl("logs", csi[0]["metadata"]["name"], "-c", "agent-workspace-volume-csi-node",
                           f"--since-time={since}", namespace="kube-system").splitlines()
            if any(uid in line and handle in line and "node_unpublish_done" in line for line in logs) and any(
                handle in line and "runtime_close_remote_ready" in line for line in logs
            ):
                break
        time.sleep(4)
    else:
        raise RuntimeError("Could not confirm the old Cube and AWV handoff.")
    submit("PodRestore", restore, {"snapshotRef": {"name": args.snapshot, "uid": snapshot["metadata"]["uid"]},
                                  "targetPod": {"name": args.target_pod, "labels": labels,
                                                "placement": {"policy": "DifferentNode"}}})
    wait("podrestore", restore, "Ready", 430)
    for _ in range(42):
        target = get("pod", args.target_pod)
        if any(c["type"] == "Ready" and c["status"] == "True" for c in target["status"].get("conditions", [])):
            break
        time.sleep(4)
    else:
        raise RuntimeError("Restored Pod did not become Ready.")
    if node == target["spec"]["nodeName"] or uid == target["metadata"]["uid"]:
        raise RuntimeError("The restored Pod did not move to another node.")
    if disk() != before_disk or identity(args.target_pod) != before:
        raise RuntimeError("The restored Cube or AWV changed identity.")
    retained = json.loads(before.splitlines()[-1])
    evidence = kubectl("exec", args.target_pod, "-c", "terminal", "--", "sh", "-ec",
                       "touch /tmp/agc-fd-continue; for i in 1 2 3 4 5; do "
                       "if test -s /tmp/agc-fd-result.json; then cat /tmp/agc-fd-result.json; exit; fi; sleep 1; done; exit 1")
    result = json.loads(evidence)
    if result != {**retained, "tail": "retained-descriptor\n"}:
        raise RuntimeError("The original file descriptor did not resume at its recorded offset.")
    summary = {"snapshot": args.snapshot, "restore": restore, "source_node": node,
               "restored_node": target["spec"]["nodeName"], "source_pod_uid": uid,
               "restored_pod_uid": target["metadata"]["uid"], "same_awv_volume": True, "original_file_descriptor": True,
               "same_process_and_file_hashes": True, "seconds": round(time.monotonic() - start, 1)}
    if args.evidence:
        args.evidence.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stderr.strip()) from None
