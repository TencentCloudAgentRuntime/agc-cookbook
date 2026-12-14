"""Check that a busy guest mount blocks release, then retry after stopping the writer."""
from concurrent.futures import ThreadPoolExecutor
from verify import create, pod_id, get, identity, event, text, RUN_ID
import time

a = create("a")
name = pod_id(a)
before = identity(get("pod", name))
with ThreadPoolExecutor(max_workers=1) as executor:
    active = executor.submit(a.commands.run, "cd /workspace && echo busy > " + RUN_ID + "-held && sleep 12")
    for _ in range(25):
        try:
            if text(a, RUN_ID + "-held") == "busy":
                break
        except Exception:
            pass
        time.sleep(.2)
    else:
        raise RuntimeError("writer did not start")
    try:
        result = a.kill()
    except Exception as exc:
        if "503" not in str(exc):
            raise
        event("busy_rejected", status=503)
    else:
        raise RuntimeError(f"Expected busy denial, got {result}")
    assert not active.done()
    assert identity(get("pod", name)) == before
    assert text(a, ".workspace-id") == "agent-a"
    active.result()
    assert a.kill()
    event("released_after_idle", pod=name, uid=before[0])
