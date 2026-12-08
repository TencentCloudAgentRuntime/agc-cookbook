# Run Open WebUI and Open Terminal on AGC

[中文](README_zh.md) · [Validation](validation.md)

## Demo video

https://github.com/user-attachments/assets/213c9ce8-9c8f-4e94-b241-db179c6c859d

[Download MP4 (1:31)](media/open-webui-on-agc-demo.mp4)

The video has Mandarin narration by Xiaoyi and Chinese captions. It shows both terminals using separate AWV workspaces, A resuming its original chat after a planned cross-node handoff, and the recorded results of native pause and cross-node restore. The demo uses deterministic model responses.

## Deployment design

Open WebUI manages users, chats, and models. Each test user is granted a separate Open Terminal connection. Each terminal runs in its own Cube Pod and mounts its own `ReadWriteOncePod` AWV at `/home/user`. Open WebUI runs as one replica on a standard node and stores its SQLite database on CBS. The WebUI and chat database continue to serve users during terminal handoffs.

The terminal Services are private. Open WebUI proxies terminal requests with separate server-side keys. The example NetworkPolicies allow terminal traffic from Open WebUI and deny terminal Pod egress. Browser and desktop endpoints and the built-in code interpreter are disabled. The example uses Open Terminal's command and file tools.

## Architecture

```mermaid
flowchart LR
    U["Users A and B"] --> W["Open WebUI · standard node"]
    W --> S["Chats and settings · SQLite on CBS"]
    W --> M["OpenAI-compatible model"]
    W -->|"Account-scoped access"| A["Terminal A · Cube"]
    W -->|"Account-scoped access"| B["Terminal B · Cube"]
    A --> VA["AWV A · /home/user"]
    B --> VB["AWV B · /home/user"]
```

## Prerequisites

Prepare at least two healthy AMD64 Cube nodes in the same zone, the `cube` RuntimeClass, a `ReadWriteOncePod` AWV class, and a `ReadWriteOnce` CBS class. Each example claim requests 10 GiB. Native pause also requires `PodSnapshot`, `PodRestore`, working snapshot publication storage, and cross-node restore support.

The [deployment script](deploy.py) pins the AMD64 digests of Open WebUI `v0.14.0-slim` and Open Terminal `0.19.0-openshift`. For a private mirror, copy these images by digest. Create and label the example namespace with `kubectl label namespace "$NAMESPACE" app.kubernetes.io/part-of=open-webui-on-agc`, create an image pull Secret, and set `WEBUI_IMAGE`, `TERMINAL_IMAGE`, and `IMAGE_PULL_SECRET`.

## Deploy and run the first task

Run from the repository root. Use your CBS class and node names.

```sh
export NAMESPACE=open-webui-on-agc
export DEMO_STATE="$PWD/.state/$NAMESPACE"
export CBS_STORAGE_CLASS='<cbs-storage-class>'
export TERMINAL_NODE_A='<source-node>'
export TERMINAL_NODE_B='<second-node>'
make example-setup EXAMPLE=open-webui-on-agc
make example-run EXAMPLE=open-webui-on-agc
make -C examples/open-webui-on-agc access
```

In another terminal with the same environment, run `make -C examples/open-webui-on-agc configure`. It creates two regular users, grants each user one terminal, and grants the sample model. Passwords and terminal keys live under `$DEMO_STATE`.

1. Open `http://127.0.0.1:18086`. Sign in as `a@example.com` using `a.password`.
2. Select `Workspace A` in the machine picker. Hover over the workspace in the machine picker and choose **View files** from its more-options menu. Upload [A's sales.csv](sample/a/sales.csv) to `/home/user`.
3. Select `agc-terminal-fixture`. Send `AGC_SUMMARY Sum sales.csv by category and save summary.csv on this machine.` The fixed model calls Open Terminal to run Python inside Cube and read the new CSV. After `AGC_WORKSPACE_OK` appears, retrieve `summary.csv` from the file panel. A should get `books,12` and `stationery,4`.
4. In another browser session, sign in as `b@example.com` using `b.password`, select `Workspace B`, and upload [B's sales.csv](sample/b/sales.csv). B should get `books,12` and `stationery,2`.

The [browser verification script](browser.mjs) submits real browser chats, uploads and checks exact bytes through WebUI's file endpoint, and saves the chat ID under `$DEMO_STATE`. It requires Node.js and Playwright Core. Set `CHROME_BIN` to use an installed Chrome.

```sh
node examples/open-webui-on-agc/browser.mjs http://127.0.0.1:18086 "$DEMO_STATE" a
node examples/open-webui-on-agc/browser.mjs http://127.0.0.1:18086 "$DEMO_STATE" b
```

For a real model, deploy with a reachable `MODEL_URL` and `MODEL_API_KEY`. Set `DEMO_MODEL_ID` before `make configure`. Verify native tool calls separately using the selected provider.

## Planned cross-node handoff

Wait for A's task to finish. [handoff.py](handoff.py) checks the process list for A's saved chat, then waits for the source Pod to exit and for the AWV CSI driver to confirm that it unpublished and persisted the volume. The source and target must be healthy.

```sh
python3 examples/open-webui-on-agc/handoff.py "$NAMESPACE" a '<different-node>' \
  --endpoint http://127.0.0.1:18086 --state "$DEMO_STATE"
node examples/open-webui-on-agc/browser.mjs http://127.0.0.1:18086 "$DEMO_STATE" a resume
```

The script verifies the replacement Pod UID, target node, same AWV identity, and file checksums. The browser uses the original saved chat and reads the same CSV through the stable terminal Service.

## Native Cube pause and cross-node restore

Use a dedicated namespace and a different local port. Run the same setup and run targets, then access and configure. Sign in as `pause@example.com` using `pause.password`, and use `Workspace PAUSE` with A's sample file. To automate the initial chat, pass `pause` as the browser script's user argument.

```sh
export MODE=checkpoint
export NAMESPACE=open-webui-on-agc-checkpoint
export DEMO_STATE="$PWD/.state/$NAMESPACE"
export PORT=18087
unset TERMINAL_NODE_A TERMINAL_NODE_B
make example-setup EXAMPLE=open-webui-on-agc
make example-run EXAMPLE=open-webui-on-agc
```

After the chat task finishes, start the open-file probe and create a VM snapshot in Pause mode. The source must be eligible for another Cube node. Leave its hostname selector unset.

```sh
kubectl -n "$NAMESPACE" exec terminal-pause -c terminal -- sh -ec \
  'nohup python /opt/demo/fd-probe.py </dev/null >/tmp/awv-probe.log 2>&1 &'
kubectl -n "$NAMESPACE" exec terminal-pause -c terminal -- cat /tmp/agc-fd-ready.json
python3 examples/open-webui-on-agc/checkpoint.py "$NAMESPACE" terminal-pause \
  workspace-pause terminal-demo-snapshot terminal-pause-restored
node examples/open-webui-on-agc/browser.mjs "http://127.0.0.1:$PORT" "$DEMO_STATE" pause resume
```

The checks compare node and Pod identity, AWV identity, guest boot ID, Terminal process start, and file hashes. The open-file probe verifies that the original descriptor keeps its read offset. Reopen the original chat and rerun the tool through the same terminal Service.

## Troubleshooting and cleanup

- Check Pods, PVCs, and Events in the example namespace. A stuck `CreateVolume` warrants a provisioner and target node check before retrying with a fresh test claim. If provisioning required temporarily selecting a hostname, recreate the source with the bound claim and an eligible node set before capturing the snapshot.
- Make sure each regular user has explicit access to both the configured machine and the model. Check `kubectl -n "$NAMESPACE" logs deploy/fixture` for the controlled model and tool results.
- Remove the test `PodRestore` and `PodSnapshot` resources. Delete the example Deployments and standalone Pods, then delete the example namespace after its Pods have exited. Verify that the PVCs, PVs, and temporary mirrors were removed. Keep passwords and provider keys in local state or Kubernetes Secrets.

[Open Terminal is MIT-licensed](https://github.com/open-webui/open-terminal/blob/v0.19.0/LICENSE). Keep the original Open WebUI branding under its [license](https://github.com/open-webui/open-webui/blob/v0.14.0/LICENSE). For dynamic machines managed by the [Terminals Operator](https://docs.openwebui.com/features/open-terminal/terminals/), review its deployment license and verify AWV access modes separately.
