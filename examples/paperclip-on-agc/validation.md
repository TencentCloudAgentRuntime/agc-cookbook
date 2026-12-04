# Paperclip on AGC validation

## Deployment tested

On 2026-12-04, a Singapore AGC cluster ran Kubernetes 1.34.1 with AMD64 nodes and the `cube` RuntimeClass. The controller was Kubernetes SIGs Agent Sandbox v0.5.6, serving Sandbox `v1alpha1`. Paperclip used `@paperclipai/server@2026.1202.0` and `@paperclipai/plugin-kubernetes@2026.1202.0` with the exact lease patch in this example. OpenCode was v1.19.6 and Tini v0.19.0. Paperclip and PostgreSQL 17 each used a 10 Gi CBS volume. The successful Cube image digest ended in `0bed632a8285`.

The model endpoint returned a deterministic Bash request. The Paperclip task, Cube execution, Node.js test, and workspace sync ran in AGC.

| Check | Result | Evidence |
| --- | --- | --- |
| Sandbox controller and Cube | Pass | A `v1alpha1` Sandbox produced a Pod with `runtimeClassName: cube`. The Pod wrote and read the smoke marker in `/workspace`. Deleting this standalone Sandbox removed its Pod. |
| First issue from the real Paperclip API | Pass | Run suffix `c6516dc`, Cube UID suffix `f88eeb`. The Bash tool reported one test passed. The Run succeeded and the server worktree contained `PAPERCLIP_AGC_FIRST_42`. The Cube was deleted at 07:24:12 UTC. |
| Second issue from the real Paperclip API | Pass | Run suffix `dbc0ec6b`, distinct Cube UID suffix `d40604`. The Bash tool reported one test passed. The Run succeeded and the server worktree contained `PAPERCLIP_AGC_SECOND_42`. The Cube was deleted at 07:26:27 UTC. |
| Run resource cleanup | Pass | The runtime namespace contained zero Sandbox objects and Pods after the issues finished. The registry pull Secret was the only remaining Secret. |
| Public demonstration endpoint | Pass | External HTTPS homepage 200, HTTP redirects to HTTPS, a signed-out company request returns 403, and the administrator can read the company after HTTPS sign-in. The Web Service and PVCs were retained at the demo owner's request. |
| Live model | Unverified | The fixture uses fixed model responses. Model connectivity, reasoning, and arbitrary tasks require separate checks. |

## Cookbook replay

The Cookbook setup created a fresh pair of namespaces, PostgreSQL, a fixture Service, and new CBS volumes. The local Docker builder could not resolve Docker Hub to complete `make images`. For the deployment replay, the server used the pinned Node image with the validated Paperclip dependencies imported onto the new cluster volume. The Cube used the tested registry image. The Dockerfile build route remains unverified in this environment.

Both calls to `make example-run EXAMPLE=paperclip-on-agc` passed. The first Run ended in `6dd111a4` with Cube UID ending in `fb4e84b0`. The second Run ended in `2e7568bf` with Cube UID ending in `0f082881`. The script found the passing test in the Run logs, read the corresponding marker from the new server workspace, verified release of the Run's Kubernetes resources, and marked both issues Done. The link and Makefile discovery checks passed, and both Mermaid diagrams rendered.

The replay kept its private namespaces and volumes with the deployments scaled down. The public demonstration deployment stayed online.

## Compatibility findings

- Paperclip's server needs Git during project and agent setup. A Node slim server image failed with `spawn git ENOENT`.
- The pinned Kubernetes plugin omitted the workspace path in lease metadata for file synchronization. The compatibility patch provides `/workspace` on new and resumed `sandbox-cr` leases.
- Cube had intermittent external registry and npm access. The tested runtime carried OpenCode, Tini, Git, and the required OpenCode package in the image. Images were served from a registry reachable by AGC.
- Git's workspace export rejected the owner of the mounted workspace. Setting Git `safe.directory` to the exact `/workspace` path recovered export. The Run logs recorded `Restoring workspace from environment: 100%`.

References [Paperclip release](https://github.com/paperclipai/paperclip/releases/tag/v2026.1202.0) · [Kubernetes plugin source](https://github.com/paperclipai/paperclip/tree/v2026.1202.0/packages/plugins/sandbox-providers/kubernetes)
