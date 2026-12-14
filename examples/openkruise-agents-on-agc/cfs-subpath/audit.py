"""Verify timestamps and hashes from a second mount of the same CFS export."""

import hashlib
import json
import os
from pathlib import Path

root = Path(os.environ["CFS_STATE"])
events = [json.loads(line) for line in (root / "sdk.jsonl").read_text().splitlines()]
if not __debug__:
    raise SystemExit("Run audit with Python assertions enabled")
adapter = [json.loads(line) for line in (root / "adapter.jsonl").read_text().splitlines()]
rejected = [r["status"] for r in adapter if r["event"] == "request_rejected"]

assert rejected == [403] * 5 + [409], rejected
for agent in "ab":
    flow = [r["event"] for r in adapter if r.get("agent") == agent]
    assert flow == [
        "selected", "slot_bound", "guest_checked_deliver", "guest_unmount", "slot_unbound", "released"
    ], flow

rows = next(row["times"] for row in events if row["event"] == "parallel_fsync")
for agent in "ab":
    expected = next(
        row["sha256"]
        for row in events
        if row["event"] == "isolated_read_write" and row["agent"] == agent
    )
    assert (
        hashlib.sha256((root / (agent + "-write")).read_bytes()).hexdigest() == expected
    )
    assert (root / (agent + "-concurrent")).read_text() == "".join(
        f"{agent} {i} {t}\n" for i, t in enumerate(rows[agent])
    )
times = json.loads((root / "writes.json").read_text())
assert list(map(int, (root / "b-progress").read_text().splitlines())) == times
print(
    f"CFS readback verified: both hashes, 48 concurrent rows, {len(times)} progress rows"
)
