# Agent Cluster Cookbook

[简体中文](README_zh.md)

Runnable examples for Tencent Cloud Agent Cluster (AGC). Each example explains what you need in your own cluster, what to run, what success looks like, and how to clean up.

## Start here

| I want to | Interface | What I need | What I can verify |
| --- | --- | --- | --- |
| [Wake a paused instance with agc-ingress](examples/agc-ingress/README.md) · [Deploy the gateway](examples/agc-ingress/README.md#deploy-agc-ingress) · [Architecture](examples/agc-ingress/README.md#architecture) | HTTPS and Cube pause and restore | Cube pause and restore, plus a subnet for an internal CLB or an existing gateway | One request to the same URL resumes the counter in a new Pod on the original node |
| [OpenSandbox on AGC with independent AWV workspaces](examples/opensandbox-on-agc/README.md) · [Deployment design](examples/opensandbox-on-agc/README.md#deployment-design) · [Architecture](examples/opensandbox-on-agc/README.md#architecture) | OpenSandbox SDK 1.2.0, Cube, and AWV | Two AMD64 Cube nodes, OpenSandbox Controller, and AWV | Run two agents with independent volumes and move A to another node while B keeps writing. |
| [Provide E2B sandboxes with OpenKruise Agents](examples/openkruise-agents-on-agc/README.md) · [Recommended · one AWV per Agent](examples/openkruise-agents-on-agc/dynamic-awv/README.md) · [Deployment design](examples/openkruise-agents-on-agc/README.md#deployment-design) · [Architecture](examples/openkruise-agents-on-agc/README.md#architecture) | E2B Python SDK and OpenKruise Agents | Two AMD64 Cube nodes, AWV CSI and a COS backend | One pool, a dedicated PVC per Agent at `/workspace`. Keep the PVC and PV on release. For shared storage see [CFS](examples/openkruise-agents-on-agc/cfs-node/README.md). |
| [Generate, review, and publish a page with multiple Agents](examples/dsh-awv-pelican/README.md) | DeepSeek Harness, Kubernetes Jobs, and AWV | An AWV-enabled cluster, an image registry, a model endpoint, and LoadBalancer support | Code and review Agents use the same workspace, and the page is published after review passes |
| [Run Multica with OpenCode on AGC](examples/multica-on-agc/README.md) · [Deployment design](examples/multica-on-agc/README.md#deployment-design) · [Architecture](examples/multica-on-agc/README.md#architecture) | Multica Helm chart and a Cube Runtime | An AMD64 AGC cluster, AWV, and an accessible image registry | An Issue invokes Bash inside Cube and returns a result, and the same Runtime can accept work after Pod replacement |
| [Run Paperclip with a Cube per Run](examples/paperclip-on-agc/README.md) · [Deployment design](examples/paperclip-on-agc/README.md#deployment-design) · [Architecture](examples/paperclip-on-agc/README.md#architecture) | Paperclip Kubernetes plugin and Agent Sandbox | AMD64 AGC, Agent Sandbox, an image registry, and an RWO StorageClass | Two Issues run in separate Cubes, return workspace files, and release their sandboxes |
| [Run OpenClaw in an AGC Cube](examples/openclaw-on-agc/README.md) · [Deployment design](examples/openclaw-on-agc/README.md#deployment-design) · [Architecture](examples/openclaw-on-agc/README.md#architecture) | One Gateway and Cube per owner, with CBS and AWV | AMD64 AGC, Cube, zonal CBS, and AWV | A Control UI task runs in Cube and the original session and files are available after a cross-node rebuild |
| [Run Hermes Agent in an AGC Cube](examples/hermes-on-agc/README.md) · [Deployment design](examples/hermes-on-agc/README.md#deployment-design) · [Architecture](examples/hermes-on-agc/README.md#architecture) | Hermes Runs API, one Cube per instance, and AWV | AMD64 AGC, Cube, and AWV | Hermes writes an order summary and continues the original session after a cross-node rebuild |
| [Run multiple OpenCode replicas on AGC](examples/opencode-on-agc/README.md) · [Deployment design](examples/opencode-on-agc/README.md#deployment-design) · [Architecture](examples/opencode-on-agc/README.md#architecture) | Two private entry replicas and independent OpenCode V2 Cubes | AMD64 AGC, Cube, zonal CBS, and AWV | Two workspaces run concurrently, and a planned cross-node handoff preserves A's session and repository |
| [Run Open WebUI with Open Terminal on AGC](examples/open-webui-on-agc/README.md) · [Deployment design](examples/open-webui-on-agc/README.md#deployment-design) · [Architecture](examples/open-webui-on-agc/README.md#architecture) | One WebUI and two isolated Open Terminal Cubes | AMD64 AGC, Cube, CBS, and AWV | Use separate persistent workspaces from chat and verify handoff and native restore |
| [Run AgentScope Service with Cube workspaces](examples/agentscope-on-agc/README.md) · [Deployment design](examples/agentscope-on-agc/README.md#deployment-design) · [Architecture](examples/agentscope-on-agc/README.md#architecture) | AgentScope API, Redis, and one Cube per session | AMD64 AGC, Cube, CBS, and AWV | Two sessions repair and test code in independent workspaces. A resumes its original session and AWV on another node. |

Prepare the required configuration in the example's README, then run setup and deployment from the repository root.

```sh
make examples-list
make example-setup EXAMPLE=agentscope-on-agc
make example-run EXAMPLE=agentscope-on-agc
```

You can also enter the example directory and run `make setup` and `make run`. See the [example index](examples/README.md) for prerequisites and entry points.

## Benchmarks

- [Agent Cluster Pod startup benchmark](benchmarks/agent-cluster/README.md) measures startup latency, success rate, and stability across serial and parallel runs.

## Documentation and attribution

- [Agent Cluster documentation](https://cloud.tencent.com/document/product/1814/138365)
- The DeepSeek Harness + AWV example and Agent Cluster Pod startup benchmark were moved from AGS Cookbook and carry its [original license and attribution](LICENSE-AGS-MATERIALS.txt).
