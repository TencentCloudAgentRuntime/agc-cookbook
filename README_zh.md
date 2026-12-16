# Agent 集群 Cookbook

[English](README.md)

在自己的腾讯云 Agent 集群（AGC）上运行示例。每篇提供环境要求、运行步骤、预期结果和清理方法。

## 从这里开始

| 我想做什么 | 接入方式 | 运行前需要什么 | 怎么确认成功 |
| --- | --- | --- | --- |
| [用 agc-ingress 自动唤醒暂停的实例](examples/agc-ingress/README_zh.md) · [部署网关](examples/agc-ingress/README_zh.md#部署-agc-ingress) · [架构图](examples/agc-ingress/README_zh.md#架构图) | HTTPS、Cube 暂停与恢复 | 已启用 Cube 暂停恢复的集群，以及内网 CLB 子网或现有网关 | 原 Pod 删除后，向同一地址发一次请求，新 Pod 在原节点接着计数 |
| [在 AGC 上运行 OpenSandbox 和双 Agent 独立工作区](examples/opensandbox-on-agc/README_zh.md) · [方案说明](examples/opensandbox-on-agc/README_zh.md#方案说明) · [架构图](examples/opensandbox-on-agc/README_zh.md#架构图) | OpenSandbox SDK 1.2.0、Cube 和 AWV | 两台 AMD64 Cube 节点、OpenSandbox Controller 和 AWV | 两个 Agent 各用一块盘，A 跨节点挂回原盘时 B 持续写入 |
| [在 AGC 上用 OpenKruise Agents 提供 E2B 沙箱](examples/openkruise-agents-on-agc/README_zh.md) · [推荐 · 每个 Agent 一块 AWV](examples/openkruise-agents-on-agc/dynamic-awv/README_zh.md) · [方案说明](examples/openkruise-agents-on-agc/README_zh.md#方案说明) · [架构图](examples/openkruise-agents-on-agc/README_zh.md#架构图) | E2B Python SDK、OpenKruise Agents | 两个 AMD64 Cube 节点、AWV CSI 和 COS 后端 | 共用预热池，每个 Agent 挂自己的 PVC 到 `/workspace`。释放沙箱保留 PVC 和 PV。共享文件系统可选 [CFS](examples/openkruise-agents-on-agc/cfs-node/README_zh.md)。 |
| [用多个 Agent 生成、评审并发布网页](examples/dsh-awv-pelican/README_zh.md) | DeepSeek Harness、Kubernetes Jobs 和 AWV | 已启用 AWV 的集群、镜像仓库、模型入口和 LoadBalancer 支持 | 编写和评审 Agent 共用工作区，评审通过后发布网页 |
| [在 AGC 上运行 Multica 和 OpenCode](examples/multica-on-agc/README_zh.md) · [方案说明](examples/multica-on-agc/README_zh.md#方案说明) · [架构图](examples/multica-on-agc/README_zh.md#架构图) | Multica Helm Chart 和 Cube Runtime | AMD64 Agent 集群、AWV 和可访问的镜像仓库 | Issue 在 Cube 内执行 Bash 并回写结果，Pod 重建后原 Runtime 可以继续接单 |
| [在 Paperclip 中为每条 Run 启动一个 Cube](examples/paperclip-on-agc/README_zh.md) · [方案说明](examples/paperclip-on-agc/README_zh.md#方案说明) · [架构图](examples/paperclip-on-agc/README_zh.md#架构图) | Paperclip Kubernetes 插件和 Agent Sandbox | AMD64 Agent 集群、Agent Sandbox、镜像仓库和 RWO 存储类 | 两条 Issue 各自在独立 Cube 执行，回传工作区文件并回收对应沙箱 |
| [在 AGC Cube 中运行 OpenClaw](examples/openclaw-on-agc/README_zh.md) · [方案说明](examples/openclaw-on-agc/README_zh.md#方案说明) · [架构图](examples/openclaw-on-agc/README_zh.md#架构图) | 每位拥有者一个 Gateway 和 Cube，搭配 CBS 和 AWV | AMD64 Agent 集群、Cube、同可用区 CBS 和 AWV | Control UI 任务在 Cube 中执行，跨节点重建后可继续使用原会话和文件 |
| [在 AGC Cube 中运行 Hermes Agent](examples/hermes-on-agc/README_zh.md) · [方案说明](examples/hermes-on-agc/README_zh.md#方案说明) · [架构图](examples/hermes-on-agc/README_zh.md#架构图) | Hermes Runs API、独立 Cube 和 AWV | AMD64 Agent 集群、Cube 和 AWV | Hermes 生成订单汇总，跨节点重建后继续处理原会话和文件 |
| [在 AGC 上运行多副本 OpenCode](examples/opencode-on-agc/README_zh.md) · [方案说明](examples/opencode-on-agc/README_zh.md#方案说明) · [架构图](examples/opencode-on-agc/README_zh.md#架构图) | 双副本私有入口和独立 OpenCode V2 Cube | AMD64 Agent 集群、Cube、同可用区 CBS 和 AWV | 两个工作区并行，A 跨节点切换后继续使用原会话和代码 |
| [在 AGC 上运行 Open WebUI 和 Open Terminal](examples/open-webui-on-agc/README_zh.md) · [方案说明](examples/open-webui-on-agc/README_zh.md#方案说明) · [架构图](examples/open-webui-on-agc/README_zh.md#架构图) | 单 WebUI 和两个独立 Terminal Cube | AMD64 Agent 集群、Cube、CBS 和 AWV | 双用户在聊天中使用独立工作区，验证跨节点接管和原生恢复 |
| [在 AGC 上运行 AgentScope Service](examples/agentscope-on-agc/README_zh.md) · [方案说明](examples/agentscope-on-agc/README_zh.md#方案说明) · [架构图](examples/agentscope-on-agc/README_zh.md#架构图) | AgentScope API、Redis、每会话一个 Cube | AMD64 Agent 集群、Cube、CBS 和 AWV | 两个会话分别修复和测试代码，A 跨节点续用原会话和原 AWV |

先按示例 README 准备配置，再从仓库根目录检查环境并部署。

```sh
make examples-list
make example-setup EXAMPLE=agentscope-on-agc
make example-run EXAMPLE=agentscope-on-agc
```

也可以进入示例目录执行 `make setup` 和 `make run`。从[示例索引](examples/README.md)查看各示例的前置条件和入口。

## 性能基准

- [Agent 集群 Pod 启动性能测试](benchmarks/agent-cluster/performance-test-sop.md)提供串行和并行启动测试，记录启动耗时、成功率和稳定性。

## 文档和许可

- [Agent 集群产品文档](https://cloud.tencent.com/document/product/1814/138365)
- DeepSeek Harness + AWV 示例和 Agent 集群 Pod 启动性能测试从 AGS Cookbook 迁入，保留[原许可和署名](LICENSE-AGS-MATERIALS.txt)。
