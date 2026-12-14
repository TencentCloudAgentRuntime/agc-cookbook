"""Issue two test-only Manager keys and write the adapter's ownership allowlist."""
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.request import Request, urlopen

from settings import NAMESPACE as NS
state = Path(sys.argv[1])
prefix = "agent" if len(sys.argv) > 2 and sys.argv[2] == "cfs" else "awv"
manager = os.environ.get("E2B_UPSTREAM", "http://127.0.0.1:18280")
os.umask(0o077)
assert not (state / "keys.json").exists()
admin = (state / "admin-key").read_text()
owners, keys = {}, {}
for agent in "ab":
    req = Request(manager + "/api-keys", method="POST",
                  headers={"Content-Type": "application/json", "X-API-Key": admin},
                  data=json.dumps({"name": f"{prefix}-e2b-{agent}", "teamName": NS}).encode())
    with urlopen(req, timeout=15) as response:
        key = json.load(response)["key"]
    keys[agent] = key
    owners[hashlib.sha256(key.encode()).hexdigest()] = f"{prefix}-{agent}"
(state / "keys.json").write_text(json.dumps(keys))
(state / "owners.json").write_text(json.dumps(owners))
