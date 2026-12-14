"""Correlate Manager activity and SDK writes without persisting unrelated logs."""
import json
from pathlib import Path
import os
import subprocess
from settings import kubectl_args

state = Path(os.environ["CFS_STATE"])
events = [json.loads(l) for l in (state/"test.jsonl").read_text().splitlines()]
claimed = {e["agent"]:e["identity"] for e in events if e["event"] == "claimed"}
assert set(claimed) == {"a","b"}
writes = json.loads((state/"fsynced.json").read_text())
logs = subprocess.check_output([*kubectl_args(), "logs", "deploy/cfs-direct-manager", "-c", "controller"], text=True)
records = {}
for agent, (uid, container, restarts, node) in claimed.items():
    ops = {}
    workers = set()
    for line in logs.splitlines():
        if uid not in line or '"msg":"CFS ' not in line:
            continue
        _, stage, action, target, worker, folder, ts = json.loads(line)["msg"].split()
        assert uid == target and folder == "agent-" + agent
        workers.add(worker)
        ops[stage+"_"+action] = int(ts)
    assert list(ops) == [s+"_"+a for a in ("publish","ready","detach","unpublish") for s in ("begin","done")]
    assert list(ops.values()) == sorted(ops.values())
    assert len(workers) == 1
    records[agent] = dict(operations=ops,worker=next(iter(workers)),restarts=restarts)
assert records["a"]["worker"] != records["b"]["worker"]
a = records["a"]["operations"]
def count(start,end):
    return sum(a[start] <= t <= a[end] for t in writes)
records["b"]["during_detach_through_unpublish"] = count("begin_detach","done_unpublish")
records["b"]["during_unpublish_rpc"] = count("begin_unpublish","done_unpublish")
records["b"]["after_unpublish"] = sum(t>a["done_unpublish"] for t in writes)
print(json.dumps(records,indent=2))
assert records["b"]["during_detach_through_unpublish"] > 0
assert records["b"]["after_unpublish"] > 0
