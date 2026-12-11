"""Run a deterministic task with the original E2B Python SDK inside the cluster."""
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shlex
import sys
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
    token_a, token_b = cold._envd_access_token, warm._envd_access_token
    assert token_a and token_b and token_a != token_b
    routing = {"e2b-sandbox-id": cold.sandbox_id, "e2b-sandbox-port": "49983"}
    with httpx.Client(base_url=DATA, timeout=20, trust_env=False) as gateway:
        def fetch(token):
            return gateway.get("/files", params={"path": "/tmp/result.json", "username": "user"},
                               headers=routing | {"X-Access-Token": token})
        allowed = fetch(token_a)
        assert allowed.status_code == 200 and allowed.text == '{"paid": 50}\n', allowed.status_code
        denied = fetch(token_b)
        assert denied.status_code in (401, 403), denied.status_code
    print(json.dumps({
        "sdk": importlib.metadata.version("e2b"),
        "cold": {"id": cold.sandbox_id, "seconds": cold_s, **cold_result},
        "warm": {"id": warm.sandbox_id, "seconds": warm_s, **warm_result},
        "reconnect": True, "wrong_manager_key_http": wrong_key, "wrong_envd_token_http": denied.status_code,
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


def workspace_task(template, phase):
    options = connection(json.loads(STATE.read_text())["key"])
    sandbox = Sandbox.create(template=template, timeout=600, metadata=CREATE_ON_NO_STOCK, **options)
    token_state = STATE.with_name("e2b-workspace-state.json")
    token_state.write_text(json.dumps({"id": sandbox.sandbox_id}))
    if phase == "initial":
        result = run_orders(sandbox, 50, INITIAL_ORDERS, WORKSPACE)
    else:
        orders = bytes(sandbox.files.read(f"{WORKSPACE}/orders.csv", format="bytes"))
        previous = bytes(sandbox.files.read(f"{WORKSPACE}/result.json", format="bytes"))
        assert orders == INITIAL_ORDERS.encode()
        assert previous == b'{"paid": 50}\n'
        result = run_orders(sandbox, 65, orders.decode() + "paid,15\n", WORKSPACE)
        result["restored_sha256"] = hashlib.sha256(previous).hexdigest()
        result["restored_orders_sha256"] = hashlib.sha256(orders).hexdigest()
    sync = sandbox.commands.run("sync", timeout=25)
    assert sync.exit_code == 0, sync
    print(json.dumps({"id": sandbox.sandbox_id, **result}))


def workspace_release():
    key = json.loads(STATE.read_text())["key"]
    token_state = STATE.with_name("e2b-workspace-state.json")
    sandbox_id = json.loads(token_state.read_text())["id"]
    assert Sandbox.kill(sandbox_id, **connection(key))
    token_state.unlink()
    print(json.dumps({"id": sandbox_id, "killed": True}))


if __name__ == "__main__":
    {
        "verify": verify, "release": release, "ttl": create_ttl,
        "workspace": workspace_task, "workspace-release": workspace_release,
    }[sys.argv[1]](*sys.argv[2:])
