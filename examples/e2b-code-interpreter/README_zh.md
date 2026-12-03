# 用 E2B SDK 在 AGC 沙箱运行 Python

[English](README.md)

通过 OpenKruise Agents 创建一个 Cube 沙箱，执行固定的 Python 计算，校验输出并删除沙箱。示例使用原版 E2B Python SDK。

## 运行前

- 本地安装 `uv` 和 Python 3.12–3.14。
- AGC 已部署并配置 OpenKruise Agents。首次准备环境时，请集群管理员按[管理员说明](install.md)完成准备。
- 已拿到租户级 E2B API Key，并且该租户可以使用管理员给出的 Code Interpreter 模板。本示例会使用集群算力。

## 配置并运行

在本目录执行。

```sh
make setup
cp -n .env.example .env
```

按管理员交付的参数填写配置。真实 Key 只保存在本地 `.env` 或进程环境变量中。

| 参数 | 填什么 |
| --- | --- |
| `E2B_API_URL` | 用于创建和删除沙箱的 manager API 地址 |
| `E2B_SANDBOX_URL` | 用于运行 Python 的 gateway 地址 |
| `E2B_API_KEY` | 租户级 API Key |
| `AGC_E2B_TEMPLATE` | Cube Code Interpreter 模板 ID |

使用 HTTPS 地址。通过本机回环地址转发时可以使用 HTTP。

```sh
make run
```

成功时依次看到运行 ID、沙箱 ID、`Python result = 55` 和删除结果。创建、计算校验或清理失败时，命令以非零状态退出。

想观察 Python 变量如何在同一个 context 中延续，可以运行 `make notebook` 并按顺序执行 [Notebook](cookbook.ipynb)。其中的代码单元会创建并清理自己的沙箱。

## 清理和排查

计算失败时脚本也会请求删除沙箱。沙箱存活时间设为 300 秒。如果终端在清理前退出，或创建、删除结果不明，把运行 ID、时间、模板以及已知的沙箱 ID 交给管理员，确认是否仍有实例后再重试。

| 卡在哪一步 | 先检查什么 |
| --- | --- |
| 读取配置 | 四项参数是否齐全，两个地址是否对应各自的服务。 |
| 创建沙箱 | Key 权限、模板 ID、Cube 容量和节点是否能拉取模板镜像。 |
| 执行 Python | 数据地址、gateway 路由和 manager 是否返回有效的流量 token。 |
| 删除沙箱 | 在 manager 查询沙箱 ID，确认实际计算资源已消失。 |

已核对的环境和版本见[验证记录](validation.md)。
