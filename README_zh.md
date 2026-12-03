# Agent 集群 Cookbook

[English](README.md)

在自己的腾讯云 Agent 集群（AGC）上运行示例。每篇提供环境要求、运行步骤、预期结果和清理方法。

## 从这里开始

| 我想做什么 | 接入方式 | 运行前需要什么 | 怎么确认成功 |
| --- | --- | --- | --- |
| [在沙箱中运行 Python](examples/e2b-code-interpreter/README_zh.md) | 通过 OpenKruise Agents 使用 E2B Python SDK | 已准备好的沙箱入口、租户 Key 和 Cube 模板 | 沙箱返回固定计算结果，并通过 API 删除 |

E2B 示例面向已准备好的试点环境。本版通过的检查见[验证记录](examples/e2b-code-interpreter/validation.md)。

```sh
make examples-list
make example-setup EXAMPLE=e2b-code-interpreter
```

按示例说明填写配置，然后在仓库根目录运行。

```sh
make example-run EXAMPLE=e2b-code-interpreter
```

也可以进入示例目录执行 `make setup` 和 `make run`。从[示例索引](examples/README.md)查看各示例的前置条件和入口。

## 相关示例

- [让多个 Kubernetes Agent 共用一个 AWV 工作区](https://github.com/TencentCloudAgentRuntime/ags-cookbook/tree/main/examples/dsh-awv-pelican)
- [测量 Agent 集群 Pod 启动性能](https://github.com/TencentCloudAgentRuntime/ags-cookbook/tree/main/benchmarks/agent-cluster)
- [Agent 集群产品文档](https://cloud.tencent.com/document/product/1814/138365)
