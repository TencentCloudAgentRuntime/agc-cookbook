# Run OpenClaw in an AGC Cube

[中文](README_zh.md) · [Native pause and restore](pause-resume.md) · [Validation record](validation.md)

Send a code repair task from the OpenClaw Control UI. OpenClaw edits a file and runs a Node.js test inside a Cube, then shows the result in the conversation. Rebuild the Gateway on another node in the same availability zone to reopen the original session and continue with the same workspace.

## Demo video

https://github.com/user-attachments/assets/667721ea-980b-4052-94bc-a68c091b0475

[Download MP4 (2:25)](media/openclaw-on-agc-demo.mp4)

The video has Mandarin narration by Xiaoyi and Chinese captions. It shows the setup, a real Control UI task, a native Cube pause and cross-node restore, and a follow-up task in the original conversation with the original AWV. The demo uses deterministic model responses.

## Deployment design

Each owner gets one OpenClaw Gateway and one namespace. The example runs the upstream Kubernetes Deployment in a Cube, where OpenClaw also runs its `exec` tool. The CBS-backed `openclaw-home-pvc` stores Gateway state, sessions, and browser pairing. The AWV-backed `workspace` PVC stores code and results.

A deterministic model fixture drives the repair, resume, and isolation tests. Tool calls run inside the real Cube. The example gives `exec` local command access for a trusted test owner. The fixture and the private relay use standard Pods. The Control UI is available through a local `kubectl port-forward`.

[OpenClaw Kubernetes guide](https://docs.openclaw.ai/install/kubernetes) · [AGC workload and cross-node storage guide](https://cloud.tencent.com/document/product/1814/138532)

## Architecture

```mermaid
flowchart LR
  user["Browser · OpenClaw Control UI"]
  subgraph ns["One namespace per owner"]
    relay["Standard Pod · Private TCP relay"]
    service["Private Gateway Service"]
    fixture["Standard Pod · Deterministic model fixture"]
    subgraph cube["AGC Cube"]
      gateway["OpenClaw Gateway"]
      exec["exec · Edit code and run tests"]
    end
    cbs[("CBS · Sessions and pairing")]
    awv[("AWV · Code and result files")]
  end
  user <-->|"Local port-forward · WebSocket"| relay
  relay <--> service
  service <--> gateway
  gateway <-->|"Tool calls and results"| fixture
  gateway <-->|"Commands and output"| exec
  gateway <--> cbs
  exec <--> awv
```

## Prepare the cluster

- An AMD64 Tencent Cloud Agent Cluster that can schedule a Cube and standard Pods. Cross-node recovery requires a second Cube-capable node in the same CBS availability zone.
- The `cube` RuntimeClass, a zonal CBS StorageClass supporting `ReadWriteOnce`, and an AWV StorageClass supporting `ReadWriteOncePod`. Both classes must support a 10 GiB claim. Network policy should allow cluster DNS and the private services in the example.
- `kubectl`, `make`, Python 3, and `uv` locally, plus access to the upstream manifest on GitHub. Cluster nodes must be able to pull the OpenClaw, Node.js, and BusyBox images from Docker Hub. The Kubernetes identity needs to manage the test namespace, workloads and storage, and use `pods/exec` and `pods/portforward`.
- The example pins OpenClaw `2026.12.2`. If the OpenClaw image needs a mirror, set `OPENCLAW_IMAGE` to the mirrored image with the same digest. For a private mirror, set `REGISTRY_AUTH_FILE` to the Docker configuration of a pull-only account.

From the repository root, replace the CBS class with the class for your cluster and run these commands.

```sh
export OPENCLAW_NAMESPACE="openclaw-agc-$(date +%s)"
export CBS_STORAGE_CLASS=your-zonal-cbs-class
export AWV_STORAGE_CLASS=awv-btrfs
export OPENCLAW_LOCAL_PORT=19271

kubectl config current-context
kubectl get runtimeclass cube
kubectl get storageclass "$CBS_STORAGE_CLASS" "$AWV_STORAGE_CLASS"
make example-setup EXAMPLE=openclaw-on-agc
make example-run EXAMPLE=openclaw-on-agc
```

Wait for `Forwarding from 127.0.0.1`, then open the one-time link printed above it in a browser on that computer. Keep the command running through the test. After pairing, return to `http://127.0.0.1:19271/` in the same browser, using the port set in `OPENCLAW_LOCAL_PORT`. [Dashboard pairing guide](https://docs.openclaw.ai/cli/dashboard)

## Run your first task

Send this message in **Main session**. The prefix selects a test case in the model fixture.

```text
OPENCLAW_AGC_FIRST. Repair sum.cjs so the addition test passes. Use the exec tool to run node --test sum.test.cjs. Put the first marker in result.txt and report it.
```

The chat shows the `exec` call, test output, and the reply `OPENCLAW_AGC_FIRST_42`. In another terminal with the same kubeconfig and namespace, run the verification target from the repository root.

```sh
make -C examples/openclaw-on-agc verify
```

Expect `1 pass`, `0 fail`, and `OPENCLAW_AGC_FIRST_42` in the file. To check workspace separation, deploy a second instance using a new `OPENCLAW_NAMESPACE` and port. In that instance, send a message beginning with `OPENCLAW_AGC_SECOND`. The test checks that this workspace has no `result.txt` and then writes `OPENCLAW_AGC_SECOND_42`.

## Rebuild on another node and resume

1. Record the source node with `kubectl -n "$OPENCLAW_NAMESPACE" get pods -l app=openclaw -o wide`. Record the Gateway Pod UID, both PVC UIDs and bound PVs, and the SHA-256 of `/workspace/result.txt`. Choose a different Ready and schedulable node with `agc.cloud.tencent.com/cube-ready=true` in the CBS volume's availability zone. Use the value of its `kubernetes.io/hostname` label.
2. Run `kubectl -n "$OPENCLAW_NAMESPACE" scale deployment/openclaw --replicas=0`. Wait for the old Pod to disappear and for CBS to detach. In the AWV CSI logs on the source node, confirm `node_unpublish_done` for the old Pod and `runtime_close_remote_ready` for the same volume. If you need a cluster administrator, ask them to check the events using the old Pod UID and AWV volume handle. Then pin the Gateway to the target node and restore its single replica.

   ```sh
   TARGET_HOSTNAME=your-target-hostname
   kubectl -n "$OPENCLAW_NAMESPACE" patch deployment/openclaw --type=merge \
     -p "{\"spec\":{\"replicas\":1,\"template\":{\"spec\":{\"nodeSelector\":{\"kubernetes.io/hostname\":\"$TARGET_HOSTNAME\"}}}}}"
   kubectl -n "$OPENCLAW_NAMESPACE" rollout status deployment/openclaw --timeout=330s
   ```

3. Check the new node and Pod UID, the original PVCs, and the file checksum. Refresh the Control UI in the same browser and confirm the conversation still shows `OPENCLAW_AGC_FIRST_42`. Send this message in the same conversation.

   ```text
   OPENCLAW_AGC_RESUME. In this same session, use exec to run node --test sum.test.cjs again, read the existing result.txt and append the resume marker. Report the tool result.
   ```

4. The conversation shows `OPENCLAW_AGC_RESUME_42`. Run `make -C examples/openclaw-on-agc verify` again. The test passes and `result.txt` contains both the original and resume markers.

## Native Cube pause and restore

The [checkpoint walkthrough](pause-resume.md) uses a standalone OpenClaw Pod and the AGC `PodSnapshot` and `PodRestore` APIs. Choose a workspace on the Cube filesystem or on AWV. The cross-node AWV test restored the original Gateway and conversation, remounted the same PVC, and verified that the application could keep writing through an open file descriptor. [Validation record](validation.md#december-7-native-cross-node-restore-with-awv)

## Troubleshoot

| Symptom | Check |
| --- | --- |
| Gateway Pod stays Pending | Check Pod events and PVC status. Confirm Cube scheduling, the CBS availability zone, and AWV RWOP support. During recovery, verify detachment and workspace handoff. |
| An image pull times out | Check Pod events and registry access from the nodes. In Singapore, the GHCR pull timed out and the same official digest pulled successfully from Docker Hub. |
| The page cannot connect or asks to pair again | Check that port-forwarding is running and uses the port configured during setup. If the link expired, stop the old command and run `make example-run` again to issue a fresh link. |
| The expected marker is missing | Check the message prefix and the `tool-result` entry in `kubectl -n "$OPENCLAW_NAMESPACE" logs deploy/openclaw-fixture`. Expand the tool call in the conversation to inspect any error. |

## Clean up

Stop port-forwarding. Check that the context and namespace belong to this test. Export any sessions or workspace files you need before removing the workloads and PVCs. The PV reclaim policy controls whether the backing volume is deleted. Record the PV names before deleting the namespace so you can check any `Retain` volumes afterward.

```sh
kubectl config current-context
kubectl get namespace "$OPENCLAW_NAMESPACE" --show-labels
kubectl -n "$OPENCLAW_NAMESPACE" get pvc
kubectl -n "$OPENCLAW_NAMESPACE" delete deployment openclaw openclaw-access openclaw-fixture
kubectl -n "$OPENCLAW_NAMESPACE" wait --for=delete pods --all --timeout=180s
kubectl delete namespace "$OPENCLAW_NAMESPACE"
```
