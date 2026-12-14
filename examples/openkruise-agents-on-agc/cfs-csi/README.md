# Alternative · Claim through Manager with CFS CSI inside each Cube

[简体中文](README_zh.md) · [Main guide](../README.md) · [CSI injection template](cfs-csi.template.json) · [SandboxSet](sandboxset.yaml) · [Recorded evidence](validation.json) · [Recommended · node-level CFS CSI](../cfs-node/README.md)

Two Agents share one SandboxSet and one Tencent Cloud File Storage (CFS) filesystem. The backend selects `agent-a` or `agent-b` at claim time. Both applications use `/workspace`. Files survive sandbox release.

```mermaid
flowchart LR
  Cloud["Tencent Cloud CFS API"] -->|"File system + VPC → mount target"| PV["Static CSI PV"]
  PV --> M
  App["Trusted backend · E2B SDK"] -->|"Template + PV + subPath"| M["Manager"]
  M -->|"Claim and mount"| Pool["cfs-pool · Two Cubes"]
  Pool --> A["Cube A · cfs-node"]
  Pool --> B["Cube B · cfs-node"]
  A -->|"NFSv4"| DA["Same CFS /agent-a"]
  B -->|"NFSv4"| DB["Same CFS /agent-b"]
  App -->|"Commands and files"| G["Gateway"]
  G --> A
  G --> B
```

**Where CSI runs.** The [bridge](bridge.go) launches Tencent Cloud's `csi-tencentcloud-cfs` v2.0.6 Node service in the `cfs-node` container inside each Cube. This path does not require a cluster-wide CFS `CSIDriver` registration. For the managed DaemonSet see [node CFS CSI](../cfs-node/README.md).

| Stage | How storage is accessed |
| --- | --- |
| Preparation and independent verification | Operator Pods access the same Tencent Cloud CFS export via `spec.nfs` |
| Configuration and warm pool | A static `spec.csi` PV describes the mount target. Each Cube starts its CSI Node service |
| Claim and release | `NodePublishVolume` publishes the assigned directory. After guest detach, `NodeUnpublishVolume` runs before sandbox release |

Use the Manager directly with `cfs-pool` and `e2b.agents.kruise.io/csi-volume-config`. The [local adapter shown in the video](../cfs-subpath/README.md) uses `workspace-pool` and `x-mounts`. Keep these labs and their release flows separate.

**Prerequisites.** Use a dedicated, trusted AGC test environment with an existing Cube-compatible OpenKruise Agents control plane and E2B access. The public v0.6.0 chart lacks this injection template. The SDK stays unmodified. This lab requires a custom provider and mount helper. Shared UIDs and directory selection do not establish hostile tenant isolation.

## ① Prepare Tencent Cloud CFS and two directories

### 1.1 Create or select a filesystem

In the [Tencent Cloud CFS console](https://console.cloud.tencent.com/cfs), select the AGC region. Use an empty dedicated test filesystem or provision one, which incurs cloud charges. CFS provides storage over NFSv4. You do not need to run an NFS server.

| Console operation | Settings |
| --- | --- |
| Create a permission group | Allow read/write only from the seed node and the two actual Cube sources. Grant the seed client permission to create directories and change ownership during initialization only |
| Create a filesystem | Select Standard (`SD`), NFS, a VPC and subnet reachable from AGC, and the dedicated permission group |
| Inspect mount targets | Wait for availability. Record the region, filesystem ID and mount target VPC ID |

Allow about two minutes for NFSv4 permission group changes to propagate. See the [CFS Linux guide](https://cloud.tencent.com/document/product/582/11523) and [permission groups](https://cloud.tencent.com/document/product/582/10951).

### 1.2 Resolve the mount target on the administrator machine

Use two Ready AMD64 Cube nodes with native sidecars, shared Pod PID namespaces and NFSv4 support. The seed node also needs Kubernetes NFS volume support. Install Bash, Git, tar, Go 1.25.9, Python 3.12, kubectl and jq. Ensure access to GitHub, Go dependencies and the pinned images. You need PV, Pod, ConfigMap, Deployment, SandboxSet and Pod exec privileges.

Use one Bash session. Replace the context and namespace below.

```bash
# With a full checkout, go directly to examples/openkruise-agents-on-agc/cfs-csi
git clone --depth 1 --filter=blob:none --sparse https://github.com/TencentCloudAgentRuntime/agc-cookbook.git
git -C agc-cookbook sparse-checkout set examples/openkruise-agents-on-agc/cfs-csi
cd agc-cookbook/examples/openkruise-agents-on-agc/cfs-csi
kubectl config get-contexts
export KUBE_CONTEXT=my-agc-context
export NAMESPACE=sandbox-system
source client.sh
k get nodes -L kubernetes.io/hostname,agc.cloud.tencent.com/cube-ready
k get deploy,svc
```

Check that Controller, Manager and Gateway are ready. Use long sandbox IDs (`enableShortSandboxId: false`) in `namespace--pod` form. Check that `sandbox-injection-config` includes `agent-runtime` with `envd-volume`. Set `PYIMAGE` and `CFS_IMAGE` before proceeding if you mirror the pinned images.

Inject `TENCENTCLOUD_SECRET_ID` and `TENCENTCLOUD_SECRET_KEY` through a credential manager. Temporary credentials also require `TENCENTCLOUD_SESSION_TOKEN`. Only `cfs:DescribeCfsFileSystems` and `cfs:DescribeMountTargets` are used. Keep credentials out of scripts, Kubernetes resources and E2B requests. Replace the example values with your cloud settings.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install 'tencentcloud-sdk-python-cfs==3.1.218'
export TENCENTCLOUD_REGION=ap-singapore
export CFS_FS_ID=cfs-example
export CFS_VPC_ID=vpc-example
python3 cloud_cfs.py
python3 cloud_cfs.py --cached
```

[cloud_cfs.py](cloud_cfs.py) checks storage type, protocol and status. It requires exactly one available mount target in the selected VPC. Verify the cached private IPv4 against the console. Subsequent scripts load `CFS_SERVER` from the local `.build/cloud-cfs.json`. The cache contains resource IDs and the mount address. Keep it private. Cloud credentials are no longer needed after this check.

### 1.3 Seed the workspaces

Use distinct hostname labels. Set both confirmations only for an empty filesystem and dedicated control plane.

```bash
export CFS_NODE=node-a
export CFS_TARGET_NODE=node-b
export CONFIRM_EMPTY_CFS=yes
export CONFIRM_DEDICATED_MANAGER=yes
bash 01-prepare.sh
k logs cfs-lab-seed
```

Expect `seeded`. A temporary Pod creates `/agent-a` and `/agent-b` with owner 1000:1000, mode 0750 and distinct `.workspace-id` markers. Preserve the backup in `.build/before.json`. The `k` function in `client.sh` selects your context and namespace.

## ② Bind the PV and PVC

The Manager needs PV read access. Both Agents refer to the same PV in the SDK request. See the [reference YAML](cfs-pv-pvc.yaml).

| Setting | Value |
| --- | --- |
| PV and PVC | `pv-cfs-workspace` and `cfs-shared` |
| Driver | `com.tencent.cloud.csi.cfs` |
| Attributes | Cloud mount IPv4, root path `/` and version string `4` |
| Binding | ReadWriteMany, Retain, 10Gi declared capacity without per-Agent quotas |

```bash
bash 02-storage.sh
k get pv pv-cfs-workspace
k get pvc cfs-shared
k get pv pv-cfs-workspace -o json | jq '.spec.csi'
```

The script generates `.build/storage.json` and runs a server-side dry run before creation. Check both objects are Bound and the host matches CFS. The workspace remains unmounted until claim time.

<a id="cfs-csi"></a>

## ③ Configure CFS CSI injection

### 3.1 Inspect the template

Inspect [cfs-csi.template.json](cfs-csi.template.json) before changing the control plane.

```bash
jq '.mainContainer' cfs-csi.template.json
jq '.csiSidecar[] | {name,image,securityContext}' cfs-csi.template.json
jq '.volume' cfs-csi.template.json
```

| Template field | Purpose |
| --- | --- |
| `mainContainer.volumeMounts` | Mount `cfs-root` at `/run/csi/mount-root` in the workload |
| `csiSidecar[0]` | `install-cfs-cli` reassembles and verifies the storage tool and installs the bridge |
| `csiSidecar[1]` | `cfs-node` runs `/tool/bridge serve` with restart policy Always and starts the official driver |
| `volume` | Two emptyDir volumes for the tool and mount slot, and a projected volume for read-only chunks |

Review SYS_ADMIN, SYS_PTRACE, SYS_CHROOT and DAC_OVERRIDE in the helper container. The helper uses the shared Pod PID namespace to transfer the mount into the workload. Render the template before installation.

### 3.2 Build locally

```bash
bash 03-build.sh
jq '.csiSidecar[] | {name,image}' .build/cfs-csi.json
jq -r '.[].configMap.name' .build/parts.json
jq -r '.data["agent-runtime"]' .build/patch.json | jq '.mainContainer.lifecycle'
```

[build.sh](build.sh) builds the Linux AMD64 storage CLI from pinned v0.6.0 sources. [provider.go](provider.go) checks the server, path and directory allowlist. [bridge.go](bridge.go) calls the CSI Node service.

[render.py](render.py) fills `${PYIMAGE}` and `${CFS_IMAGE}` with pinned images, `${SHA256}` with the binary digest and `${PARTS}` with the array of ConfigMap references. Expect `install-cfs-cli`, `cfs-node` and a nonempty list of chunks. The binary is tied to this CFS server. Never mix builds.

### 3.3 Install and verify

This changes shared settings and restarts Manager. Stop if there is an existing `csi` entry or driver list.

```bash
k get cm sandbox-injection-config -o json | jq '.data | keys'
bash 03-install.sh
```

[03-install.sh](03-install.sh) creates immutable chunk ConfigMaps and patches `sandbox-injection-config`. The patch stores the rendered JSON as a string in `data.csi` and adapts the `agent-runtime` log path from `/proc/1/fd/1` to `/tmp/cfs-envd.log` for the shared PID namespace. The script then enables the driver and waits for rollout.

The script already runs the following commands. Do not run them twice.

```bash
k patch cm sandbox-injection-config --type=merge --patch-file .build/patch.json
k set env deployment/sandbox-manager DYNAMIC_STORAGE_DRIVER_LIST=com.tencent.cloud.csi.cfs
k rollout status deployment/sandbox-manager --timeout=180s
```

Compare the live template to the rendered JSON and confirm registration.

```bash
k get cm sandbox-injection-config -o json | jq -e --slurpfile want .build/cfs-csi.json '(.data.csi|fromjson)==$want[0]'
k set env deployment/sandbox-manager --list | grep '^DYNAMIC_STORAGE_DRIVER_LIST='
```

Expect `true` and `com.tencent.cloud.csi.cfs`. For `injection template csi not found`, check the Controller namespace, ConfigMap and JSON parsing.

## ④ Warm two Cubes

The [SandboxSet](sandboxset.yaml) uses `agent-runtime` followed by `csi` and required anti-affinity. The generated `.build/pool.json` includes the selected nodes, image and namespace. Keep the `tail -f /proc/self/stat` entrypoint used to identify the workload. The template has no fixed business directory.

```bash
jq '.spec | {replicas,runtimes}' .build/pool.json
bash 04-pool.sh
k get sandboxset cfs-pool
k get pods -l app.kubernetes.io/name=cfs-pool -o wide
POD=$(k get pods -l app.kubernetes.io/name=cfs-pool -o jsonpath='{.items[0].metadata.name}')
k logs "$POD" -c install-cfs-cli
k logs "$POD" -c cfs-node --tail=10
```

Expect two available Pods on distinct nodes. Check for `Installed CFS provider` and `CFS bridge ready`. For Pending Pods inspect labels, placement constraints and capacity.

## ⑤ Claim via the original E2B SDK

Provide the Manager and Gateway URLs, template, authorized workspace and an application key. The administrator issues a key through the internal Manager’s `POST /api-keys` with the namespace as `teamName`. Keep the admin key private. Use a trusted backend to authorize directory ownership. The lab uses one test key for both Agents. Keep both loopback port forwards running.

```bash
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward svc/sandbox-manager 41280:8080 >.build/manager.log 2>&1 &
MANAGER_PF=$!
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward svc/sandbox-gateway 41788:7788 >.build/gateway.log 2>&1 &
GATEWAY_PF=$!
export E2B_API_URL=http://127.0.0.1:41280
export E2B_SANDBOX_URL=http://127.0.0.1:41788
source .venv/bin/activate
python3 -m pip install 'e2b==2.50.0'
cat .build/manager.log .build/gateway.log
```

This snippet illustrates the request only. The verifier will perform both claims. On a marker mismatch withhold the sandbox and run the release procedure. See [claim.py](claim.py) and [verify.py](verify.py).

```python
import json, os
from e2b import Sandbox

agent = "a"
path = {"a": "agent-a", "b": "agent-b"}[agent]
mount = dict(pvName="pv-cfs-workspace", subPath=path)
mount.update(mountPath="/workspace", readOnly=False)
meta = {}
meta["e2b.agents.kruise.io/csi-volume-config"] = json.dumps([mount])
meta["e2b.agents.kruise.io/create-on-no-stock"] = "false"
opt = dict(timeout=600, request_timeout=120)
opt["api_url"] = os.environ["E2B_API_URL"]
opt["sandbox_url"] = os.environ["E2B_SANDBOX_URL"]
opt["api_key"] = os.environ["E2B_API_KEY"]
sandbox = Sandbox.create(template="cfs-pool", metadata=meta, **opt)
if sandbox.files.read("/workspace/.workspace-id").strip() != path:
    raise RuntimeError("Workspace mismatch")
```

Serialize the list to a JSON string. Supply a relative path. To extend the lab beyond the two allowed directories, provision markers, change the backend mapping and provider allowlist, rebuild and refresh the pool.

Both logs must show `Forwarding from`. Inject the key or enter it at the hidden prompt. The combined verifier needs kubectl privileges for operational checks. Applications only use E2B.

```bash
if [ -z "${E2B_API_KEY:-}" ]; then
  read -r -s -p 'E2B API Key ' E2B_API_KEY
  echo
  export E2B_API_KEY
fi
bash 05-claim.sh
```

Expect `warm`, two `mounted` events with `csi_publish_verified=true` and `write`. The verifier checks the official NodePublish request, bridge confirmation, mounted source, directory marker, Pod UID and container ID. Both Agents write 24 records.

## ⑥ Unpublish and independently verify

Press Enter at the Step 6 prompt or wait for the 60-second automatic continuation. A is released first. B writes `sdk-continued` on its original container and is then released. Wait for `complete`.

The following illustrates the management code executed by the verifier after writers stop. Here `k` is the Python helper. Do not release twice.

```python
cmd = ["/tool/bridge", "release"]
result = k("exec", pod, "-c", "cfs-node", "--", *cmd)
if "UNPUBLISHED" not in result:
    raise RuntimeError("Unpublish failed")
check = ["cat", "/proc/self/mountinfo"]
info = k("exec", pod, "-c", "sandbox", "--", *check)
if " - nfs" in info:
    raise RuntimeError("NFS still mounted")
if not sandbox.kill():
    raise RuntimeError("Release failed")
```

Read both directories with an independent read-only NFS Pod, then stop the local forwards.

```bash
bash 06-readback.sh
jq -r '.event' .build/final.jsonl
cat .build/readback.log
kill "$MANAGER_PF"
kill "$GATEWAY_PF"
unset E2B_API_KEY
```

Expect `released`, `B_continues`, `released`, `complete`, two matching SHA-256 values and `continued-ok`. If a mount is busy, close open files and working directories, then retry normal release. Avoid force unmount and early reuse.

**End the lab only when ready.** Stop new claims. These scripts check for active claims, drain idle stock and restore shared settings, including a Manager rollout. Retain the PV and manage CFS separately. Cloud charges may continue. See [operations](OPERATIONS.md).

```bash
bash scale-down.sh
bash restore.sh
```

**Optional batch mode.** From `examples/openkruise-agents-on-agc` use `make setup MODE=cfs-csi` instead of the deployment scripts in ①–④ with the environment above and a prepared control plane. After configuring the virtual environment, URLs and key, `make run MODE=cfs-csi` automates the claims and readback. Run only one workflow.

**Evidence.** On 2026-12-14, E2B Python 2.50.0, Manager and Gateway v0.6.0 and CFS CSI Node v2.0.6 ran with a Cube-adapted Controller. Writes overlapped by 2.46 seconds. B continued after A was released. Independent readback passed. A subsequent cloud lookup and local rebuild matched the recorded mount address, manifests and binary. That recheck did not launch new sandboxes. A fresh stock control plane, hostile tenants, automatic expiry, pause/resume and node failure remain outside this test.
