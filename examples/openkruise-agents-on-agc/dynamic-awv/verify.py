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

from settings import LABEL as RUN, NAMESPACE as NS, kubectl_args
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


def snapshot():
    cutoff = time.monotonic() + 85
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
        if len(candidates) == 2:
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
    for _ in range(76):
        out.write(str(time.time_ns()) + '\\n')
        out.flush()
        os.fsync(out.fileno())
        time.sleep(0.4)
"""
    return sandbox.commands.run("python -c " + shlex.quote(writer), timeout=60)


def run():
    event("sdk", version=importlib.metadata.version("e2b"))
    event("cross_owner_denied", exception=denied(lambda: create("a", "b"))[0])
    before = snapshot()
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
        ongoing.result()
        times = list(map(int, text(b, "b-progress").splitlines()))
        during = [ts for ts in times if start <= ts <= end]
        assert during and times[-1] > end, (start, end, times)
        assert identity(get("pod", pod_id(b))) == original_b
        assert text(b, "b-write") == "write-through-unmodified-sdk-b"
        event("b_kept_writing", during_a_kill=len(during), a_kill_ns=[start, end],
              during_samples_ns=during, b_pod_identity=original_b, total=len(times))
        assert b.kill()
        event("b_kill_finished", sandbox=b.sandbox_id)


if __name__ == "__main__":
    run()
