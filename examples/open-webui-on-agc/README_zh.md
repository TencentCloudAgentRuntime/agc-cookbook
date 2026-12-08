# 在 AGC 上运行 Open WebUI 和 Open Terminal

[English](README.md) · [实测记录](validation.md)

## 演示视频

https://github.com/user-attachments/assets/213c9ce8-9c8f-4e94-b241-db179c6c859d

[下载 MP4（1:31）](media/open-webui-on-agc-demo.mp4)

视频使用晓伊中文旁白和中文字幕。画面演示两个终端分别读写各自的 AWV，以及 A 跨节点接管后继续原对话。广州原生暂停与跨节点恢复使用此前的实测记录。演示模型使用固定响应。

## 方案说明

用 Open WebUI 管理用户、聊天和模型连接。每个普通用户只获授权访问自己的 Open Terminal。两个 Terminal 各运行在一个 Cube Pod 上，各用一块 `ReadWriteOncePod` AWV 挂载 `/home/user`。WebUI 使用标准节点、一个副本和 CBS 上的 SQLite。终端跨节点接管时，WebUI 和聊天库持续运行。

Terminal Service 只在集群内开放。WebUI 用独立的服务密钥代理终端请求，用户仅持 WebUI 会话。示例的 NetworkPolicy 只允许 WebUI 访问 Terminal，并关闭 Terminal Pod 出网。浏览器、远程桌面及内置代码解释器关闭，样例通过 Open Terminal 的命令和文件工具执行。

## 架构图

```mermaid
flowchart LR
    U["用户 A / B"] --> W["Open WebUI · 标准节点"]
    W --> S["聊天和配置 · SQLite / CBS"]
    W --> M["OpenAI 兼容模型"]
    W -->|"按账号授权"| A["Terminal A · Cube"]
    W -->|"按账号授权"| B["Terminal B · Cube"]
    A --> VA["AWV A · /home/user"]
    B --> VB["AWV B · /home/user"]
```

## 准备环境

准备至少两台同可用区的健康 AMD64 Cube 节点、`cube` RuntimeClass、支持 `ReadWriteOncePod` 的 AWV StorageClass，以及支持 `ReadWriteOnce` 的 CBS StorageClass。每块示例卷申请 10 GiB。原生暂停还要求集群提供 `PodSnapshot`、`PodRestore`、可用的快照发布存储和跨节点恢复能力。

默认使用 Open WebUI `v0.14.0-slim` 和 Open Terminal `0.19.0-openshift` 的 AMD64 镜像摘要，见 [部署脚本](deploy.py)。先确认节点可以拉取所用镜像。使用私有镜像时，将同摘要镜像复制到节点可访问的仓库，预建并标记示例命名空间，在其中创建镜像拉取 Secret，再设置 `WEBUI_IMAGE`、`TERMINAL_IMAGE` 和 `IMAGE_PULL_SECRET`。标记命令为 `kubectl label namespace "$NAMESPACE" app.kubernetes.io/part-of=open-webui-on-agc`。

## 部署并完成首个任务

在仓库根目录运行以下命令。替换 CBS StorageClass 和可用节点名。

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

在另一个终端保留相同环境变量，运行 `make -C examples/open-webui-on-agc configure`。它创建两个普通账号，为各账号绑定一个终端，并授予样例模型的访问权限。登录密码和终端密钥存放在 `$DEMO_STATE`。

1. 打开 `http://127.0.0.1:18086`，用 `a@example.com` 和 `a.password` 登录。
2. 在聊天输入框选择 `Workspace A`。打开机器菜单，将鼠标移到工作区条目上并从更多选项选择 **View files**，将 [A 的 sales.csv](sample/a/sales.csv) 上传到 `/home/user`。
3. 选用 `agc-terminal-fixture`，发送 `AGC_SUMMARY Sum sales.csv by category and save summary.csv on this machine.`。固定模型会命令真实 Terminal 运行 Python，再读回 `summary.csv`。聊天出现 `AGC_WORKSPACE_OK` 后，可从文件面板取回结果。A 应得到 `books,12` 和 `stationery,4`。
4. 另开浏览器会话，用 `b@example.com` 和 `b.password` 操作 `Workspace B`，上传 [B 的 sales.csv](sample/b/sales.csv)。B 应得到 `books,12` 和 `stationery,2`。

[浏览器验证脚本](browser.mjs) 使用 Playwright 提交聊天，通过 WebUI 的文件接口上传和逐字节校验结果，并在 `$DEMO_STATE` 记录聊天 ID。脚本需要 Node.js 和 `playwright-core`，可设 `CHROME_BIN` 使用已安装的 Chrome。示例命令在已提供依赖的环境运行：

```sh
node examples/open-webui-on-agc/browser.mjs http://127.0.0.1:18086 "$DEMO_STATE" a
node examples/open-webui-on-agc/browser.mjs http://127.0.0.1:18086 "$DEMO_STATE" b
```

接入真实模型时，在新部署中设置 WebUI 可达的 `MODEL_URL`、`MODEL_API_KEY`，以及供 `make configure` 授权的 `DEMO_MODEL_ID`。按模型原生工具调用流程验收。示例的固定响应验收使用自己的任务标记。

## 双终端跨节点接管

在 A 的任务完成后，用 [handoff.py](handoff.py) 从健康源节点切换到另一个健康节点。脚本读取 A 的已有聊天 ID 和该聊天的后台命令状态，等待旧 Pod 退出及 AWV CSI 报告卸载和持久化完成，再启动替换 Pod。

```sh
python3 examples/open-webui-on-agc/handoff.py "$NAMESPACE" a '<different-node>' \
  --endpoint http://127.0.0.1:18086 --state "$DEMO_STATE"
node examples/open-webui-on-agc/browser.mjs http://127.0.0.1:18086 "$DEMO_STATE" a resume
```

保持 Terminal A 的 Service 名称不变。脚本校验替换 Pod UID、目标节点、原 AWV 身份与两个文件的校验值。浏览器在原聊天提交第二轮，并核对相同的 CSV 内容。这个流程需要在健康源节点上确认写入已停止。

## Cube 原生暂停和跨节点恢复

使用独立命名空间，并设置 `MODE=checkpoint` 和不同的本地端口。取消双终端节点环境变量。按相同根入口运行 setup 和 run，再执行 access 和 configure。使用 `pause@example.com`、`pause.password`、`Workspace PAUSE` 及 A 的样例文件完成首轮。使用浏览器脚本时把参数 `a` 换成 `pause`。

```sh
export MODE=checkpoint
export NAMESPACE=open-webui-on-agc-checkpoint
export DEMO_STATE="$PWD/.state/$NAMESPACE"
export PORT=18087
unset TERMINAL_NODE_A TERMINAL_NODE_B
make example-setup EXAMPLE=open-webui-on-agc
make example-run EXAMPLE=open-webui-on-agc
```

等待聊天任务结束。启动已打开 AWV 文件的探针，再创建 Pause 类型的 VM 快照。源 Pod 需要能够调度到其他 Cube 节点，保持 hostname selector 未设置。

```sh
kubectl -n "$NAMESPACE" exec terminal-pause -c terminal -- sh -ec \
  'nohup python /opt/demo/fd-probe.py </dev/null >/tmp/awv-probe.log 2>&1 &'
kubectl -n "$NAMESPACE" exec terminal-pause -c terminal -- cat /tmp/agc-fd-ready.json
python3 examples/open-webui-on-agc/checkpoint.py "$NAMESPACE" terminal-pause \
  workspace-pause terminal-demo-snapshot terminal-pause-restored
node examples/open-webui-on-agc/browser.mjs "http://127.0.0.1:$PORT" "$DEMO_STATE" pause resume
```

最后重开原聊天继续操作，核对新 Pod 所在节点、原 AWV、Guest boot ID、Terminal 进程启动标识及文件校验值。探针检查原打开的文件描述符可从原偏移继续读。浏览器续跑使用同一聊天和 Terminal Service。

## 排查和清理

- 查看 `kubectl -n "$NAMESPACE" get pod,pvc` 和 Events，确认运行时、镜像、卷及健康状态。如遇 AWV `CreateVolume` 超时，先核对 provisioner 和目标节点，再用新的示例卷重试。若为首次卷分配临时固定节点，确认卷绑定后先以同一卷重建可跨节点调度的源 Pod，再拍快照。
- 按版本核对 Open WebUI 的模型和机器访问权限。普通用户只看见已授权的连接和模型。查看 `kubectl -n "$NAMESPACE" logs deploy/fixture` 可区分模型请求与工具结果。
- 验证结束后，先在示例命名空间删除对应的 `PodRestore` 和 `PodSnapshot`，再删除本例的 Deployment 和独立 Pod。确认没有 Pod 后删除示例命名空间，并检查 PVC、PV 与临时镜像仓库回收情况。密码和实际业务密钥保存在本地或 Secret。

Open Terminal 采用上游 [MIT 许可](https://github.com/open-webui/open-terminal/blob/v0.19.0/LICENSE)，示例保留 [Open WebUI 许可要求的原品牌](https://github.com/open-webui/open-webui/blob/v0.14.0/LICENSE)。此示例使用原生直连终端。[Terminals Operator](https://docs.openwebui.com/features/open-terminal/terminals/) 支持动态开通，需要按其生产许可及 AWV 访问模式单独评估。
