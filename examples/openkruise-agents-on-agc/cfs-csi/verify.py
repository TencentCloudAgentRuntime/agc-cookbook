"""Dedicated trusted test pool only. Verify unchanged E2B SDK -> Manager -> CSI."""

import hashlib
import importlib.metadata
import json
import os
import shlex
import subprocess
from concurrent import futures

from claim import Sandbox, metadata


def k(*a):
    return subprocess.check_output(
        [
            "kubectl",
            "--context",
            os.environ["KUBE_CONTEXT"],
            "-n",
            os.environ["NAMESPACE"],
            *a,
        ],
        text=True,
        timeout=150,
    )


def out(stage, **d):
    print(json.dumps(dict(event=stage, **d)), flush=True)


def get(*args):
    return json.loads(k("get", *args, "-o", "json"))


def uid(p):
    return [
        p["metadata"]["uid"],
        p["spec"]["nodeName"],
        p["status"]["containerStatuses"][0]["containerID"],
    ]


def name(s):
    ns, p = s.sandbox_id.split("--")
    assert ns == os.environ["NAMESPACE"] and p.startswith("cfs-pool-")
    return p


def warm():
    k(
        "wait",
        "sandboxset",
        "cfs-pool",
        "--for=jsonpath={.status.availableReplicas}=2",
        "--timeout=120s",
    )
    pods = get("pod", "-l", "app.kubernetes.io/name=cfs-pool")["items"]
    unclaimed = {
        s["metadata"]["name"]
        for s in get("sandbox", "-l", "agents.kruise.io/sandbox-claimed=false")["items"]
    }
    return {
        p["metadata"]["name"]: uid(p)
        for p in pods
        if p["metadata"]["name"] in unclaimed
        and any(
            c["type"] == "Ready" and c["status"] == "True"
            for c in p["status"].get("conditions", [])
        )
    }


def take(a):
    return Sandbox.create(
        template="cfs-pool",
        metadata=metadata(a),
        api_url=os.environ["E2B_API_URL"],
        sandbox_url=os.environ["E2B_SANDBOX_URL"],
        api_key=os.environ["E2B_API_KEY"],
        timeout=600,
        request_timeout=120,
    )


def release(s):
    p = name(s)
    result = k("exec", p, "-c", "cfs-node", "--", "/tool/bridge", "release")
    if "UNPUBLISHED" not in result:
        raise RuntimeError(f"Missing unpublish confirmation for {p}")
    if " - nfs" in k("exec", p, "-c", "sandbox", "--", "cat", "/proc/self/mountinfo"):
        raise RuntimeError(f"NFS still mounted in {p}")
    if not s.kill():
        raise RuntimeError(f"Failed to release {p}")
    out("released", pod=p, node_unpublished=True)


def check_publish(logs, uid, agent):
    # The pinned CSI node plugin logs its request before the bridge records success.
    if not any(
        "NodePublishVolumeRequest" in line and uid in line for line in logs.splitlines()
    ):
        raise RuntimeError("CFS CSI NodePublishVolume request missing")
    if f"PUBLISHED {uid} /agent-{agent}" not in logs:
        raise RuntimeError("CFS bridge publication missing")


def write(s, a):
    program = f"""import time,os,hashlib,json
from pathlib import Path
p=Path('/workspace/sdk-concurrent')
start=time.time()
with p.open('w') as f:
 for i in range(24):
  f.write('{a}-'+str(i)+'\\n')
  f.flush()
  os.fsync(f.fileno())
  time.sleep(0.1)
print(json.dumps([start,time.time(),hashlib.sha256(p.read_bytes()).hexdigest()]))"""
    start, end, sha = json.loads(
        s.commands.run("python -c " + shlex.quote(program), timeout=45).stdout
    )
    assert (
        sha
        == hashlib.sha256("".join(f"{a}-{i}\n" for i in range(24)).encode()).hexdigest()
    )
    return [start, end, sha]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run Python without -O")
    w = warm()
    assert len(w) == 2 and len({x[1] for x in w.values()}) == 2
    out("warm", sdk=importlib.metadata.version("e2b"), pods=w)
    instances = {}
    try:
        with futures.ThreadPoolExecutor(2) as pool:
            calls = {a: pool.submit(take, a) for a in "ab"}
            for a in "ab":
                if calls[a].exception() is None:
                    instances[a] = calls[a].result()
            for call in calls.values():
                call.result()
            for a, s in instances.items():
                p = name(s)
                assert uid(get("pod", p)) == w[p]
                assert s.files.read("/workspace/.workspace-id").strip() == "agent-" + a
                line = s.commands.run(
                    "awk '$5 ~ /^\\/run\\/csi\\/mount-root\\/cfs\\// {print}' /proc/self/mountinfo"
                ).stdout
                source = os.environ["CFS_SERVER"] + ":/agent-" + a
                assert " - nfs4 " + source + " " in line
                logs = k("logs", p, "-c", "cfs-node")
                check_publish(logs, w[p][0], a)
                out(
                    "mounted",
                    agent=a,
                    pod=p,
                    node=w[p][1],
                    same_pod_container=True,
                    nfs=True,
                    csi_publish_verified=True,
                    marker="agent-" + a,
                )
            jobs = {a: pool.submit(write, s, a) for a, s in instances.items()}
            stats = {a: j.result() for a, j in jobs.items()}
            overlap = min(v[1] for v in stats.values()) - max(
                v[0] for v in stats.values()
            )
            assert overlap > 0
            out(
                "write",
                overlap=round(overlap, 3),
                sha256={a: v[2] for a, v in stats.items()},
            )
            if os.getenv("WAIT_TO_RELEASE") == "yes":
                import sys

                print(
                    "Step 6: press Enter to unmount A, verify B and release B (within 60s).",
                    file=sys.stderr,
                )
                import select

                if select.select([sys.stdin], [], [], 60)[0]:
                    sys.stdin.readline()
            release(instances["a"])
            del instances["a"]
            b = instances["b"]
            assert (
                b.commands.run(
                    "test ! -e /workspace/sdk-continued && echo continued > /workspace/sdk-continued && sync && cat /workspace/sdk-continued"
                ).stdout.strip()
                == "continued"
            )
            assert uid(get("pod", name(b))) == w[name(b)]
            out("B_continues", same_pod_container=True)
    finally:
        with futures.ThreadPoolExecutor(2) as cleanup:
            list(cleanup.map(release, instances.values()))
    out("complete")
