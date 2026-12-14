"""Operator-only retry after inspection, with the original PV binding."""
import json
import os
import sys
import adapter as a

a.BINDING = a.binding()
a.active.update(json.loads(a.LEASES.read_text()))
for agent in sys.argv[1:]:
    if agent not in ("a", "b"):
        raise ValueError("Pass a or b")
    entry = a.active[agent]
    if (entry["agent"] != agent or entry["sid"] != a.NAMESPACE + "--" + entry["name"]
            or not a.re.fullmatch("workspace-pool-[a-z0-9]+", entry["name"])):
        raise ValueError("Inspect lease")
    a.release(os.environ["E2B_API_KEY"], agent)
