"""Exercise the AWV claim adapter with an original E2B Python SDK."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shlex
import subprocess
import time

from e2b import Sandbox

from settings import LABEL as RUN, NAMESPACE as NS, kubectl_args, selected_node, target_node
TARGET = "/workspace"
KEYS = json.loads(Path(os.environ["AWV_KEYS"]).read_text())
KUBE = kubectl_args()


def event(name, **fields):
    print(json.dumps({"event": name, "time_ns": time.time_ns(), **fields}), flush=True)


def kube(*args):
    return subprocess.check_output([*KUBE, *args], timeout=30, text=True)


def get(*args):
    return json.loads(kube("get", *args, "-o", "json"))


def opts(agent):
    return {"api_key": KEYS[agent], "api_url": os.environ.get("AWV_API", "http://127.0.0.1:18281"),
            "sandbox_url": os.environ.get("AWV_DATA", "http://127.0.0.1:17788"), "request_timeout": 105}


def create(agent, disk=None):
    return Sandbox.create("awv-pool", timeout=600, volume_mounts={TARGET: f"awv-{disk or agent}"}, **opts(agent))


def pod_id(sandbox):
    return sandbox.sandbox_id.removeprefix(NS + "--")


def identity(pod):
    spec = pod["spec"]
    status = next(c for c in pod["status"]["containerStatuses"] if c["name"] == "sandbox")
    return (pod["metadata"]["uid"], status["containerID"], status["restartCount"], spec["nodeName"])


def snapshot(node):
    cutoff = time.monotonic() + 180
    while time.monotonic() < cutoff:
        sboxes = get("sandbox", "-l", "agents.kruise.io/sandbox-claimed=false")["items"]
        live = {p["metadata"]["name"]: p for p in get("pod", "-l", RUN + "=" + NS)["items"]}
        candidates = {
            sbx["metadata"]["name"]: identity(live[sbx["metadata"]["name"]])
            for sbx in sboxes
            if sbx["status"]["phase"] == "Running" and sbx["metadata"]["name"] in live
            and any(c["type"] == "Ready" and c["status"] == "True"
                    for c in live[sbx["metadata"]["name"]]["status"]["conditions"])
        }
        if len(candidates) == 2 and all(v[3] == node for v in candidates.values()):
            return candidates
        time.sleep(1)
    raise RuntimeError("Two preheated Cubes are not ready")


def text(sandbox, name):
    return sandbox.files.read(f"{TARGET}/{name}").strip()


def denied(callback):
    try:
        callback()
    except Exception as exc:
        return type(exc).__name__, str(exc)
    raise AssertionError("SDK call should have been denied")


def check_write(sandbox, agent):
    assert text(sandbox, f"{agent}-only") == f"seed-{agent}"
    other = "b" if agent == "a" else "a"
    sandbox.commands.run(f"test ! -e /workspace/{other}-only && test ! -e /workspace/{other}-write")
    label = f"write-through-unmodified-sdk-{agent}"
    sandbox.files.write(f"{TARGET}/{agent}-write", label + "\n")
    assert text(sandbox, f"{agent}-write") == label
    sandbox.commands.run("sync")
    return hashlib.sha256((label + "\n").encode()).hexdigest()


def loop_writes(sandbox):
    writer = """import os, time
with open('/workspace/b-progress', 'w') as out:
    for _ in range(500):
        if os.path.exists("/tmp/done"): break
        out.write(str(time.time_ns()) + '\\n')
        out.flush()
        os.fsync(out.fileno())
        time.sleep(0.25)
"""
    return sandbox.commands.run("python -c " + shlex.quote(writer), timeout=150)


def volume():
    pvc = get("pvc", "awv-a")
    pv = get("pv", pvc["spec"]["volumeName"])
    return [pvc["metadata"]["uid"], pv["metadata"]["uid"], pv["spec"]["csi"]["volumeHandle"]]


def move_stock():
    # Change placement only for the *unclaimed* stock, never cordon either node.
    for replicas in (0, 2):
        patch = {"replicas": replicas}
        if replicas:
            patch["template"] = {"spec": {"nodeSelector": {"kubernetes.io/hostname": target_node()}}}
        kube("patch", "sandboxset", "awv-pool", "--type=merge", "-p", json.dumps({"spec": patch}))
        if replicas == 0:
            for _ in range(45):
                if not get("sandbox", "-l", "agents.kruise.io/sandbox-claimed=false")["items"]:
                    break
                time.sleep(1)
            else:
                raise RuntimeError("Unclaimed source stock is still draining")
    return snapshot(target_node())


def run():
    event("sdk", version=importlib.metadata.version("e2b"))
    event("cross_owner_denied", exception=denied(lambda: create("a", "b"))[0])
    before = snapshot(selected_node())
    event("preheated", pods=before)
    with ThreadPoolExecutor(max_workers=2) as workers:
        pending = {a: workers.submit(create, a) for a in "ab"}
        agents = {a: task.result() for a, task in pending.items()}
        for a, sandbox in agents.items():
            name = pod_id(sandbox)
            assert before[name] == identity(get("pod", name))
            event("claimed", agent=a, sandbox=sandbox.sandbox_id, pod=name, identity=before[name])
        assert pod_id(agents["a"]) != pod_id(agents["b"])
        event("same_disk_second_writer_denied", exception=denied(lambda: create("a"))[0])
        writes = {a: workers.submit(check_write, sbx, a) for a, sbx in agents.items()}
        for a, work in writes.items():
            event("isolated_read_write", agent=a, sha256=work.result())

        b = agents["b"]
        original_b = identity(get("pod", pod_id(b)))
        agents["a"].files.write("/workspace/checkpoint", "41\n")
        agents["a"].commands.run("sync")
        old_volume = volume()
        pool_uid = get("sandboxset", "awv-pool")["metadata"]["uid"]
        stock = move_stock()
        event("target_preheated", pods=stock, pool_uid=pool_uid, volume=old_volume)
        assert identity(get("pod", pod_id(b))) == original_b
        ongoing = workers.submit(loop_writes, b)
        for _ in range(25):
            try:
                if text(b, "b-progress"):
                    break
            except Exception:
                pass
            time.sleep(0.35)
        else:
            raise RuntimeError("B writer did not start")
        start = time.time_ns()
        event("a_kill_started", sandbox=agents["a"].sandbox_id)
        assert agents["a"].kill()
        end = time.time_ns()
        event("a_kill_finished", sandbox=agents["a"].sandbox_id)
        ann = get("pv", get("pvc", "awv-a")["spec"]["volumeName"])["metadata"]["annotations"]
        assert ann["agent-workspace.tke.cloud.tencent.com/placement-phase"] == "RemoteReady"
        assert not ann.get("agent-workspace.tke.cloud.tencent.com/placement-owner-node")
        event("handoff_ready")
        new_a = create("a")
        new_id = identity(get("pod", pod_id(new_a)))
        assert stock[pod_id(new_a)] == new_id and new_id[3] == target_node()
        assert new_id[0] != before[pod_id(agents["a"])][0]
        assert get("sandboxset", "awv-pool")["metadata"]["uid"] == pool_uid
        assert volume() == old_volume
        assert text(new_a, "a-only") == "seed-a"
        assert text(new_a, "a-write") == "write-through-unmodified-sdk-a"
        assert text(new_a, "checkpoint") == "41"
        new_a.commands.run("cd /workspace && test ! -e b-only && test ! -e b-write && "
                           "v=$(cat checkpoint) && echo $((v+1)) >checkpoint && sync")
        assert text(new_a, "checkpoint") == "42"
        resumed = time.time_ns()
        event("a_resumed", sandbox=new_a.sandbox_id, identity=new_id, volume=old_volume,
              pool_uid=pool_uid, previous=41, current=42)
        time.sleep(1)
        b.commands.run("touch /tmp/done")
        ongoing.result()
        times = list(map(int, text(b, "b-progress").splitlines()))
        during = [ts for ts in times if start <= ts <= end]
        assert during and times[-1] > resumed and any(end < t < resumed for t in times)
        assert times == sorted(set(times))
        assert new_a.kill()
        event("a_final_release", during_handoff=sum(start <= t <= resumed for t in times),
              timeline=times)
        assert identity(get("pod", pod_id(b))) == original_b
        assert text(b, "b-write") == "write-through-unmodified-sdk-b"
        event("b_kept_writing", during_a_kill=len(during), a_kill_ns=[start, end],
              during_samples_ns=during, b_pod_identity=original_b, total=len(times))
        assert b.kill()
        event("b_kill_finished", sandbox=b.sandbox_id)


if __name__ == "__main__":
    run()
