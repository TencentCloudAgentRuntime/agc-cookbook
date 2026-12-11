"""Constrain the upstream 1.2.0 Server and Gateway chart permissions to the lab namespace."""
import sys

import yaml


namespace, = sys.argv[1:]
for item in yaml.safe_load_all(sys.stdin):
    if item is None:
        continue
    kind = item["kind"]
    if kind == "ClusterRole":
        item["kind"] = "Role"
        item["metadata"]["namespace"] = namespace
        item["rules"] = [
            rule for rule in item["rules"]
            if not {"namespaces", "runtimeclasses"}.intersection(rule["resources"])
        ]
    elif kind == "ClusterRoleBinding":
        item["kind"] = "RoleBinding"
        item["metadata"]["namespace"] = namespace
        item["roleRef"]["kind"] = "Role"
    sys.stdout.write("---\n")
    yaml.safe_dump(item, sys.stdout, sort_keys=False)
