"""Keep an open file descriptor idle until the operator asks for a second read."""
import json
import os
from pathlib import Path
import time

record = Path.home() / "fd-sample.txt"
record.write_text("start-retained-descriptor\n")
with record.open("rb") as handle:
    assert handle.read(6) == b"start-"
    ready = Path("/tmp/agc-fd-ready.json")
    ready.write_text(json.dumps({"pid": os.getpid(), "offset": handle.tell()}))
    deadline = time.monotonic() + 1200
    while time.monotonic() < deadline:
        if Path("/tmp/agc-fd-continue").exists():
            data = {"pid": os.getpid(), "offset": handle.tell(), "tail": handle.read().decode()}
            Path("/tmp/agc-fd-result.json").write_text(json.dumps(data))
            break
        time.sleep(0.4)
