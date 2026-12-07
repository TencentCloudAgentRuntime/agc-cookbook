import json
import os
import subprocess
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

namespace, port = sys.argv[1:]
origin = f"http://127.0.0.1:{int(port)}"
scope = ["kubectl", "-n", namespace]
gateway = "deploy/openclaw"
if os.getenv("OPENCLAW_LIFECYCLE") == "checkpoint":
    selector = ["pod", "-l", "app=openclaw"]
    subprocess.run(
        [*scope, "wait", "--for=condition=Ready", *selector, "--timeout=330s"],
        check=True,
    )
    pods = subprocess.check_output(
        [*scope, "get", *selector, "-o", "name"], text=True
    ).splitlines()
    if len(pods) != 1:
        raise SystemExit("Expected one ready OpenClaw Pod in the checkpoint namespace.")
    gateway = pods[0]
else:
    subprocess.run(
        [
            "kubectl",
            "-n",
            namespace,
            "rollout",
            "status",
            "deploy/openclaw",
            "--timeout=330s",
        ],
        check=True,
    )
subprocess.run(
    [
        "kubectl",
        "-n",
        namespace,
        "rollout",
        "status",
        "deploy/openclaw-access",
        "--timeout=150s",
    ],
    check=True,
)
dashboard = [
    "kubectl",
    "-n",
    namespace,
    "exec",
    gateway,
    "-c",
    "gateway",
    "--",
    "node",
    "/app/dist/index.js",
    "dashboard",
    "--json",
]
for attempt in range(6):
    result = subprocess.run(dashboard, check=False, capture_output=True, text=True)
    if result.returncode == 0:
        break
    if attempt == 5:
        raise SystemExit(
            result.stderr.strip() or "OpenClaw could not issue a browser pairing link."
        )
    time.sleep(5)

response = json.loads(result.stdout)
if not response.get("browserUrl"):
    raise SystemExit("OpenClaw did not issue a one-time browser pairing link.")
source = urlsplit(response["browserUrl"])
fragment = dict(parse_qsl(source.fragment))
if "bootstrapToken" not in fragment:
    raise SystemExit("Missing browser bootstrap in the OpenClaw response.")
fragment["gatewayUrl"] = f"ws://127.0.0.1:{port}"
local = urlsplit(origin)
url = urlunsplit(
    (local.scheme, local.netloc, source.path, source.query, urlencode(fragment))
)
print(
    "Open this private, one-time URL in your browser after port-forward starts. Do not share it.",
    flush=True,
)
print(url, flush=True)
subprocess.run(
    [
        "kubectl",
        "-n",
        namespace,
        "port-forward",
        "--address",
        "127.0.0.1",
        "deploy/openclaw-access",
        f"{port}:18800",
    ],
    check=True,
)
