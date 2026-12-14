"""Run a deterministic task with the original E2B Python SDK inside the cluster."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shlex
import sys
from threading import Barrier
import time

import httpx
from e2b import Sandbox
from e2b.exceptions import NotFoundException

NAMESPACE = os.environ["DEMO_NAMESPACE"]
API = "http://sandbox-manager:8080"
DATA = "http://sandbox-gateway:7788"
STATE = Path("/tmp/e2b-demo-state.json")
SCRIPT = """import csv
import json
from pathlib import Path
with open('orders.csv', newline='') as source:
    paid = sum(int(row['amount']) for row in csv.DictReader(source) if row['state'] == 'paid')
Path('result.json').write_text(json.dumps({'paid': paid}) + '\\n')
print(paid)
"""
WORKSPACE = "/workspace"
INITIAL_ORDERS = "state,amount\npaid,20\npaid,30\npending,200\n"
B_ORDERS = "state,amount\npaid,7\npending,99\n"
CREATE_ON_NO_STOCK = {"e2b.agents.kruise.io/create-on-no-stock": "true"}


def create_key():
    with httpx.Client(base_url=API, timeout=20, trust_env=False) as manager:
        wrong = manager.get("/templates", headers={"X-API-Key": "e2b_" + "0" * 48})
        assert wrong.status_code in (401, 403), wrong.status_code
        access = manager.post(
            "/api-keys", headers={"X-API-Key": os.environ["DEMO_ADMIN_KEY"]},
            json={"name": "e2b-cookbook", "teamName": NAMESPACE},
        )
        access.raise_for_status()
        return access.json()["key"], wrong.status_code


def connection(key):
    return {"api_url": API, "sandbox_url": DATA, "api_key": key, "request_timeout": 90}


def run_orders(sandbox, value, csv, directory="/tmp"):
    sandbox.files.write(f"{directory}/orders.csv", csv)
    command = sandbox.commands.run("python -c " + shlex.quote(SCRIPT), cwd=directory, timeout=25)
    assert command.exit_code == 0 and command.stdout.strip() == str(value), command
    result = bytes(sandbox.files.read(f"{directory}/result.json", format="bytes"))
    assert result == (json.dumps({"paid": value}) + "\n").encode()
    return {"paid": value, "sha256": hashlib.sha256(result).hexdigest()}


def verify():
    key, wrong_key = create_key()
    options = connection(key)
    state = {"key": key, "ids": []}
    os.umask(0o077)

    def create(template, *, cold=False):
        before = time.monotonic()
        instance = Sandbox.create(
            template=template, timeout=600,
            metadata=CREATE_ON_NO_STOCK if cold else {},
            **options,
        )
        state["ids"].append(instance.sandbox_id)
        STATE.write_text(json.dumps(state))
        return instance, round(time.monotonic() - before, 3)

    cold, cold_s = create(NAMESPACE + "-cold", cold=True)
    cold_result = run_orders(cold, 50, INITIAL_ORDERS)
    warm, warm_s = create(NAMESPACE + "-warm")
    warm_result = run_orders(warm, 7, "state,amount\npaid,7\npending,99\n")
    assert cold.files.read("/tmp/result.json") == '{"paid": 50}\n'

    attached = Sandbox.connect(cold.sandbox_id, timeout=600, **options)
    assert attached.files.read("/tmp/result.json") == '{"paid": 50}\n'
    denied = check_file_token(cold, warm, "/tmp/result.json", '{"paid": 50}\n')
    print(json.dumps({
        "sdk": importlib.metadata.version("e2b"),
        "cold": {"id": cold.sandbox_id, "seconds": cold_s, **cold_result},
        "warm": {"id": warm.sandbox_id, "seconds": warm_s, **warm_result},
        "reconnect": True, "wrong_manager_key_http": wrong_key, "wrong_envd_token_http": denied,
    }))


def release():
    state = json.loads(STATE.read_text())
    for uid in state["ids"]:
        assert Sandbox.kill(uid, **connection(state["key"]))
        try:
            Sandbox.connect(uid, **connection(state["key"]))
        except NotFoundException:
            continue
        raise AssertionError("Manager accepted a connection to a deleted sandbox")
    print(json.dumps({"kill": len(state["ids"]), "reconnect_rejected": True}))


def create_ttl():
    state = json.loads(STATE.read_text())
    short = Sandbox.create(
        template=NAMESPACE + "-warm", timeout=30,
        **connection(state["key"]),
    )
    assert short.commands.run("printf 'ttl-ready'").stdout == "ttl-ready"
    print(json.dumps({"id": short.sandbox_id, "timeout": 30}))


def check_file_token(target, other, filename, content):
    own, foreign = target._envd_access_token, other._envd_access_token
    assert own and foreign and own != foreign
    routing = {"e2b-sandbox-id": target.sandbox_id, "e2b-sandbox-port": "49983"}
    with httpx.Client(base_url=DATA, timeout=20, trust_env=False) as gateway:
        requests = [
            gateway.get("/files", params={"path": filename, "username": "user"},
                        headers=routing | {"X-Access-Token": token})
            for token in (own, foreign)
        ]
    allowed, denied = requests
    assert allowed.status_code == 200 and allowed.text == content, allowed.status_code
    assert denied.status_code in (401, 403), denied.status_code
    return denied.status_code


def workspace_state(agent):
    assert agent in ("a", "b")
    return STATE.with_name(f"e2b-workspace-{agent}.json")


def workspace_options():
    return connection(json.loads(STATE.read_text())["key"])


def workspace_open(agent, template):
    sandbox = Sandbox.create(template=template, timeout=900, metadata=CREATE_ON_NO_STOCK, **workspace_options())
    workspace_state(agent).write_text(json.dumps({"id": sandbox.sandbox_id}))
    print(json.dumps({"id": sandbox.sandbox_id}))


def connect_workspace(agent):
    sandbox_id = json.loads(workspace_state(agent).read_text())["id"]
    return Sandbox.connect(sandbox_id, timeout=900, **workspace_options())


def workspace_pair():
    a, b = connect_workspace("a"), connect_workspace("b")
    start = Barrier(2, timeout=15)

    def first_task(agent, sandbox, paid, orders):
        start.wait()
        before = time.monotonic()
        sandbox.files.write(f"{WORKSPACE}/{agent}-only.txt", f"{agent}-workspace\n")
        summary = run_orders(sandbox, paid, orders, WORKSPACE)
        after = time.monotonic()
        assert sandbox.commands.run("sync", timeout=25).exit_code == 0
        return summary, before, after

    with ThreadPoolExecutor(max_workers=2) as pool:
        a_task = pool.submit(first_task, "a", a, 50, INITIAL_ORDERS)
        b_task = pool.submit(first_task, "b", b, 7, B_ORDERS)
        a_result, a_start, a_end = a_task.result()
        b_result, b_start, b_end = b_task.result()
    overlap_ms = round((min(a_end, b_end) - max(a_start, b_start)) * 1000)
    assert overlap_ms > 0
    print(json.dumps({"a": a_result, "b": b_result, "overlap_ms": overlap_ms,
                      "isolation": workspace_isolation(a, b, 50)}))


def workspace_isolation(a, b, a_paid):
    for agent, sandbox, peer in (("a", a, "b"), ("b", b, "a")):
        assert sandbox.files.read(f"{WORKSPACE}/{agent}-only.txt") == f"{agent}-workspace\n"
        assert not sandbox.files.exists(f"{WORKSPACE}/{peer}-only.txt")
    return {
        "peer_files_absent_in_both_mounts": True,
        "a_to_b_http": check_file_token(b, a, f"{WORKSPACE}/result.json", '{"paid": 7}\n'),
        "b_to_a_http": check_file_token(a, b, f"{WORKSPACE}/result.json", json.dumps({"paid": a_paid}) + "\n"),
    }


def workspace_resume():
    a, b = connect_workspace("a"), connect_workspace("b")
    orders = bytes(a.files.read(f"{WORKSPACE}/orders.csv", format="bytes"))
    previous = bytes(a.files.read(f"{WORKSPACE}/result.json", format="bytes"))
    assert orders == INITIAL_ORDERS.encode()
    assert previous == b'{"paid": 50}\n'
    result = run_orders(a, 65, orders.decode() + "paid,15\n", WORKSPACE)
    assert a.commands.run("sync", timeout=25).exit_code == 0
    result["restored_sha256"] = hashlib.sha256(previous).hexdigest()
    print(json.dumps({**result, "isolation": workspace_isolation(a, b, 65)}))


def workspace_progress(phase):
    sandbox = connect_workspace("b")
    command = sandbox.commands.run(
        f"printf '%s\\n' {shlex.quote(phase)} >> progress.txt && sync",
        cwd=WORKSPACE, timeout=25,
    )
    assert command.exit_code == 0, command
    assert sandbox.files.read(f"{WORKSPACE}/result.json") == '{"paid": 7}\n'
    entries = sandbox.files.read(f"{WORKSPACE}/progress.txt").splitlines()
    assert entries[-1] == phase
    print(json.dumps({"id": sandbox.sandbox_id, "entries": entries}))


def workspace_release(agent):
    state = workspace_state(agent)
    sandbox_id = json.loads(state.read_text())["id"]
    assert Sandbox.kill(sandbox_id, **workspace_options())
    state.unlink()
    print(json.dumps({"id": sandbox_id, "killed": True}))


if __name__ == "__main__":
    {
        "verify": verify, "release": release, "ttl": create_ttl,
        "workspace-open": workspace_open, "workspace-pair": workspace_pair,
        "workspace-resume": workspace_resume, "workspace-progress": workspace_progress,
        "workspace-release": workspace_release,
    }[sys.argv[1]](*sys.argv[2:])
