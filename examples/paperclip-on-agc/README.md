# Run Paperclip on AGC

[简体中文](README_zh.md) · [Validation](validation.md)

Create a Paperclip issue and assign it to OpenCode. Each Run starts an AGC Cube, repairs a small addition fixture, runs its Node.js test, and syncs the changed files back to Paperclip. Paperclip then releases the Run's Sandbox, Pod, and temporary Secret.

## Demo video

https://github.com/user-attachments/assets/1339b29f-fecd-4ae8-a917-0dd0881a38aa

[Download MP4 (2:09)](media/paperclip-on-agc-demo.mp4)

The video has Mandarin narration by Xiaoyi and Chinese captions. It shows the deployment architecture, a real Paperclip issue, a passing Bash test in Cube, workspace sync, and sandbox cleanup. The demo uses deterministic model responses.

## Deployment design

Paperclip and PostgreSQL run on standard cluster nodes with separate persistent volumes. The Kubernetes plugin uses its `sandbox-cr` backend to create a Sandbox. The Agent Sandbox controller starts the Pod with `RuntimeClass cube`. A deterministic in-cluster model drives real OpenCode and Bash so you can reproduce execution, result sync, and cleanup.

### Architecture

```mermaid
flowchart LR
  User["User creates and assigns an issue"] --> Board["Paperclip Web / API"]
  Board --> DB["PostgreSQL + PVC"]
  Board --> Plugin["Paperclip Kubernetes plugin"]
  Plugin -->|One Sandbox per Run| CR["Agent Sandbox controller"]
  CR -->|RuntimeClass cube| Cube["Cube Pod · OpenCode + Git"]
  Fixture["Deterministic model · ClusterIP"] -->|Returns a tool call| Cube
  Cube -->|Run logs and workspace changes| Board
  Board --> Workspace["Project files + PVC"]
  Plugin -->|Releases completed Runs| CR
```

## 1. Prepare the cluster and images

- Use an AMD64 AGC cluster with the `cube` RuntimeClass, standard compute nodes, and an RWO StorageClass. The example requests two 10 Gi volumes.
- Install Agent Sandbox **v0.5.6** or use an existing controller that serves the `agents.x-k8s.io/v1alpha1` Sandbox API. Check for a shared controller before installing. Mirror the controller image if the cluster cannot pull it. [Agent Sandbox v0.5.6](https://github.com/kubernetes-sigs/agent-sandbox/releases/tag/v0.5.6)
- The build host needs Docker Buildx and access to GitHub and npm. The deployment host needs Python 3.9+, kubectl, and registry access. The cluster needs NetworkPolicy enforcement and a path from Cube to DNS, Paperclip, and the fixture Service.
- Log in to your registry before building. For a private registry, set `REGISTRY_AUTH_FILE` to a Docker config containing inline, pull-only credentials in `auths`.

On a test cluster without Agent Sandbox, an administrator can install the pinned core release:

```sh
kubectl apply -f https://github.com/kubernetes-sigs/agent-sandbox/releases/download/v0.5.6/sandbox.yaml
kubectl -n agent-sandbox-system rollout status deploy/agent-sandbox-controller
```

```sh
cd examples/paperclip-on-agc
kubectl get runtimeclass cube
kubectl get --raw /apis/agents.x-k8s.io/v1alpha1 >/dev/null
export REGISTRY=registry.example.com/my-namespace
make images
export SERVER_IMAGE="$REGISTRY/paperclip-server:2026.1202.0"
export RUNTIME_IMAGE="$REGISTRY/paperclip-cube:opencode-1.19.6"
# Set a credentials file only if needed. Omit STORAGE_CLASS to use the cluster default.
export REGISTRY_AUTH_FILE="$HOME/.docker/registry-pull.json"
export STORAGE_CLASS=cbs
```

Set the registry, credentials file, and storage class for your environment. You can use the resulting image digests for deployment. Pass `NPM_REGISTRY` at build time if your build host needs an npm mirror. The images carry the packages required at runtime. The pinned versions are Paperclip **2026.1202.0**, OpenCode **1.19.6**, and Tini **0.19.0**. A compatibility patch supplies the workspace directory for leases in the pinned `sandbox-cr` plugin.

## 2. Deploy and open Paperclip

Run `make setup` in the example directory or `make example-setup EXAMPLE=paperclip-on-agc` from the repository root. Setup creates `paperclip-cookbook` and `paperclip-cookbook-run` by default and refuses namespaces owned by other deployments. For a fresh replay, set `PAPERCLIP_NAMESPACE` and `PAPERCLIP_RUN_NAMESPACE` to unused names. Use a hyphen between the run namespace prefix and suffix.

```sh
make setup
kubectl -n paperclip-cookbook port-forward svc/paperclip-server 19104:3100
```

Keep the port-forward process running and open the [local Paperclip board](http://127.0.0.1:19104/). For a public demo, bootstrap the first administrator locally, disable public sign-up, configure the public origin in Paperclip, and expose the Web service through a TLS proxy.

## 3. Run the fixture and verify the result

In a second shell, use the same image and namespace settings. From the repository root, run:

```sh
make example-run EXAMPLE=paperclip-on-agc
PAPERCLIP_SMOKE_CASE=second make example-run EXAMPLE=paperclip-on-agc
```

The script provisions an administrator, company, environment, OpenCode agent, and local Git project through the API, then submits the first issue. It prints the path to the private local credentials file at `.state/<namespace>/admin.json`. Sign in and open **AGC Cookbook → Cube task demo → Run** to see the passing test in the Bash tool log. The script checks:

1. Each Run creates a Cube Pod with its own UID.
2. The Run reaches `succeeded`. Its log contains one passing test and the Run marker.
3. The server workspace has the marker in `/paperclip/fixture-workspace/result.txt`. The first and second expected markers are `PAPERCLIP_AGC_FIRST_42` and `PAPERCLIP_AGC_SECOND_42`.
4. Paperclip releases the Run's Sandbox, Pod, and temporary Secret. The script then marks the issue Done through the administrator API.

The second issue keeps the first issue's history available. The fixture answers the documented inputs. Validation with a live model is a separate exercise.

## 4. Troubleshoot and clean up

| Symptom | Check |
| --- | --- |
| Sandbox API missing, or Pod running outside Cube | Check the controller version, API version, RuntimeClass, and AMD64 nodes. |
| Image pull failure, or OpenCode waiting for npm | Confirm that Cube can pull the image and that it contains the OpenCode dependencies. |
| `spawn git ENOENT`, missing remote directory, or Git ownership error on return | Use the built images. The server image includes Git and the lease patch. The runtime trusts the exact `/workspace` path for Git. |
| Run does not finish | Run `make status` from the example, open the Run logs, and inspect Sandboxes and Pods in the run namespace. |

If you want to release the demo resources, check the labels on the two namespaces before deleting them. Deleting the namespaces removes the saved project, database, PVCs, and Services. Skip cleanup if you intend to keep the demo. The cluster administrator manages any shared Sandbox controller.

```sh
app=${PAPERCLIP_NAMESPACE:-paperclip-cookbook}
run=${PAPERCLIP_RUN_NAMESPACE:-"$app-run"}
kubectl get namespace "$app" "$run" --show-labels
kubectl delete namespace "$run" "$app"
kubectl delete clusterrole,clusterrolebinding "$app-namespace-reader"
```

Manage images and pull credentials in your registry. Before deleting demo images or credentials, check which environments use them.

[Paperclip Kubernetes Sandbox Provider](https://docs.paperclip.ing/reference/adapters/sandbox-providers/) · [Paperclip v2026.1202.0](https://github.com/paperclipai/paperclip/releases/tag/v2026.1202.0)
