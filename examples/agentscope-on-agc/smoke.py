"""Run a code repair and resume it through the published AgentScope API."""
import argparse
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import uuid

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("base")
p.add_argument("state", type=Path)
p.add_argument("key", choices=("a", "b"))
p.add_argument("mode", choices=("first", "resume"))
args = p.parse_args()
state = args.state
key = args.key
identity = state.joinpath(f"DEMO_TOKEN_{key.upper()}").read_text().strip()


def request(method, route, data=None, **query):
    suffix = "?" + urlencode(query) if query else ""
    req = Request(args.base.rstrip("/") + route + suffix, method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Authorization": "Bearer " + identity, "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=140) as reply:
            if "application/json" in reply.headers.get("Content-Type", ""):
                return json.load(reply)
            return reply.read()
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {route} got HTTP {e.code}: {body[:400]}") from None


def initialize():
    credential = request("POST", "/credential/", {"data": {
        "type": "openai_credential", "api_key": state.joinpath("FIXTURE_TOKEN").read_text().strip(),
        "base_url": "http://127.0.0.1:8080/fixture/v1",
    }})["credential_id"]
    aid = request("POST", "/agent/", {
        "name": "Order repair " + key.upper(),
        "system_prompt": "Use the demo workspace to repair order deduplication and verify the tests.",
    })["agent_id"]
    sid = request("POST", "/sessions/", {"agent_id": aid, "name": "Order repair " + key,
        "chat_model_config": {"type": "openai", "model_class": "openai_chat",
                              "credential_id": credential, "model": "agc-order-fixture", "parameters": {}}})["session_id"]
    params = request("PATCH", "/sessions/" + sid, {"permission_mode": "bypass"}, agent_id=aid)
    result = {"agent_id": aid, "session_id": sid, "workspace_id": params["config"]["workspace_id"]}
    state.joinpath(key + ".json").write_text(json.dumps(result) + "\n")
    return result


def collect_events(agent, session, cursor, marker):
    query = {"agent_id": agent}
    if cursor:
        query["after"] = cursor
    url = args.base.rstrip("/") + f"/sessions/{session}/stream?" + urlencode(query)
    req = Request(url, headers={"Authorization": "Bearer " + identity, "Accept": "text/event-stream"})
    events = []
    deadline = time.monotonic() + 190
    try:
        with urlopen(req, timeout=70) as stream:
            for line in stream:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Timed out waiting for the demo reply")
                if not line.startswith(b"data:"):
                    continue
                event = json.loads(line[5:])
                events.append(event)
                if event.get("type") == "REPLY_END":
                    if event.get("finished_reason") != "completed":
                        raise RuntimeError(str(event.get("error") or event["finished_reason"]))
                    if any(marker in json.dumps(item) for item in events):
                        break
            else:
                raise RuntimeError("Session stream closed before the demo reply")
    finally:
        state.joinpath(f"{key}-{args.mode}-events.json").write_text(json.dumps(events))
    completed = [e["state"] for e in events if e.get("type") == "TOOL_RESULT_END"]
    expected = ["error", "success"] if args.mode == "first" else ["success"]
    assert completed == expected, f"Tool states {completed}, expected {expected}"
    output = "".join(e["delta"] for e in events if e.get("type") == "TOOL_RESULT_TEXT_DELTA")
    assert "Ran 2 tests" in output and "test_ignores_replayed_order" in output, output
    if args.mode == "first":
        assert "AssertionError: 17 != 10" in output and "FAILED (failures=1)" in output, output



def execute_turn(binding):
    aid, sid = binding["agent_id"], binding["session_id"]
    marker = ("AGC_REPAIR_" if args.mode == "first" else "AGC_RESUME_") + key.upper()
    message = marker + (" Repair order deduplication, run the tests and write result.txt."
                        if args.mode == "first" else " Run the saved order tests and write resumed.txt using the original result.")
    earlier = request("GET", f"/sessions/{sid}/messages", agent_id=aid)
    if args.mode == "resume":
        assert "AGC_TASK_REPORTED AGC_REPAIR_" + key.upper() in json.dumps(earlier), \
            "Original reply is absent from the saved session history"
    request("POST", "/chat/", {"agent_id": aid, "session_id": sid,
        "input": {"id": uuid.uuid4().hex, "role": "user", "name": "Demo", "content": [{"type": "text", "text": message}]}})
    collect_events(aid, sid, earlier.get("event_cursor"), "AGC_TASK_REPORTED " + marker)
    deadline = time.monotonic() + 160
    while time.monotonic() < deadline:
        status = request("GET", f"/sessions/{sid}/status", agent_id=aid)["status"]
        if status in {"awaiting_permission", "awaiting_external_result"}:
            raise RuntimeError(f"Unexpected session status {status}")
        history = request("GET", f"/sessions/{sid}/messages", agent_id=aid)
        if status == "idle" and "AGC_TASK_REPORTED " + marker in json.dumps(history):
            break
        time.sleep(1.5)
    else:
        state.joinpath(f"{key}-{args.mode}-history.json").write_text(json.dumps(history))
        raise RuntimeError(f"Fixture agent did not finish {marker}")
    path = "result.txt" if args.mode == "first" else "resumed.txt"
    actual = request("GET", "/workspace/files", session_id=sid, agent_id=aid, path=path)
    assert actual == f"workspace-{key.upper()}: two order tests passed\n".encode(), actual
    state.joinpath(f"{key}-{args.mode}-history.json").write_text(json.dumps(history))
    print(f"{key} {args.mode}: real Bash, order tests and authenticated result file verified")


if __name__ == "__main__":
    result = initialize() if args.mode == "first" else json.loads(state.joinpath(key + ".json").read_text())
    execute_turn(result)
