"""Verify a planned Cube workspace handoff between two healthy AGC nodes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("namespace")
p.add_argument("endpoint")
p.add_argument("state", type=Path)
p.add_argument("node")
p.add_argument("--evidence", type=Path, required=True)
args = p.parse_args()


def kube(*command, namespace=args.namespace):
    return subprocess.check_output(["kubectl", "--request-timeout=25s", "-n", namespace, *command], text=True)


def get(*command, namespace=args.namespace):
    return json.loads(kube("get", *command, "-o", "json", namespace=namespace))


def pod_for(binding):
    pods = [pod for pod in get("pod", "-l", "agentscope.workspace=true")["items"]
            if pod["metadata"].get("annotations", {}).get("agentscope.workspace.id") == binding["workspace_id"]]
    if len(pods) > 1:
        raise RuntimeError("Multiple workspace Pods contend for one session")
    return pods[0] if pods else None


def request(token, route, body=None):
    req = Request(args.endpoint.rstrip("/") + route,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urlopen(req, timeout=28) as resp:
        return resp.read()


def hashes(name):
    return kube("exec", name, "--", "sha256sum", "/workspace/orders.py", "/workspace/test_orders.py", "/workspace/result.txt")


def volume(name):
    claim = get("pvc", name)
    pv = get("pv", claim["spec"]["volumeName"])
    return claim["metadata"]["uid"], pv["metadata"]["uid"], pv["spec"]["csi"]["volumeHandle"]


def healthy(name):
    n = get("node", name)
    labels = n["metadata"]["labels"]
    if labels.get("agc.cloud.tencent.com/cube-ready") != "true" or not any(
        c["type"] == "Ready" and c["status"] == "True" for c in n["status"]["conditions"]
    ):
        raise RuntimeError("The handoff requires healthy Cube source and target nodes")
    return labels["topology.kubernetes.io/zone"]


def run():
    owned = get("namespace", args.namespace)
    if owned["metadata"].get("labels", {}).get("app.kubernetes.io/part-of") != "agentscope-on-agc":
        raise RuntimeError("Namespace is outside this example")
    a, b = [json.loads((args.state / f"{key}.json").read_text()) for key in ("a", "b")]
    source, steady = pod_for(a), pod_for(b)
    assert source and steady and a["workspace_id"] != b["workspace_id"]
    assert source["spec"]["runtimeClassName"] == steady["spec"]["runtimeClassName"] == "cube"
    old_name = source["metadata"]["name"]
    old = source["spec"]["nodeName"]
    assert old != args.node and healthy(old) == healthy(args.node)
    before = volume(old_name)
    assert before != volume(steady["metadata"]["name"])
    checksum = hashes(old_name)
    ops_key = (args.state / "DEMO_TOKEN_OPS").read_text().strip()
    for other_user, binding in (("b", a), ("a", b)):
        token = (args.state / f"DEMO_TOKEN_{other_user.upper()}").read_text().strip()
        query = urlencode({"agent_id": binding["agent_id"], "session_id": binding["session_id"], "path": "result.txt"})
        try:
            request(token, "/workspace/files?" + query)
        except HTTPError as e:
            assert e.code in (403, 404)
        else:
            raise RuntimeError(f"User {other_user} could read the other user's result")
    csi = get("pods", "-l", "app=agent-workspace-volume-csi-node", "--field-selector",
              f"spec.nodeName={old}", namespace="kube-system")["items"]
    assert len(csi) == 1
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    started = time.monotonic()
    ack = json.loads(request(ops_key, "/ops/park", {
        "user_id": "a", "agent_id": a["agent_id"], "session_id": a["session_id"], "target_node": args.node,
    }))
    assert ack["parked"] and ack["workspace_id"] == a["workspace_id"]
    # A remains parked during B's next turn.
    subprocess.run([sys.executable, str(Path(__file__).with_name("smoke.py")), args.endpoint,
                    str(args.state), "b", "resume"], check=True)
    assert pod_for(b)["metadata"]["uid"] == steady["metadata"]["uid"]
    end = time.monotonic() + 200
    while time.monotonic() < end:
        healthy(old)
        if pod_for(a) is None:
            events = kube("logs", csi[0]["metadata"]["name"], "-c", "agent-workspace-volume-csi-node",
                          "--since-time=" + since, namespace="kube-system").splitlines()
            uid = source["metadata"]["uid"]
            handle = before[2]
            unmounted = any(uid in line and handle in line and "node_unpublish_done" in line for line in events)
            persisted = any(handle in line and "runtime_close_remote_ready" in line for line in events)
            if unmounted and persisted:
                break
        time.sleep(3)
    else:
        raise RuntimeError("A remains parked because AWV unmount and persistence were not verified")
    assert pod_for(a) is None
    subprocess.run([sys.executable, str(Path(__file__).with_name("smoke.py")), args.endpoint,
                    str(args.state), "a", "resume"], check=True)
    replacement = pod_for(a)
    assert replacement["spec"]["runtimeClassName"] == "cube"
    assert replacement["spec"]["nodeName"] == args.node
    assert replacement["metadata"]["uid"] != source["metadata"]["uid"]
    name = replacement["metadata"]["name"]
    assert volume(name) == before and hashes(name) == checksum
    assert pod_for(b)["metadata"]["uid"] == steady["metadata"]["uid"]
    evidence = {"seconds_through_resume": round(time.monotonic() - started, 1), "same_volume": True,
                "old_pod_terminated": True, "file_hashes_match": True, "same_session": True,
                "awv_unmounted_and_persisted": True, "b_completed_before_replacement": True}
    args.evidence.write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence))


if __name__ == "__main__":
    run()
