"""Compare fresh, ordinary PVC mounts to the SDK results."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
records = [json.loads(line) for line in (root / "sdk.jsonl").read_text().splitlines()]
if not __debug__:
    raise SystemExit("Run audit with Python assertions enabled")
adapter = [json.loads(line) for line in (root / "adapter.jsonl").read_text().splitlines()]
rejected = [r["status"] for r in adapter if r["event"] == "request_rejected"]

assert rejected == [403, 409], rejected
assert {r["agent"] for r in records if r["event"] == "isolated_read_write"} == {"a", "b"}
for agent, claims in [("a", 2), ("b", 1)]:
    flow = [r["event"] for r in adapter if r.get("disk") == "awv-" + agent]
    assert flow == [
        "selected", "node_publish", "delivered", "guest_unmount", "node_unpublish", "remote_ready"
    ] * claims, flow

for row in records:
    if row["event"] == "isolated_read_write":
        assert hashlib.sha256((root / (row["agent"] + "-write")).read_bytes()).hexdigest() == row["sha256"]
times = next(r["timeline"] for r in records if r["event"] == "a_final_release")
assert list(map(int, (root / "b-progress").read_text().splitlines())) == times
assert (root / "checkpoint").read_text().strip() == "42"
print(f"Readback verified: A checkpoint 42, both SHA-256 values, B {len(times)} writes")
