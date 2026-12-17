# Choose a CFS subdirectory when claiming a warm Cube with the E2B SDK

[简体中文](README_zh.md) · [OpenKruise Agents](../README.md) · [On-demand volume mounting](https://openkruise.io/kruiseagents/user-manuals/ondemand-volume-mount)

**Two Agents in one SandboxSet share a dynamically provisioned RWX volume.** An administrator creates one PVC. CFS CSI provisions the PV and Kubernetes binds it to the claim. The application backend calls `Sandbox.create()` with the stock E2B SDK, passing the same PV name and a different `subPath` for each Agent.

| Agent | `subPath` at claim time | Path inside the sandbox | Expected readback |
| --- | --- | --- | --- |
| A | `agents/agent-001` | `/workspace` | `A` |
| B | `agents/agent-002` | `/workspace` | `B` |

During warm-up, OpenKruise injects the storage tools and a CFS sidecar. The application sees an empty, read-only `/workspace`. At claim time, Manager joins the PV path with `subPath`. Existing directories mount directly. If a writable directory is missing, the sidecar creates it before mounting it. The application container sees only the requested subdirectory. The CLI verifies the mount source and access mode before reporting success.

```mermaid
flowchart LR
  SDK["Application backend · E2B SDK"] -->|"pvName + subPath"| M["Stock Manager"]
  subgraph Pod["Warm Cube"]
    CLI["envd runs sandbox-runtime-storage"] --> B["cfs-bridge"]
    B --> D["CFS CSI Node"]
    B -->|"Attach subdirectory"| W["Application container /workspace"]
  end
  M --> CLI
  D -->|"NFSv3 / v4"| F["CFS · agents/agent-001"]
```

## 1. Check the environment

- Use OpenKruise Agents v0.6.0 and `agent-runtime:v0.3.0`. Enable Manager authentication and grant Manager permission to read PVs. This example uses the envd CLI. The plugin does not support the Runtime TLS Storage API. If your cluster uses Runtime TLS, leave it enabled and use a separate test environment.
- Use a dedicated Kubernetes 1.29+ test cluster with native sidecars and the `cube` RuntimeClass. Cubes need access to the CFS mount target on the ports required by the selected NFS version. The security policy must allow the sidecar capabilities shown below and the `open_tree`, `unshare`, `setns`, `move_mount` and `statx` system calls.
- Install the CFS CSI add-on for dynamic provisioning.
- Check that the warm pool nodes can pull the `sandbox-runtime-storage:v0.1.2` image below (`linux/amd64`). It contains the storage CLI and `cfs-bridge`. The [upstream chart](https://openkruise.io/kruiseagents/installation) includes only the `agent-runtime` and `traffic-proxy` injection templates. Step 3 adds `data.csi` separately.

Use one Bash session with kubectl and jq on the admin host. The commands and script use the current kubectl context. Set the namespace and StorageClass for your cluster. Stop if a command fails. The control plane and warm pool share a namespace.

```bash
export NAMESPACE=sandbox-system
export CFS_SC=cfs
export STORAGE_IMAGE=ccr.ccs.tencentyun.com/agc-cookbook/sandbox-runtime-storage:v0.1.2
demo_kubectl() { kubectl -n "$NAMESPACE" "$@"; }
demo_kubectl get runtimeclass cube
demo_kubectl get storageclass "$CFS_SC" -o yaml
demo_kubectl get deploy,svc
demo_kubectl get cm sandbox-injection-config -o json | jq '.data | keys'
demo_kubectl get deploy sandbox-manager -o json |
  jq '.spec.template.spec.containers[] | select(.name=="controller") |
      [.env[]? | select(.name=="DYNAMIC_STORAGE_DRIVER_LIST")]'
```

Check that `DYNAMIC_STORAGE_DRIVER_LIST` on Manager includes `com.tencent.cloud.csi.cfs`. If other drivers are already configured, append the CFS driver to the comma-separated list in the existing configuration and wait for the rollout. **Run the following commands only if the variable is unset.** Adjust the Deployment and container names as needed.

```bash
demo_kubectl set env deployment/sandbox-manager --containers=controller --overwrite=false \
  DYNAMIC_STORAGE_DRIVER_LIST=com.tencent.cloud.csi.cfs
demo_kubectl rollout status deployment/sandbox-manager
```

## 2. Create a PVC and look up the dynamically provisioned PV

Use a [CFS StorageClass](https://www.tencentcloud.com/document/product/457/36154) with dynamic provisioning. You can provision a subdirectory on an existing CFS instance. The bound PV must use the `com.tencent.cloud.csi.cfs` driver with NFSv3 or NFSv4. Choose `Immediate`. The warm Pod does not reference the PVC directly, so it cannot trigger `WaitForFirstConsumer`.

**Check the cost and reclaim policy before creating the PVC.** The provisioner may create a billable CFS instance. We recommend `Retain`. If you already have a dedicated `cfs-shared` claim, skip creation and check the binding below.

```bash
demo_kubectl create -f - <<EOF
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: cfs-shared
  namespace: $NAMESPACE
spec:
  storageClassName: "$CFS_SC"
  accessModes: [ReadWriteMany]
  resources:
    requests:
      storage: 10Gi
EOF
```

Wait for the PVC to become `Bound` and read the actual PV name from `spec.volumeName`. Save the printed `export` command for the application backend in step 5. It contains the actual mount address and volume identifiers. Redact it before sharing logs.

```bash
demo_kubectl wait pvc/cfs-shared --for=jsonpath='{.status.phase}'=Bound --timeout=5m
CFS_PV=$(demo_kubectl get pvc cfs-shared -o jsonpath='{.spec.volumeName}')
pv=$(demo_kubectl get pv "$CFS_PV" -o json)
jq '.spec | {storageClassName, persistentVolumeReclaimPolicy,
  driver: .csi.driver, fsType: .csi.fsType, vers: .csi.volumeAttributes.vers,
  hasCustomOptions: (((.mountOptions // []) | length) > 0 or (.csi.volumeAttributes.options // "") != ""),
  hasPublishSecret: (.csi.nodePublishSecretRef != null)}' <<< "$pv"

CFS_HOST=$(jq -er '.spec.csi.volumeAttributes.host' <<< "$pv")
CFS_FSID=$(jq -er '.spec.csi.volumeAttributes |
  if .vers == "3" then (.fsid | select(length > 0)) // error("NFSv3 requires fsid")
  elif .vers == "4" then ""
  else error("expected CFS vers 3 or 4") end' <<< "$pv")
PV_ROOT=$(jq -er '.spec.csi.volumeAttributes.path // "/"' <<< "$pv")
CFS_BASE="${PV_ROOT%/}/agents"
export PV_ROOT CFS_PV CFS_HOST CFS_BASE CFS_FSID
printf 'export CFS_PV=%q CFS_HOST=%q CFS_BASE=%q CFS_FSID=%q\n' "$CFS_PV" "$CFS_HOST" "$CFS_BASE" "$CFS_FSID"
```

If the claim stays `Pending`, inspect the events with `demo_kubectl describe pvc cfs-shared`. Once it binds, check the PV driver and protocol and confirm the following settings.

- For NFSv3 (`vers: "3"`), set `CFS_FSID` to the PV’s `fsid`. For NFSv4 (`vers: "4"`), leave `CFS_FSID` empty.
- `host` is a single IPv4 address and `fsType` is empty or `nfs`.
- `spec.csi.nodePublishSecretRef` is unset and there are no custom `options` or `mountOptions`.

Manager defaults to `/` when the PV omits `path`. For example, if the PV path is `/team`, then `CFS_BASE` is `/team/agents` and Agent A selects `/team/agents/agent-001`. The driver adds the FSID prefix for NFSv3. Leave it out of `CFS_BASE` and `subPath`.

**No need to pre-create Agent directories.** Configure the [CFS permission group](https://www.tencentcloud.com/document/product/582/10951) for the source IPs of the sandboxes. CFS must allow the sidecar to create directories and change ownership. The PV root must be owned by root and accessible only to trusted administrators and storage components. On a dynamically provisioned root with mode `0777`, the sidecar can create only the fixed `agents` directory at that level. The `agents` directory and all parents below it must be root-owned with no group or other write access.

Step 3 sets `CFS_CREATE_ROOT` to the PV root and grants the sidecar `CHOWN`. Only when a writable mount reports a missing directory does the sidecar temporarily mount that root in its own mount namespace and create the missing directories. The new workspace gets owner `CFS_CREATE_OWNER` (`1000:1000` here) and mode `0700`. The sidecar confirms the temporary mount is gone before mounting the requested subdirectory. Existing data and permissions stay intact. Read-only claims never create directories.

## 3. Add the csi template to sandbox-injection-config

See [cfs-injection.patch.yaml](cfs-injection.patch.yaml) for the full ConfigMap patch. If you use the script below, you can skip downloading and applying the YAML.

Run these commands from this guide’s directory or save [cfs-injection.sh](cfs-injection.sh) in your current directory first. The script uses the cluster, image and volume settings from steps 1 and 2. It adds only `data.csi` and stops if the key already exists.

```bash
demo_dir=$(mktemp -d)
bash cfs-injection.sh install "$demo_dir"
```

On success, the script lists the images for `install-cfs-cli` and `cfs-node`. Keep the printed `demo_dir` path and its contents for rollback in step 6. Only new Pods receive the two containers.

**Manual installation (optional).** Create `demo_dir` as shown above and skip the install script. In the YAML, replace `CFS_HOST`, `CFS_PV` and `CFS_BASE` with the values from step 2. Set `CFS_CREATE_ROOT` to `PV_ROOT`, removing the trailing slash unless the path is `/`. For NFSv3, also add `CFS_FSID` to `cfs-node.env`.

The following command replaces all of `data.csi`. First confirm that the key is absent. Keep `installed.json` for rollback in step 6.

```bash
demo_kubectl patch cm sandbox-injection-config --type=merge \
  --patch-file cfs-injection.patch.yaml -o json > "$demo_dir/installed.json"
```

## 4. Create a pool with two warm replicas

Use a dedicated `python-sandbox` template with both `agent-runtime` and `csi`. Keep `restartPolicy: Never` and make sure the application handles SIGTERM so the sidecar has time to unmount the workspace.

```bash
demo_kubectl create -f - -o json > "$demo_dir/pool.json" <<EOF
apiVersion: agents.kruise.io/v1alpha1
kind: SandboxSet
metadata:
  name: python-sandbox
  namespace: $NAMESPACE
spec:
  replicas: 2
  runtimes:
  - name: agent-runtime
  - name: csi
  template:
    metadata:
      labels:
        app.kubernetes.io/name: python-sandbox
    spec:
      runtimeClassName: cube
      restartPolicy: Never
      automountServiceAccountToken: false
      terminationGracePeriodSeconds: 40
      containers:
      - name: sandbox
        image: docker.io/library/python:3.12-slim
        imagePullPolicy: IfNotPresent
        command: ["python", "-c", "import signal,sys; signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); signal.pause()"]
        securityContext:
          allowPrivilegeEscalation: false
          capabilities:
            drop: ["SYS_ADMIN", "SYS_PTRACE", "NET_RAW"]
        readinessProbe:
          tcpSocket:
            port: 49983
          periodSeconds: 2
        resources:
          requests:
            cpu: "1"
            memory: 1Gi
          limits:
            cpu: "1"
            memory: 1Gi
EOF
```

```bash
demo_kubectl wait sandboxset/python-sandbox \
  --for=jsonpath='{.status.availableReplicas}'=2 --timeout=180s
demo_kubectl get pods -l agents.kruise.io/sandbox-pool=python-sandbox \
  -o custom-columns='POD:.metadata.name,UID:.metadata.uid,INIT:.spec.initContainers[*].name'
```

Record the warm Pod names and UIDs. Follow their logs in the admin terminal while running the example on the backend. Press Ctrl+C after confirming the unmounts. This command follows only the Pods that match when it starts. Use your cluster logging system for any replacement Pods.

```bash
demo_kubectl logs -f -l agents.kruise.io/sandbox-pool=python-sandbox \
  -c cfs-node --prefix --tail=-1
```

## 5. Claim sandboxes from the application backend

On a backend that can reach Manager and Gateway, run the `export` command printed in step 2 and set these two URLs.

| Environment variable | Service | Example URL |
| --- | --- | --- |
| `E2B_API_URL` | Stock Manager | `http://sandbox-manager.sandbox-system.svc:8080` |
| `E2B_SANDBOX_URL` | Gateway | `http://sandbox-gateway.sandbox-system.svc:7788` |

**Prepare a team API key.** For an interactive run, enter the key issued by OpenKruise Manager when prompted. Your input stays hidden. For automation, supply `E2B_API_KEY` through a secret manager. The `export` command in step 2 sets only the storage parameters.

For your first key, ask an administrator to call Manager’s [`POST /api-keys`](https://openkruise.io/kruiseagents/user-manuals/api-keys-and-teams) with `{"name":"cfs-demo","teamName":"sandbox-system"}`. Set `teamName` to the namespace of the SandboxSet. Use the `key` from the response and keep the admin key on the management side.

**Allow only a trusted backend to claim sandboxes.** This example uses two dedicated test directories. In your application, verify that the authenticated user owns the Agent and reserve its directory exclusively before requesting a mount. Include the mount configuration in every claim and prevent end users from calling Manager directly. The plugin restricts the PV and directory range. It does not enforce tenant isolation.

Save the example as `test-pv-inject.py` and run `uv run test-pv-inject.py` to use `e2b==2.50.0`, which is compatible with Manager v0.6.0.

```python
# /// script
# dependencies = ["e2b==2.50.0"]
# ///

import json
import os
import secrets
import sys
from contextlib import ExitStack
from getpass import getpass
from e2b import Sandbox

pv = os.environ["CFS_PV"]
fsid = os.getenv("CFS_FSID")
fs_type = "nfs" if fsid else "nfs4"
prefix = f"/{fsid}" if fsid else ""
source = f"{os.environ['CFS_HOST']}:{prefix}{os.environ['CFS_BASE']}"
folders = {"a": "agent-001", "b": "agent-002"}

api_key = os.getenv("E2B_API_KEY", "").strip()
if not api_key and sys.stdin.isatty():
    api_key = getpass("OpenKruise team API key: ").strip()
if not api_key:
    raise SystemExit("Set E2B_API_KEY to the Manager key for the SandboxSet namespace.")

def claim(agent):
    return Sandbox.create(
        template="python-sandbox",
        api_url=os.environ["E2B_API_URL"],
        sandbox_url=os.environ["E2B_SANDBOX_URL"],
        api_key=api_key,
        metadata={
            "e2b.agents.kruise.io/create-on-no-stock": "false",
            "e2b.agents.kruise.io/csi-volume-config": json.dumps([{
                "pvName": pv, "mountPath": "/workspace",
                "subPath": f"agents/{folders[agent]}", "readOnly": False,
            }]),
        },
        timeout=300, request_timeout=45,
    )

probe = "/workspace/check-" + secrets.token_hex(8)
with ExitStack() as cleanup:
    a = claim("a")
    cleanup.callback(a.kill)
    b = claim("b")
    cleanup.callback(b.kill)
    for agent, sandbox in [("a", a), ("b", b)]:
        mount = sandbox.commands.run(
            "awk '$5==\"/workspace\" && / - nfs4? / {print}' /proc/self/mountinfo"
        ).stdout.splitlines()
        if len(mount) != 1 or f" - {fs_type} {source}/{folders[agent]} " not in mount[0]:
            raise RuntimeError("unexpected CFS mount")
    for sandbox, value in [(a, "A"), (b, "B")]:
        sandbox.commands.run(f"set -C; echo {value} > {probe} && sync {probe}")
    for sandbox, value in [(a, "A"), (b, "B")]:
        result = sandbox.commands.run(f"cat {probe}").stdout.strip()
        if result != value:
            raise RuntimeError("workspace mismatch")
        print(sandbox.sandbox_id, result)
    for sandbox in (a, b):
        sandbox.commands.run(f"rm -- {probe}")
```

Set `pvName` to the PV name bound to the PVC. The `subPath` is relative to the PV path. The example checks both mount sources, writes the same filename in each workspace and reads back `A` and `B` respectively. A claim fails if the pool has no available sandbox.

## 6. Verify release and roll back

Use each sandbox ID returned by the SDK to identify the Pod that served the claim. For a short ID, look up the corresponding Pod name in the Manager logs. Long IDs use the form `<namespace>--<pod-name>`. For each Pod UID, check the `cfs-node` logs for both `published pod=<UID>` and `unpublished pod=<UID>`. The second claim may use a newly replenished Pod.

A successful `kill()` call or a missing Pod alone cannot confirm an unmount. If release logs are missing, the sidecar restarts or a node becomes unreachable, keep the directory reserved. Verify that the previous writer has stopped and that its mounts are gone before reassigning the directory.

Stop new claims, confirm that all workspaces have been unmounted and check that no other pool depends on this template. Remove only the dedicated pool created in step 4.

```bash
(
  set -euo pipefail
  uid=$(jq -er '.metadata.uid' "$demo_dir/pool.json")
  test "$uid" = "$(demo_kubectl get sandboxset python-sandbox -o jsonpath='{.metadata.uid}')"
  demo_kubectl delete sandboxset python-sandbox --cascade=foreground --wait
)
```

Once the pool is gone, or if you never created it, undo the injection from step 3. This removes `data.csi` only if the ConfigMap UID and the template still match the installation record. The other templates, PV, PVC and application data remain intact.

```bash
bash cfs-injection.sh rollback "$demo_dir"
```

If you registered the driver solely for this test, check for other users before restoring Manager’s original environment settings. The CFS instance may continue to incur charges after rollback. Keep the PVC to retain the data. Check the PV reclaim policy and backups before decommissioning storage.

**Validation scope.** On Cube, we reused a dynamically provisioned Tencent Cloud CFS NFSv3 volume. We verified that two warm sandboxes mounted their respective subdirectories, independently read and wrote files with the same name, and unmounted both workspaces. With `v0.1.2`, we also verified that the sidecar created a missing directory and a second sandbox read the original file after the first sandbox was released. We tested NFSv4 on the default K3s runtime and Cube using a pre-created PV and an NFS-Ganesha export.
