"""Check independent kubelet-mounted CSI PVC after SDK release."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from settings import kubectl_args

state = Path(os.environ["CFS_STATE"])
events = {e["event"]: e for e in map(json.loads, (state/"test.jsonl").read_text().splitlines())}
run = events["sdk"]["run_id"]
assert "b_kill_finished" in events and not json.loads((state/"leases.json").read_text())


def read(path):
    return subprocess.check_output([*kubectl_args(), "exec", "cfs-node-reader", "--", "cat", path], timeout=40)


assert any(b" /check " in l and b" - nfs4 " in l and b" ro," in l
           for l in read("/proc/self/mountinfo").splitlines())
for agent, times in events["parallel_fsync"]["times"].items():
    prefix = f"/check/agent-{agent}/{run}-"
    content = read(prefix + "concurrent")
    assert content == "".join(f"{agent} {i} {ts}\n" for i, ts in enumerate(times)).encode()
    assert read(prefix + agent + "-write") == f"write-through-unmodified-sdk-{agent}\n".encode()
    print(agent, len(times), hashlib.sha256(content).hexdigest())
writes = json.loads((state/"writes.json").read_text())
assert list(map(int, read(f"/check/agent-b/{run}-b-progress").splitlines())) == writes
print("B fsync", len(writes))
