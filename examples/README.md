# Examples

| Example | Level | Prerequisites | Entry point |
| --- | --- | --- | --- |
| [Wake a paused instance with agc-ingress](agc-ingress/README.md) · [中文](agc-ingress/README_zh.md) · [YAML](agc-ingress/agc-ingress.yaml) | Intermediate | Cube pause and restore, plus a subnet for an internal CLB or an existing gateway | `make setup`, then `make run` |
| [OpenSandbox on AGC](opensandbox-on-agc/README.md) · [中文](opensandbox-on-agc/README_zh.md) | Advanced | Two AMD64 Cube nodes, OpenSandbox Controller, and AWV | `make setup`, then `make run` |
| [OpenKruise Agents and E2B on AGC](openkruise-agents-on-agc/README.md) · [中文](openkruise-agents-on-agc/README_zh.md) | Advanced | Two AMD64 Cube nodes, Helm and AWV or CFS | [Recommended · one AWV per Agent](openkruise-agents-on-agc/dynamic-awv/README.md) · [推荐 · 每个 Agent 一块 AWV](openkruise-agents-on-agc/dynamic-awv/README_zh.md) · `make setup` and `make run` for AWV |
| [DeepSeek Harness + AWV: pelican on a bicycle](dsh-awv-pelican/README.md) · [中文](dsh-awv-pelican/README_zh.md) | Advanced | AWV, an image registry, a model endpoint, and LoadBalancer support | `make build`, then `make run` |
| [Multica on AGC](multica-on-agc/README.md) · [中文](multica-on-agc/README_zh.md) | Advanced | AMD64 AGC, AWV, and an accessible image registry | Deploy the Helm chart, then run `make run` |
| [Paperclip on AGC](paperclip-on-agc/README.md) · [中文](paperclip-on-agc/README_zh.md) | Advanced | AMD64 AGC, Agent Sandbox, a registry, and RWO storage | `make setup`, then `make run` |
| [OpenClaw on AGC](openclaw-on-agc/README.md) · [中文](openclaw-on-agc/README_zh.md) | Advanced | AMD64 AGC, Cube, zonal CBS, and AWV | `make setup`, then `make run` |
| [Hermes Agent on AGC](hermes-on-agc/README.md) · [中文](hermes-on-agc/README_zh.md) | Advanced | AMD64 AGC, Cube, and AWV | `make setup`, then `make run` |
| [OpenCode on AGC](opencode-on-agc/README.md) · [中文](opencode-on-agc/README_zh.md) | Advanced | AMD64 AGC, Cube, zonal CBS, and AWV | `make setup`, then `make run` |
| [Open WebUI on AGC](open-webui-on-agc/README.md) · [中文](open-webui-on-agc/README_zh.md) | Advanced | AMD64 AGC, Cube, CBS, and AWV | `make setup`, then `make run` |
| [AgentScope Service on AGC](agentscope-on-agc/README.md) · [中文](agentscope-on-agc/README_zh.md) | Advanced | AMD64 AGC, Cube, CBS, and AWV | `make setup`, then `make run` |

Run commands from the example directory. Use its README to find the required inputs, expected output, and cleanup steps. Use the administrator guide when the cluster needs preparation.
