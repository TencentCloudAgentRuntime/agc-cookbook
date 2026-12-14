"""Verify the direct Manager via the original Python SDK."""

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
RUN_ID = "node-" + str(time.time_ns())
KUBE = kubectl_args()


def event(name, **fields):
    print(json.dumps({"event": name, "time_ns": time.time_ns(), **fields}), flush=True)


def kube(*args):
    return subprocess.check_output([*KUBE, *args], timeout=30, text=True)


def get(*args):
    return json.loads(kube("get", *args, "-o", "json"))


def opts(agent):
    return {
        "api_key": os.environ["E2B_API_KEY"],
        "api_url": os.environ["E2B_API_URL"],
        "sandbox_url": os.environ["E2B_SANDBOX_URL"],
        "request_timeout": 105,
    }


def create(agent, disk=None):
    return Sandbox.create(
        "workspace-pool",
        timeout=600,
        metadata={
            "e2b.agents.kruise.io/create-on-no-stock": "false",
            "e2b.agents.kruise.io/csi-volume-config": json.dumps(
                [{"pvName":"pv-cfs-workspace","mountPath":"/workspace","readOnly":False, "subPath": "agent-" + (disk or agent)}]
            )
        },
        **opts(agent),
    )


def pod_id(sandbox):
    return sandbox.sandbox_id.removeprefix(NS + "--")


def identity(pod):
    spec = pod["spec"]
    status = next(
        c for c in pod["status"]["containerStatuses"] if c["name"] == "sandbox"
    )
    return (
        pod["metadata"]["uid"],
        status["containerID"],
        status["restartCount"],
        spec["nodeName"],
    )


def snapshot():
    cutoff = time.monotonic() + 180
    while time.monotonic() < cutoff:
        sboxes = get("sandbox", "-l", "agents.kruise.io/sandbox-claimed=false")["items"]
        live = {
            p["metadata"]["name"]: p for p in get("pod", "-l", RUN + "=" + NS)["items"]
        }
        candidates = {
            sbx["metadata"]["name"]: identity(live[sbx["metadata"]["name"]])
            for sbx in sboxes
            if sbx["metadata"]["name"].startswith("workspace-pool-")
            and sbx["status"]["phase"] == "Running"
            and sbx["metadata"]["name"] in live
            and any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in live[sbx["metadata"]["name"]]["status"]["conditions"]
            )
        }
        if len(candidates) == 2:
            return candidates
        time.sleep(1)
    raise RuntimeError("Two preheated Cubes are not ready")


def text(sandbox, name):
    return sandbox.files.read(f"{TARGET}/{name}").strip()


def denied(callback, expected="403"):
    try:
        callback()
    except Exception as exc:
        if expected not in str(exc):
            raise
        return type(exc).__name__, str(exc)
    raise AssertionError("SDK call should have been denied")


def check_write(sandbox, agent):
    assert text(sandbox, ".workspace-id") == f"agent-{agent}"
    other = "b" if agent == "a" else "a"
    sandbox.commands.run(
        f"test ! -e /workspace/{RUN_ID}-{other}-write"
    )
    label = f"write-through-unmodified-sdk-{agent}"
    sandbox.files.write(f"{TARGET}/{RUN_ID}-{agent}-write", label + "\n")
    assert text(sandbox, f"{RUN_ID}-{agent}-write") == label
    check = """set -e
cd /workspace
test ! -e ../agent-OTHER/.workspace-id
test ! -e /mnt/awv/agent-OTHER/.workspace-id
ln -s ../agent-OTHER link-RUN-OTHER
test ! -e link-RUN-OTHER/.workspace-id
id
ls -al /mnt/awv
grep ' /mnt/awv/workspace ' /proc/self/mountinfo
sync""".replace("OTHER", other).replace("RUN", RUN_ID)
    event("guest_isolated", agent=agent, result=sandbox.commands.run(check).stdout)
    return hashlib.sha256((label + "\n").encode()).hexdigest()


def loop_writes(sandbox):
    writer = """import os, time
with open('/workspace/RUN-b-progress', 'w') as out:
    for _ in range(800):
        out.write(str(time.time_ns()) + '\\n')
        out.flush()
        os.fsync(out.fileno())
        print(time.time_ns())
        time.sleep(0.005)
"""
    return sandbox.commands.run("python -c " + shlex.quote(writer.replace("RUN", RUN_ID)), timeout=90)


def run():
    event("sdk", run_id=RUN_ID, version=importlib.metadata.version("e2b"))
    event("wrong_directory_denied", exception=denied(lambda: create("a", "unauthorized"))[0])
    for suffix in ["a/../agent-b", "a/link", "a//", "a/./"]:
        event(
            "path_denied", path=suffix, exception=denied(lambda: create("a", suffix))[0]
        )
    before = snapshot()
    event("preheated", pods=before)
    with ThreadPoolExecutor(max_workers=2) as workers:
        pending = {a: workers.submit(create, a) for a in "ab"}
        agents = {a: task.result() for a, task in pending.items()}
        for a, sandbox in agents.items():
            name = pod_id(sandbox)
            assert before[name] == identity(get("pod", name))
            event(
                "claimed",
                agent=a,
                sandbox=sandbox.sandbox_id,
                pod=name,
                identity=before[name],
            )
        assert pod_id(agents["a"]) != pod_id(agents["b"])
        event("same_directory_in_use", exception=denied(lambda: create("a"), "409")[0])
        assert len({item[3] for item in before.values()}) == 2
        writes = {a: workers.submit(check_write, sbx, a) for a, sbx in agents.items()}
        for a, work in writes.items():
            event("isolated_read_write", agent=a, sha256=work.result())

        def parallel_write(a):
            program = """import time, os
with open('/workspace/RUN-concurrent','w') as f:
    for i in range(24):
        print('AGENT',i,time.time_ns(),file=f,flush=True)
        os.fsync(f.fileno())
        time.sleep(.10)""".replace("AGENT", a)
            agents[a].commands.run("python -c " + shlex.quote(program.replace("RUN", RUN_ID)))
            lines = text(agents[a], f"{RUN_ID}-concurrent").splitlines()
            assert len(lines) == 24 and all(
                l.startswith(f"{a} {i} ") for i, l in enumerate(lines)
            )
            return [int(l.split()[-1]) for l in lines]

        timestamps = dict(zip("ab", workers.map(parallel_write, "ab")))
        assert max(t[0] for t in timestamps.values()) < min(
            t[-1] for t in timestamps.values()
        )
        event("parallel_fsync", times=timestamps)
        b = agents["b"]
        original_b = identity(get("pod", pod_id(b)))
        ongoing = workers.submit(loop_writes, b)
        for _ in range(25):
            try:
                if text(b, f"{RUN_ID}-b-progress"):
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
        completed = [int(t) for t in ongoing.result().stdout.splitlines()]
        assert len(completed) == 800
        (Path(os.environ["CFS_STATE"]) / "fsynced.json").write_text(json.dumps(completed))
        times = list(map(int, text(b, f"{RUN_ID}-b-progress").splitlines()))
        during = [ts for ts in times if start <= ts <= end]
        assert during and times[-1] > end, (start, end, times)
        assert identity(get("pod", pod_id(b))) == original_b
        assert text(b, f"{RUN_ID}-b-write") == "write-through-unmodified-sdk-b"
        event(
            "b_kept_writing",
            during_a_kill=len(during),
            a_kill_ns=[start, end],
            during_samples_ns=during,
            b_pod_identity=original_b,
            total=len(times),
        )
        assert len(times) == 800
        (Path(os.environ["CFS_STATE"]) / "writes.json").write_text(json.dumps(times))
        assert b.kill()
        event("b_kill_finished", sandbox=b.sandbox_id)


if __name__ == "__main__":
    run()
