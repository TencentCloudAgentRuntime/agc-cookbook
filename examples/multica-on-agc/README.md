# Multica on AGC

[简体中文](README_zh.md) · [Validation record (Chinese)](validation.md)

Run Multica in your Agent Cluster and give a development team a persistent Coding Agent runtime. Teammates start work from an issue and view the execution log and agent reply on that same issue.

## Demo video

https://github.com/user-attachments/assets/01002aae-eb6e-4b58-a42d-b06ae871d6c5

[Download MP4 (2:09)](media/multica-on-agc-cookbook.mp4)

The video has Mandarin narration and Chinese captions. It covers the architecture and deployment workflow, then shows an issue triggering a Bash command in Cube and the agent posting the output back to the same issue. The test uses a deterministic model fixture.

## Deployment design

- **Task management.** Deploy Multica Web, API, and PostgreSQL with the upstream Helm chart. Multica manages collaboration, task assignment, and run status. The database and attachments each have a PVC.
- **Task execution.** A team can deploy a long-running Cube Runtime. Inside its Pod, the Multica daemon registers with the API, claims runs, invokes OpenCode, and sends execution logs and results back to Multica. The sample starts with one team, one runtime, and one concurrent run.
- **Workspace and team boundaries.** The AWV PVC is mounted at the runtime user's home directory and holds the daemon identity and working files. Validation confirmed that the original runtime reconnected and its files remained readable after a completed run and a cross-node Pod replacement. Runs assigned to one runtime share its Cube and credentials. For separate teams, provision separate runtimes, PVCs, and credentials and configure runtime visibility in Multica.

[Multica execution workflow](https://multica.ai/docs/how-multica-works) · [AGC workspaces](https://cloud.tencent.com/document/product/1814/138532) · [Validation record (Chinese)](validation.md)

## Architecture

```mermaid
flowchart TB
    User["Developer · mentions an agent on an issue"]

    subgraph AGC["Customer AGC cluster"]
        subgraph Service["Multica services · upstream Helm chart"]
            direction LR
            Web["Multica Web"] --> API["Multica API"]
            API --> DB[("PostgreSQL · database PVC")]
            API --> Uploads[("Uploads PVC")]
        end

        subgraph Cube["Long-running runtime · Cube Pod"]
            direction LR
            Daemon["Multica daemon"] -->|"Starts the CLI"| CLI["OpenCode"]
            CLI -->|"Tool output"| Daemon
        end

        AWV[("AWV PVC · daemon identity and working files")]
        Fixture["Deterministic model fixture"]
    end

    User --> Web
    Daemon <-->|"Register, claim runs, and report logs and replies"| API
    Daemon -->|"Store identity"| AWV
    CLI -->|"Read and write working files"| AWV
    CLI -->|"Chat Completions"| Fixture
    CLI -. "Optional model endpoint" .-> Model["Customer model service"]
    CLI -. "Repository-scoped access" .-> Git["Enterprise Git"]
```

In the smoke test, the model fixture returns the tool call and OpenCode executes the Bash command inside Cube. When you connect your own model, OpenCode uses the configured Chat Completions endpoint. Verify multi-turn tool execution and result delivery through the same issue workflow.

## Prerequisites

- An AGC test cluster with ready AMD64 Cube nodes, the `cube` RuntimeClass, and an `awv-btrfs` StorageClass that supports `ReadWriteOncePod` and `fsGroup: 1000`. The supplied values use two 10 GiB `cbs` volumes for PostgreSQL and attachments. Adjust the storage classes for your cluster.
- Bash, Helm, kubectl, `envsubst`, Python 3, curl, OpenSSL, and `crane` on the build host. Sign in to a registry that the cluster can pull from.
- The example pins Multica `v0.14.0` and OpenCode `v1.19.6`. It includes a deterministic model fixture for testing without a model subscription. [Multica Kubernetes guide](https://github.com/multica-ai/multica/blob/v0.14.0/SELF_HOSTING.md#kubernetes-deployment-alternative) · [OpenCode v1.19.6](https://github.com/anomalyco/opencode/releases/tag/v1.19.6)

Run the commands from this example directory. Confirm the Kubernetes context and replace the registry and email with your own.

```bash
kubectl config current-context
export NAMESPACE=multica-demo
export IMAGE_PREFIX=registry.example.com/your-team
export MULTICA_RUNTIME_IMAGE="$IMAGE_PREFIX/multica-opencode:0.14.0-1.19.6"
export MULTICA_LOGIN_EMAIL=your-test-email@example.com

make setup
./build-runtime-image.sh "$MULTICA_RUNTIME_IMAGE"
kubectl create namespace "$NAMESPACE"
```

## 1. Deploy Multica

Generate the signing secret and database password on first install. Reuse the Secret for upgrades.

```bash
{
  printf 'JWT_SECRET=%s\n' "$(openssl rand -hex 32)"
  printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 16)"
} | kubectl -n "$NAMESPACE" create secret generic multica-secrets --from-env-file=/dev/stdin
```

If the nodes cannot reach GHCR, mirror the two AMD64 images and add `--set-string "images.backend.repository=$IMAGE_PREFIX/multica-backend" --set-string "images.frontend.repository=$IMAGE_PREFIX/multica-web"` to the Helm command below. For a private registry, configure its pull credentials in the dedicated namespace. The chart uses the default ServiceAccount, which can reference the pull Secret via `imagePullSecrets`.

```bash
crane copy --platform linux/amd64 ghcr.io/multica-ai/multica-backend:v0.14.0 "$IMAGE_PREFIX/multica-backend:v0.14.0"
crane copy --platform linux/amd64 ghcr.io/multica-ai/multica-web:v0.14.0 "$IMAGE_PREFIX/multica-web:v0.14.0"
```

For private pulls, point `REGISTRY_AUTH_FILE` to a Docker auth file scoped to your image registry, then run the following commands in the sample namespace.

```bash
kubectl -n "$NAMESPACE" create secret generic multica-registry \
  --type=kubernetes.io/dockerconfigjson --from-file=.dockerconfigjson="$REGISTRY_AUTH_FILE"
kubectl -n "$NAMESPACE" patch serviceaccount default --type=merge \
  -p '{"imagePullSecrets":[{"name":"multica-registry"}]}'
```

```bash
helm upgrade --install multica oci://ghcr.io/multica-ai/charts/multica \
  --version 0.14.0 -n "$NAMESPACE" \
  -f control-plane.values.yaml \
  --set-string "backend.config.accessAllowedEmails=$MULTICA_LOGIN_EMAIL" \
  --wait --timeout 8m

kubectl -n "$NAMESPACE" port-forward --address 127.0.0.1 svc/multica-frontend 18083:3000
```

Open the [local Multica UI](http://localhost:18083) and request a code for the allowlisted email. If email delivery is unconfigured, read the verification code in `kubectl -n "$NAMESPACE" logs deploy/multica-backend --since=5m` from another terminal. Sign in, create a workspace, and record its URL slug. Under personal settings, open **API Tokens**, create a short-lived PAT, and store it in a file readable only by you. The sample uses loopback port forwarding and an email allowlist. For ongoing team access, configure the domain and email settings in the upstream guide. [Multica sign-in setup](https://github.com/multica-ai/multica/blob/v0.14.0/SELF_HOSTING.md#step-5--log-in)

## 2. Register a Cube runtime

Replace the workspace slug and PAT file. The model fixture emits a Bash tool call for the exact smoke command and returns a reply based on the tool output. OpenCode executes the command inside Cube. If the fixture image cannot be pulled, mirror `node:22-bookworm` and update `smoke-model.yaml`.

```bash
export MULTICA_WORKSPACE=your-workspace-slug
export MULTICA_PAT_FILE=/path/to/your/multica-pat

kubectl -n "$NAMESPACE" create secret generic multica-runtime-auth --from-file=pat="$MULTICA_PAT_FILE"
kubectl -n "$NAMESPACE" create secret generic model-auth --from-literal=key=fixture-only
kubectl -n "$NAMESPACE" create configmap smoke-model --from-file=smoke-model.mjs
kubectl -n "$NAMESPACE" apply -f smoke-model.yaml
kubectl -n "$NAMESPACE" rollout status deploy/smoke-model --timeout=2m
kubectl -n "$NAMESPACE" create configmap multica-opencode-config --from-file=opencode.json=opencode.example.json

make run
```

To use your own model, copy `opencode.example.json` and set your OpenAI-compatible Chat Completions endpoint, tool-capable model ID, and context limits. Load the key from a private file into `model-auth` under `key` and create `multica-opencode-config` from the edited file. Skip the fixture deployment for that path. Verify multi-turn tool execution and result delivery with your selected model. [OpenCode custom provider configuration](https://opencode.ai/docs/migrate-v1/#providers)

In your Multica workspace, wait for `Opencode (runtime-a)` to show **Online** in **Runtimes**. In **Agents**, create an agent, select that runtime, and select `agc/agc-smoke` or your configured model.

## 3. Verify issue execution and PVC retention

1. Create a test issue. Type `@` in a comment, select the new agent, and ask it to run this exact command and reply with its stdout.

   ```sh
   printf '42\n' > answer-fixture.txt && grep -qx 42 answer-fixture.txt && echo MULTICA_AGC_FIXTURE_42
   ```

2. Check that the run shows **Completed**, the execution log shows `MULTICA_AGC_FIXTURE_42` as Bash output, and the agent reply appears on the issue. Confirm the file in the Cube contains `42`.

   ```bash
   kubectl -n "$NAMESPACE" get pods -l app=runtime-a \
     -o 'custom-columns=NAME:.metadata.name,CLASS:.spec.runtimeClassName,NODE:.spec.nodeName'
   kubectl -n "$NAMESPACE" exec deploy/runtime-a -- sh -c \
     'file="$(find "$HOME/workspaces" -type f -name answer-fixture.txt -print -quit)"; test -n "$file" && cat "$file"'
   ```

3. After the run finishes, execute `kubectl -n "$NAMESPACE" rollout restart deploy/runtime-a`. Wait for the Deployment and the original runtime to come back online, then reread the old file. Mention the same agent in a new issue and check the new file and reply using this command. To verify a cross-node rebuild, select a different ready Cube node on the Deployment and compare node, Pod UID, PVC UID, and Runtime ID before and after.

   ```sh
   printf '42\n' > answer-rebuilt.txt && grep -qx 42 answer-rebuilt.txt && echo MULTICA_AGC_REBUILT_42
   ```

For `ImagePullBackOff`, check registry reachability and the pull Secret. For a Pending PVC, check the StorageClass and requested capacity. If the Pod starts and the runtime stays offline, inspect `kubectl -n "$NAMESPACE" logs deploy/runtime-a` and verify the PAT, workspace slug, and API connectivity. [Validation details](validation.md)

## Cleanup

Export any results you need. Remove the release and the deployments you created in the dedicated namespace. Wait until the namespace contains no Pods before deleting it. Namespace deletion removes the database, uploads, and workspace PVCs. You can also remove the images you mirrored or built exclusively for this example.

```bash
helm uninstall multica -n "$NAMESPACE"
kubectl -n "$NAMESPACE" delete deployment "${RUNTIME_NAME:-runtime-a}" smoke-model --ignore-not-found
kubectl -n "$NAMESPACE" get pods
# Run once no Pods remain.
kubectl delete namespace "$NAMESPACE"
```
