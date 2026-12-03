# Agent Cluster Cookbook

[简体中文](README_zh.md)

Runnable examples for Tencent Cloud Agent Cluster (AGC). Each example explains what you need in your own cluster, what to run, what success looks like, and how to clean up.

## Start here

| I want to | Interface | What I need | What I can verify |
| --- | --- | --- | --- |
| [Run Python in a sandbox](examples/e2b-code-interpreter/README.md) | E2B Python SDK through OpenKruise Agents | An existing AGC sandbox endpoint, tenant key, and Cube template | A sandbox runs a fixed Python calculation and is deleted through the API |

The E2B example is intended for a prepared pilot environment. See its [validation record](examples/e2b-code-interpreter/validation.md) for the checks completed on this edition.

```sh
make examples-list
make example-setup EXAMPLE=e2b-code-interpreter
```

Configure the example as described in its README, then run it from the root:

```sh
make example-run EXAMPLE=e2b-code-interpreter
```

You can also enter the example directory and run `make setup` and `make run`. See the [example index](examples/README.md) for prerequisites and entry points.

## Related examples

- [Run multiple Kubernetes Agents with a shared AWV workspace](https://github.com/TencentCloudAgentRuntime/ags-cookbook/tree/main/examples/dsh-awv-pelican)
- [Measure Pod startup on Agent Cluster](https://github.com/TencentCloudAgentRuntime/ags-cookbook/tree/main/benchmarks/agent-cluster)
- [Agent Cluster documentation](https://cloud.tencent.com/document/product/1814/138365)
