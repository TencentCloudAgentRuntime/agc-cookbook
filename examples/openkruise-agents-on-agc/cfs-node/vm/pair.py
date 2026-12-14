"""Keep writing on B across A's pause, restore and final detach."""
import shlex
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from check import create, event, ident, lease, remember
from vm import external, run, snapshot

def main():
    ready = snapshot()
    b = create("b", 1)
    remember("b", b)
    before = ident(b.sandbox_id)
    assert before[0] in ready
    assert b.files.read("/workspace/.workspace-id").strip() == "agent-b"
    tag = secrets.token_hex(12)
    path = "/workspace/peer-" + tag
    stop = threading.Event()
    times = []

    def write():
        while not stop.is_set():
            value = tag + "-" + str(len(times))
            cmd = "import os; f=open(%r,'w'); f.write(%r); f.flush(); os.fsync(f.fileno()); f.close()" % (path,value)
            b.commands.run("python -c " + shlex.quote(cmd))
            assert b.files.read(path) == value
            times.append(time.time())
            stop.wait(.25)
        return value

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(write)
        try:
            for _ in range(50):
                if times or future.done():
                    break
                time.sleep(.2)
            assert times
            event("peer_started", node=before[1])
            run()
        finally:
            stop.set()
            value = future.result()
            external("agent-b", path, value)
            assert before == ident(b.sandbox_id)
            assert b.kill() and lease("b")["phase"] == "free"
            event("peer_released", same_container=True, independent_reader=True,
                  writes=len(times), completions=times)

if __name__ == "__main__":
    main()
