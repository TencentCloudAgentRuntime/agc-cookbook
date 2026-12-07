import argparse
import json
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

PROMPTS = {
    "total": "AGC-HERMES-TOTAL. Use the terminal tool to total paid orders from /workspace/orders.csv. Write /workspace/summary.csv with columns status,amount, and tell me the result.",
    "regions": "AGC-HERMES-REGIONS. Break the previous paid-order total down by region. Save /workspace/by-region.csv with columns region,amount, and tell me the result.",
    "fresh": "Reply that the new session is ready.",
}

parser = argparse.ArgumentParser()
parser.add_argument("action", choices=[*PROMPTS, "models", "deny"])
parser.add_argument("--url", default="http://127.0.0.1:18642")
parser.add_argument("--key", required=True, type=Path)
parser.add_argument("--session")
args = parser.parse_args()
headers = {"Authorization": f"Bearer {args.key.read_text().strip()}"}


def request(path, body=None, key=None):
    additions = (
        {"Content-Type": "application/json", "Idempotency-Key": key} if body else {}
    )
    req = Request(
        args.url.rstrip("/") + path,
        headers=headers | additions,
        data=json.dumps(body).encode() if body else None,
    )
    with urlopen(req, timeout=15) as response:
        return json.load(response)


if args.action == "deny":
    try:
        request("/v1/models")
    except HTTPError as exc:
        if exc.code in {401, 403}:
            print(f"Access denied ({exc.code})")
            raise SystemExit(0) from None
        raise
    raise SystemExit("Unexpected authenticated access")
if args.action == "models":
    print(json.dumps(request("/v1/models")))
    raise SystemExit(0)

session = args.session or "hermes-agc-" + uuid.uuid4().hex
run = request(
    "/v1/runs", {"input": PROMPTS[args.action], "session_id": session}, uuid.uuid4().hex
)
print(f"session={session} run={run['run_id']}", flush=True)
deadline = time.monotonic() + 100
while time.monotonic() < deadline:
    state = request("/v1/runs/" + run["run_id"])
    if state.get("status") in {
        "completed",
        "failed",
        "cancelled",
        "unknown",
        "incomplete",
    }:
        print(json.dumps(state, ensure_ascii=False, sort_keys=True))
        raise SystemExit(0 if state["status"] == "completed" else 1)
    time.sleep(2)
raise SystemExit("Timed out waiting for the Hermes run")
