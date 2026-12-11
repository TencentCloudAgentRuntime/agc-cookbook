"""Run the OpenSandbox 1.2.0 SDK and prove a healthy-node AWV handoff while B writes."""
from argparse import ArgumentParser
import asyncio
from contextlib import contextmanager
import base64
from datetime import timedelta
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import time

import httpx
from opensandbox import Sandbox
from opensandbox.config import ConnectionConfig
from opensandbox.models.execd import RunCommandOpts
from opensandbox.models.sandboxes import PVC, Volume

from lab import API_PORT, DRIVER, GATEWAY_PORT, POD_LABEL, Lab, image


PAYLOAD = bytes(range(256)) * 4096
HASH = hashlib.sha256(PAYLOAD).hexdigest()
AWV_PHASE = f"{DRIVER}/placement-phase"
EXEC_PORT = 44772


def event(name, **fields):
    print(json.dumps({"event": name, "time_ns": time.time_ns(), **fields}, ensure_ascii=False), flush=True)


def until(action, description, seconds=120):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = action()
        if value:
            return value
        time.sleep(1)
    raise TimeoutError(description)


@contextmanager
def forward(lab, lane, service, port):
    args = ["kubectl", "--context", lab.context, "-n", lab.ns(lane),
            "port-forward", f"svc/{service}", f"{port}:80", "--address=127.0.0.1"]
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        try:
            def listening():
                log.seek(0)
                output = log.read().decode(errors="replace")
                if proc.poll() is not None:
                    raise RuntimeError(f"Port-forward {lane}/{service} failed: {output}")
                return f"Forwarding from 127.0.0.1:{port}" in output

            until(listening, f"Port-forward {lane}/{service} never opened", seconds=45)
            yield
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def connection(lab, lane):
    key = base64.b64decode(lab.get("secret", "opensandbox-api", lane=lane)["data"]["key"]).decode()
    return ConnectionConfig(
        domain=f"127.0.0.1:{API_PORT[lane]}", api_key=key,
        request_timeout=timedelta(seconds=260), disable_metrics=True,
    )


async def create(config):
    return await Sandbox.create(
        "@".join(image("python")), connection_config=config, entrypoint=["tail", "-f", "/dev/null"],
        secure_access=True, timeout=timedelta(minutes=18), ready_timeout=timedelta(minutes=4),
        resource={"cpu": "1", "memory": "2Gi"},
        volumes=[Volume(name="workspace", pvc=PVC(claimName="workspace", createIfNotExists=False,
                                                  deleteOnSandboxTermination=False), mountPath="/workspace")],
    )


def identity(lab, lane, sandbox_id):
    pods = lab.get("pods", "-l", f"{POD_LABEL}={sandbox_id}", lane=lane)["items"]
    pod, = (p for p in pods if not p["metadata"].get("deletionTimestamp"))
    spec = pod["spec"]
    assert spec["runtimeClassName"] == "cube"
    assert any(v.get("persistentVolumeClaim", {}).get("claimName") == "workspace" for v in spec["volumes"])
    status, = (c for c in pod["status"]["containerStatuses"] if c["name"] == spec["containers"][0]["name"])
    assert status["ready"]
    return dict(sandbox=sandbox_id, pod=pod["metadata"]["name"], uid=pod["metadata"]["uid"],
                node=spec["nodeName"], container=status["containerID"], restarts=status["restartCount"])


def workspace(lab, lane):
    pvc = lab.get("pvc", "workspace", lane=lane)
    pv = lab.get("pv", pvc["spec"]["volumeName"])
    pointer = pv["spec"]["claimRef"]
    assert (pointer["namespace"], pointer["name"], pointer["uid"]) == (
        lab.ns(lane), pvc["metadata"]["name"], pvc["metadata"]["uid"])
    assert pv["spec"]["csi"]["driver"] == DRIVER
    assert not pvc["metadata"].get("ownerReferences"), "BYO PVC must outlive the Sandbox"
    return {"pvc_uid": pvc["metadata"]["uid"], "pv": pv["metadata"]["name"],
            "handle": pv["spec"]["csi"]["volumeHandle"], "phase": pv["metadata"]["annotations"][AWV_PHASE]}


def consumers(lab, lane):
    return [p["metadata"]["uid"] for p in lab.get("pods", lane=lane)["items"]
            if any(v.get("persistentVolumeClaim", {}).get("claimName") == "workspace"
                   for v in p["spec"].get("volumes", []))]


def wait_released(lab, lane, pod, volume):
    prefix = "agent-workspace-volume-csi-node-"
    driver, = (item["metadata"]["name"] for item in lab.get("pods", "-n", "kube-system",
                     "--field-selector", f"spec.nodeName={pod['node']}")["items"]
               if item["metadata"]["name"].startswith(prefix))

    def observe():
        active = lab.k("get", "batchsandboxes.sandbox.opensandbox.io", pod["sandbox"],
                       "--ignore-not-found", "-o", "name", lane=lane).strip()
        if active or consumers(lab, lane) or workspace(lab, lane)["phase"] != "RemoteReady":
            return None
        logs = lab.k("-n", "kube-system", "logs", driver, "-c", "agent-workspace-volume-csi-node",
                     "--since=25m", timeout=20)
        matches = [line for line in logs.splitlines() if "node_unpublish_done" in line
                   and volume["handle"] in line and pod["uid"] in line]
        return matches[-1] if matches else None

    return until(observe, f"CSI unpublish and RemoteReady weren't observed for {lane}", seconds=100)


def stdout(execution):
    return "".join(log.text for log in execution.logs.stdout).strip()


async def run_python(sandbox, program):
    result = await sandbox.commands.run("python -c " + shlex.quote(program))
    assert result.exit_code == 0, result.logs.stderr
    return stdout(result)


async def write_initial(sandbox, lane, initial):
    await sandbox.files.write_file(f"/workspace/{lane}-only.txt", f"workspace {lane}\n")
    await sandbox.files.write_file("/workspace/orders.csv", f"paid\n{initial}\n")
    await sandbox.files.write_file("/workspace/payload.bin", PAYLOAD)
    assert hashlib.sha256(await sandbox.files.read_bytes("/workspace/payload.bin")).hexdigest() == HASH
    output = await run_python(sandbox,
        "from pathlib import Path\nimport csv, json, os\n"
        "rows = csv.DictReader(Path('/workspace/orders.csv').open())\n"
        "paid = sum(int(row['paid']) for row in rows)\n"
        "Path('/workspace/result.json').write_text(json.dumps({'paid': paid}))\n"
        "for path in Path('/workspace').iterdir():\n"
        "    if path.is_file():\n"
        "        with path.open('rb') as stream: os.fsync(stream.fileno())\n"
        "print(paid)")
    assert str(initial) in output.splitlines(), output
    assert json.loads(await sandbox.files.read_file("/workspace/result.json")) == {"paid": initial}
    return initial


async def check_no_peer(sandbox, peer):
    command = await sandbox.commands.run(f"test ! -e /workspace/{peer}-only.txt")
    assert command.exit_code == 0


async def check_access(a, b, a_config, b_config):
    a_route, b_route = await asyncio.gather(a.get_endpoint(EXEC_PORT), b.get_endpoint(EXEC_PORT))
    async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
        async def route_status(receiver, source):
            headers = {**receiver.headers, "OpenSandbox-Secure-Access": source.headers["OpenSandbox-Secure-Access"]}
            response = await client.get(f"http://{receiver.endpoint}/ping", headers=headers)
            return response.status_code

        assert a_route.headers["OpenSandbox-Secure-Access"] != b_route.headers["OpenSandbox-Secure-Access"]
        a_to_b, b_to_a = await asyncio.gather(route_status(b_route, a_route), route_status(a_route, b_route))
        assert (a_to_b, b_to_a) == (401, 401)
        wrong_key = await client.get(f"http://127.0.0.1:{API_PORT['b']}/v1/sandboxes/{b.id}",
                                     headers={"OPEN-SANDBOX-API-KEY": a_config.api_key})
        assert wrong_key.status_code == 401
        wrong_namespace = await client.get(f"http://127.0.0.1:{API_PORT['b']}/v1/sandboxes/{a.id}",
                                           headers={"OPEN-SANDBOX-API-KEY": b_config.api_key})
        assert wrong_namespace.status_code == 404
        return {"a_to_b": a_to_b, "b_to_a": b_to_a, "wrong_lifecycle_key": 401, "other_namespace": 404}


async def b_writer(sandbox, writes, ready, stop):
    sequence = 0
    while not stop.is_set():
        sequence += 1
        script = (f"import os\nwith open('/workspace/b-progress.log','a') as out:\n"
                  f"    out.write('{sequence}\\n')\n    out.flush()\n    os.fsync(out.fileno())\n"
                  f"print({sequence})\n")
        result = await sandbox.commands.run("python -c " + shlex.quote(script),
                                            opts=RunCommandOpts(timeout=timedelta(seconds=15)))
        assert result.exit_code == 0 and stdout(result).splitlines()[-1] == str(sequence)
        writes.append({"sequence": sequence, "ack_ns": time.monotonic_ns()})
        ready.set()
        await asyncio.sleep(0.45)


async def main(lab, source, target, evidence):
    assert version("opensandbox") == "1.2.0"
    for lane in "ab":
        lab.owns_namespace(lane)
        assert not consumers(lab, lane)
        assert not lab.get("batchsandboxes.sandbox.opensandbox.io", lane=lane)["items"]
        assert lab.get("pvc", "workspace", lane=lane)["status"]["phase"] == "Pending", (
            "Use fresh lab PVCs for the verifier; check the earlier run before retrying")
    source_node, target_node = lab.find_node(source), lab.find_node(target)
    assert source_node != target_node
    a, a2, b = None, None, None
    writes, writer_task = [], None
    stop, ready = asyncio.Event(), asyncio.Event()
    # Keep both Gateways and Server B connected throughout the handoff.
    with (forward(lab, "a", "gateway", GATEWAY_PORT["a"]),
          forward(lab, "b", "gateway", GATEWAY_PORT["b"]),
          forward(lab, "b", "server", API_PORT["b"])):
        try:
            with forward(lab, "a", "server", API_PORT["a"]):
                a_config, b_config = connection(lab, "a"), connection(lab, "b")
                # Track each successful create even if the other lane fails.
                async def start(lane, config):
                    sandbox = await create(config)
                    event("created", lane=lane, sandbox=sandbox.id)
                    return sandbox

                results = await asyncio.gather(start("a", a_config), start("b", b_config), return_exceptions=True)
                for lane, result in zip("ab", results):
                    if isinstance(result, Sandbox):
                        if lane == "a":
                            a = result
                        else:
                            b = result
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
                ident_a, ident_b = identity(lab, "a", a.id), identity(lab, "b", b.id)
                vol_a, vol_b = workspace(lab, "a"), workspace(lab, "b")
                assert ident_a["node"] == ident_b["node"] == source_node
                for field in ("pvc_uid", "pv", "handle"):
                    assert vol_a[field] != vol_b[field]
                event("independent_volumes", a=vol_a, b=vol_b, pod_a=ident_a, pod_b=ident_b)

                initial = await asyncio.gather(write_initial(a, "a", 195), write_initial(b, "b", 70))
                await asyncio.gather(check_no_peer(a, "b"), check_no_peer(b, "a"))
                auth = await check_access(a, b, a_config, b_config)
                event("isolated_read_write", initial=initial, credentials=auth)

                writer_task = asyncio.create_task(b_writer(b, writes, ready, stop))
                await asyncio.wait_for(ready.wait(), timeout=20)
                started = time.monotonic_ns()
                event("a_destroy_requested", monotonic_ns=started)
                await a.destroy()
                await a.close()
                a = None
                old_close = await asyncio.to_thread(wait_released, lab, "a", ident_a, vol_a)
                released = time.monotonic_ns()
                event("a_unpublished", monotonic_ns=released, csi=old_close)

            await asyncio.to_thread(lab.set_a_node, target)
            placed = time.monotonic_ns()
            event("a_target_server_ready", monotonic_ns=placed)

            with forward(lab, "a", "server", API_PORT["a"]):
                a2 = await create(connection(lab, "a"))
                event("a_recreated", sandbox=a2.id)
                ident_a2, vol_a2 = identity(lab, "a", a2.id), workspace(lab, "a")
                assert ident_a2["node"] == target_node and ident_a2["uid"] != ident_a["uid"]
                assert ident_a2["sandbox"] != ident_a["sandbox"]
                for field in ("pvc_uid", "pv", "handle"):
                    assert vol_a[field] == vol_a2[field]
                assert (await a2.files.read_bytes("/workspace/payload.bin")) == PAYLOAD
                assert json.loads(await a2.files.read_file("/workspace/result.json")) == {"paid": 195}
                assert await a2.files.read_file("/workspace/a-only.txt") == "workspace a\n"
                await check_no_peer(a2, "b")
                output = await run_python(a2,
                    "import json, os\nfrom pathlib import Path\n"
                    "p = Path('/workspace/result.json')\n"
                    "total = json.loads(p.read_text())['paid'] + 5\n"
                    "with p.open('w') as out:\n"
                    "    json.dump({'paid': total}, out)\n"
                    "    out.flush(); os.fsync(out.fileno())\n"
                    "print(total)")
                assert "200" in output.splitlines(), output
                assert json.loads(await a2.files.read_file("/workspace/result.json")) == {"paid": 200}
                restored = time.monotonic_ns()
                assert identity(lab, "b", b.id) == ident_b
                assert json.loads(await b.files.read_file("/workspace/result.json")) == {"paid": 70}
                await check_no_peer(b, "a")
                event("a_restored", monotonic_ns=restored, identity=ident_a2, volume=vol_a2)

                await asyncio.sleep(1)
                stop.set()
                await writer_task
                writer_task = None
                counts = {
                    "during_a_release": sum(started <= w["ack_ns"] < released for w in writes),
                    "after_release_before_a_recovered": sum(released <= w["ack_ns"] < restored for w in writes),
                    "after_a_recovered": sum(restored <= w["ack_ns"] for w in writes),
                }
                assert all(counts.values()), counts
                rows = (await b.files.read_file("/workspace/b-progress.log")).splitlines()
                assert rows == [str(w["sequence"]) for w in writes]
                event("b_writes_verified", **counts, total=len(rows))
                await a2.destroy()
                await a2.close()
                a2 = None
                a2_close = await asyncio.to_thread(wait_released, lab, "a", ident_a2, vol_a2)

            await b.destroy()
            await b.close()
            b = None
            b_close = await asyncio.to_thread(wait_released, lab, "b", ident_b, vol_b)
            data = {
                "opensandbox_sdk": version("opensandbox"), "workload_image_digest": image("python")[1],
                "a_before": ident_a, "a_after": ident_a2, "b_unchanged": ident_b,
                "a_original_volume": vol_a, "b_volume": vol_b,
                "b_writes": counts, "b_write_total": len(rows), "timeline_ns": {
                    "a_delete": started, "a_unpublished": released, "a_target_server_ready": placed, "a_restored": restored,
                }, "b_write_acks": writes,
                "a_python_before": 195, "a_python_after": 200, "b_python": 70,
                "payload_sha256": HASH, "gateway_checks": auth,
                "csi_unpublish": [old_close, a2_close, b_close], "final_volume_phase": "RemoteReady",
            }
            evidence.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            event("passed", evidence=str(evidence))
        finally:
            if writer_task:
                stop.set()
                try:
                    await writer_task
                except Exception as exc:
                    event("writer_stopped_with_error", error=type(exc).__name__)
            for live in (a, a2, b):
                if live:
                    # Leave its identity in the audit log. A failed step can
                    # happen after an API accepts creation or before flush.
                    event("inspection_required", sandbox=live.id)
                    await live.close()


def run():
    if not __debug__:
        raise RuntimeError("Run the verifier with Python assertions enabled")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True)
    parser.add_argument("--prefix", default="opensandbox-awv-lab")
    parser.add_argument("--source-node", required=True)
    parser.add_argument("--target-node", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(main(Lab(args.context, args.prefix), args.source_node, args.target_node, args.evidence))


if __name__ == "__main__":
    run()
