#!/usr/bin/env python3
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import sys
import time
import urllib.error
import urllib.request

from deploy import APP, HERE, ORIGIN, PULL, RUN, kube

os.umask(0o077)
state_dir = HERE / ".state" / APP
state_dir.mkdir(parents=True, exist_ok=True)
state_file = state_dir / "state.json"
login_file = state_dir / "admin.json"
if not login_file.exists():
    user = {"email": "paperclip-agc-demo@example.invalid", "password": secrets.token_urlsafe(32)}
    login_file.write_text(json.dumps(user))
login = json.loads(login_file.read_text())
state = json.loads(state_file.read_text()) if state_file.exists() else {}
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
fixture_path = "/paperclip/fixture-workspace"
plugin_path = os.getenv("PAPERCLIP_PLUGIN_PATH", "/opt/paperclip/node_modules/@paperclipai/plugin-kubernetes")


def api(path, method="GET", body=None, expected=(200, 201, 204)):
    request = urllib.request.Request(
        ORIGIN + "/api" + path, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Origin": ORIGIN},
    )
    try:
        with client.open(request, timeout=95) as response:
            raw = response.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as error:
        if error.code in expected:
            return {}
        raise RuntimeError(f"{method} {path} returned HTTP {error.code}") from error


def remember(key, value):
    state[key] = value
    temporary = state_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(state))
    temporary.replace(state_file)
    return value


def signin():
    if not state.get("admin"):
        api("/auth/sign-up/email", "POST", {"name": "AGC Cookbook", **login}, expected=(200, 201, 409, 422))
    api("/auth/sign-in/email", "POST", login)
    if not state.get("admin"):
        api("/bootstrap/claim", "POST", {}, expected=(200, 201, 409))
        remember("admin", True)
    print(f"Admin credentials are saved locally in {login_file}", flush=True)


def sandbox_config():
    image = os.environ["RUNTIME_IMAGE"]
    config = {
        "provider": "kubernetes", "backend": "sandbox-cr", "inCluster": True, "runtimeClassName": "cube",
        "adapterType": "opencode_local",
        # A documentation-only CIDR avoids the plugin's default public IPv4 policy.
        "egressAllowCidrs": ["192.0.2.20/32"],
        "adapters": [{"adapterType": "opencode_local", "runtimeImage": image,
                      "probeCommand": ["paperclip-opencode", "--version"]}],
    }
    # The plugin expects a prefix followed by a company slug to derive the tenant.
    prefix, separator, slug = RUN.rpartition("-")
    if not separator:
        raise SystemExit("PAPERCLIP_RUN_NAMESPACE needs a prefix and a slug separated by a hyphen.")
    config.update(namespacePrefix=f"{prefix}-", companySlug=slug)
    if os.getenv("REGISTRY_AUTH_FILE"):
        config["imagePullSecrets"] = [PULL]
    return config


def opencode_config():
    return {
        "autoupdate": False, "model": "agc/agc-smoke", "small_model": "agc/agc-smoke",
        "provider": {"agc": {"name": "AGC smoke model", "npm": "@ai-sdk/openai-compatible", "options": {
            "baseURL": f"http://paperclip-smoke-model.{APP}.svc.cluster.local:8080/v1", "apiKey": "fixture-only",
        }, "models": {"agc-smoke": {"name": "AGC deterministic smoke", "tool_call": True,
                                    "limit": {"context": 32768, "output": 1024}}}}},
        "permission": {"webfetch": "deny", "websearch": "deny", "external_directory": "deny"},
    }


def configure():
    if "company" not in state:
        remember("company", api("/companies", "POST", {"name": "AGC Cookbook"})["id"])
    company = state["company"]
    api("/instance/settings/experimental", "PATCH", {"enableEnvironments": True, "enableIsolatedWorkspaces": True})
    if "plugin" not in state:
        api("/plugins/install", "POST", {"packageName": plugin_path, "isLocalPath": True})
        remember("plugin", True)
    if "environment" not in state:
        environment = api(f"/companies/{company}/environments", "POST",
                          {"name": "AGC Cube per Run", "driver": "sandbox", "config": sandbox_config()})
        remember("environment", environment["id"])
    if not state.get("environment_probed"):
        probe = api(f"/environments/{state['environment']}/probe", "POST", {})
        if not probe.get("ok"):
            raise RuntimeError(f"Sandbox environment probe failed: {probe.get('summary', 'see Paperclip')}")
        remember("environment_probed", True)
    if "agent" not in state:
        agent = api(f"/companies/{company}/agents", "POST", {
            "name": "AGC OpenCode", "adapterType": "opencode_local", "runner": "legacy",
            "defaultEnvironmentId": state["environment"], "adapterConfig": {
                "command": "paperclip-opencode", "model": "agc/agc-smoke", "env": {
                    "OPENCODE_CONFIG_CONTENT": json.dumps(opencode_config()),
                    "PAPERCLIP_OPENCODE_SMALL_MODEL": "agc/agc-smoke",
                    "OPENCODE_DISABLE_MODELS_FETCH": "true",
                    "OPENCODE_DISABLE_DEFAULT_PLUGINS": "true",
                },
            }, "runtimeConfig": {"heartbeat": {"enabled": False}},
        })
        remember("agent", agent["id"])
    if "project" not in state:
        seed = """set -eu
mkdir -p "$1"
cd "$1"
if [ ! -d .git ]; then
  git init -q
  printf '%s\n' 'exports.sum = (a, b) => a - b;' > sum.cjs
  printf '%s\n' "const test = require('node:test');" "const assert = require('node:assert/strict');" \
    "const { sum } = require('./sum.cjs');" "test('adds two numbers', () => assert.equal(sum(19, 23), 42));" > sum.test.cjs
  git add sum.cjs sum.test.cjs
  git -c user.name='AGC Cookbook' -c user.email=fixture@example.invalid commit -qm 'Seed fixture'
fi
"""
        kube("-n", APP, "exec", "deploy/paperclip-server", "--", "sh", "-c", seed, "sh", fixture_path)
        project = api(f"/companies/{company}/projects", "POST", {
            "name": "Cube task demo", "workspace": {"name": "Fixture project", "cwd": fixture_path,
                                                  "sourceType": "local_path", "isPrimary": True},
        })
        remember("project", project["id"])


def runs():
    return api(f"/companies/{state['company']}/heartbeat-runs?limit=20&agentId={state['agent']}")


def watch_objects(kind, run_id):
    args = ["-n", RUN, "get", kind, "-l", f"paperclip.io/run-id={run_id}", "-o", "json"]
    rows = kube(*args, capture_output=True)
    return json.loads(rows.stdout)["items"]


def smoke():
    selector = os.getenv("PAPERCLIP_SMOKE_CASE", "first").lower()
    if selector not in ("first", "second"):
        raise SystemExit("PAPERCLIP_SMOKE_CASE must be first or second.")
    key = f"issue_{selector}"
    marker = f"PAPERCLIP_AGC_{selector.upper()}_42"
    if previous := state.get(f"result_{selector}"):
        print(f"Previously verified Run {previous['run']} with marker {previous['marker']}.")
        return
    if key not in state:
        issue = api(f"/companies/{state['company']}/issues", "POST", {
            "title": f"AGC smoke {selector}", "projectId": state["project"], "assigneeAgentId": state["agent"], "status": "todo",
            "description": f"Repair the addition fixture. Run node --test sum.test.cjs, then save the marker {marker} in result.txt and report the test result.",
        })
        remember(key, issue["id"])
        print(f"{issue['identifier']} {issue['id']}", flush=True)

    deadline = time.monotonic() + 380
    receipts = state.setdefault("pods", {})
    while time.monotonic() < deadline:
        relevant = [row for row in runs() if row.get("issueId") == state[key]]
        for row in relevant:
            run_id = row["id"]
            if run_id not in receipts:
                for node in watch_objects("pods", run_id):
                    if node["spec"].get("runtimeClassName") == "cube":
                        receipts[run_id] = node["metadata"]["uid"]
                        remember("pods", receipts)
                        print(f"Run {run_id} uses Cube Pod {node['metadata']['name']} (UID {receipts[run_id]})", flush=True)
            if row["status"] != "succeeded":
                continue
            log = api(f"/heartbeat-runs/{run_id}/log").get("content", "")
            if run_id not in receipts or marker not in log or "pass 1" not in log:
                raise RuntimeError(f"Run {run_id} succeeded without all expected Cube/tool evidence.")
            output = kube("-n", APP, "exec", "deploy/paperclip-server", "--", "cat",
                          f"{fixture_path}/result.txt", capture_output=True, text=True).stdout.strip()
            if output != marker:
                raise RuntimeError(f"Workspace result differs from {marker}.")
            if watch_objects("pods,sandboxes,secrets", run_id):
                continue
            if selector == "second" and state.get("result_first", {}).get("podUid") == receipts[run_id]:
                raise RuntimeError("Second Run unexpectedly used the first Cube UID.")
            api(f"/issues/{state[key]}", "PATCH", {"status": "done"})
            remember(f"result_{selector}", {"run": run_id, "podUid": receipts[run_id], "marker": marker})
            print(f"Run {run_id} succeeded, {marker} restored, and Run resources were removed. Issue marked done.")
            return
        time.sleep(4)
    raise SystemExit("Task did not meet all checks within 380 seconds. Run make status and inspect the Run logs.")


if __name__ == "__main__":
    signin()
    if len(sys.argv) == 2 and sys.argv[1] == "status":
        if "agent" not in state:
            raise SystemExit("Run make run to set up the first test before checking its status.")
        for run in runs():
            print(run["id"], run["status"], run.get("errorCode") or "", run.get("issueId") or "")
    else:
        configure()
        smoke()
