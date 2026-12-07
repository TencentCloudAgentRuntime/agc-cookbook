# 在 AGC Cube 中运行 OpenClaw

[English](README.md) · [原生暂停恢复](pause-resume_zh.md) · [验证记录](validation.md)

在 OpenClaw Control UI 里发起代码修复任务。OpenClaw 在 Cube 内修改文件、运行 Node.js 测试，并把结果回传到原会话。将 Gateway 调度到同可用区的另一节点后，可以打开原会话，继续使用同一工作区。

## 演示视频

https://github.com/user-attachments/assets/667721ea-980b-4052-94bc-a68c091b0475

[下载 MP4（2 分 25 秒）](media/openclaw-on-agc-demo.mp4)

视频配有晓伊中文旁白和字幕。从真实 Control UI 提交任务后，演示暂停 Cube、在另一台节点挂回原 AWV，再从原会话继续任务。演示使用固定模型响应。

## 方案说明

每位拥有者使用一个独立的 OpenClaw Gateway 和命名空间。Gateway 沿用上游 Kubernetes Deployment，在 Cube 中运行；OpenClaw 的 `exec` 在同一个 Cube 中执行。`openclaw-home-pvc` 使用 CBS 保存 Gateway 状态、会话和浏览器配对身份，`workspace` 使用 AWV 保存代码和结果。

示例用固定模型响应驱动加法修复、续跑和隔离测试。工具调用会在真实 Cube 中执行。这个示例只给受信任的测试拥有者使用，`exec` 可以执行本地命令。模型服务和转发代理使用普通 Pod。Gateway 通过私有入口提供 Control UI，由本机 `kubectl port-forward` 访问。

[OpenClaw Kubernetes 安装文档](https://docs.openclaw.ai/install/kubernetes) · [AGC 工作负载和跨节点存储示例](https://cloud.tencent.com/document/product/1814/138532)

## 架构图

```mermaid
flowchart LR
  user["浏览器 · OpenClaw Control UI"]
  subgraph ns["每位拥有者一个命名空间"]
    relay["普通 Pod · 私有 TCP 转发"]
    service["私有 Gateway Service"]
    fixture["普通 Pod · 固定模型响应服务"]
    subgraph cube["AGC Cube"]
      gateway["OpenClaw Gateway"]
      exec["exec · 修改代码并运行测试"]
    end
    cbs[("CBS · 会话及配对状态")]
    awv[("AWV · 代码及结果文件")]
  end
  user <-->|"本机端口转发 · WebSocket"| relay
  relay <--> service
  service <--> gateway
  gateway <-->|"工具调用和结果"| fixture
  gateway <-->|"执行与输出"| exec
  gateway <--> cbs
  exec <--> awv
```

## 准备集群

- 已连接可调度 Cube 和普通 Pod 的 AMD64 腾讯云 Agent 集群。跨节点验证还需要同 CBS 可用区的第二个 Cube 节点。
- RuntimeClass 为 `cube`。准备支持 `ReadWriteOnce` 的同可用区 CBS StorageClass 和支持 `ReadWriteOncePod` 的 AWV StorageClass。两者都要支持申请 10 GiB 存储。网络策略应允许 Pod 访问集群 DNS 和示例中的私有服务。
- 本机安装 `kubectl`、`make`、Python 3 和 `uv`，可以访问 GitHub 的上游清单。集群节点能够拉取 Docker Hub 上的 OpenClaw、Node.js 和 BusyBox 镜像。操作账号能管理测试命名空间及其工作负载和存储，并有 `pods/exec` 和 `pods/portforward` 权限。
- 示例固定 OpenClaw `2026.12.2`。如仅 OpenClaw 镜像需要使用镜像仓库，可设置 `OPENCLAW_IMAGE` 为相同 digest 的镜像，并用 `REGISTRY_AUTH_FILE` 指定只读拉取账号的 Docker 配置文件。

从仓库根目录开始。将 CBS 类名替换为本集群对应的值。

```sh
export OPENCLAW_NAMESPACE="openclaw-agc-$(date +%s)"
export CBS_STORAGE_CLASS=your-zonal-cbs-class
export AWV_STORAGE_CLASS=awv-btrfs
export OPENCLAW_LOCAL_PORT=19271

kubectl config current-context
kubectl get runtimeclass cube
kubectl get storageclass "$CBS_STORAGE_CLASS" "$AWV_STORAGE_CLASS"
make example-setup EXAMPLE=openclaw-on-agc
make example-run EXAMPLE=openclaw-on-agc
```

等终端显示 `Forwarding from 127.0.0.1`，在同一台电脑的浏览器打开上方输出的一次性链接。保持命令运行，直到验收完成。首次配对成功后，在同一浏览器打开 `http://127.0.0.1:19271/` 即可返回，实际端口以 `OPENCLAW_LOCAL_PORT` 为准。[Dashboard 配对说明](https://docs.openclaw.ai/cli/dashboard)

## 从 Control UI 跑第一条任务

在 **Main session** 发送下面的消息。开头的标记用来选择固定测试场景。

```text
OPENCLAW_AGC_FIRST. Repair sum.cjs so the addition test passes. Use the exec tool to run node --test sum.test.cjs. Put the first marker in result.txt and report it.
```

会话显示真实的 `exec` 调用、测试输出和回复 `OPENCLAW_AGC_FIRST_42`。在另一个终端使用相同的 kubeconfig 和命名空间，从仓库根目录核对测试报告和文件。

```sh
make -C examples/openclaw-on-agc verify
```

预期为 `1 pass`、`0 fail`，文件中有 `OPENCLAW_AGC_FIRST_42`。也可以部署第二个实例，使用新的 `OPENCLAW_NAMESPACE` 和端口。在第二个实例发送以 `OPENCLAW_AGC_SECOND` 开头的消息。该测试先检查其工作区没有 `result.txt`，再写入 `OPENCLAW_AGC_SECOND_42`。

## 跨节点重建并继续会话

1. 用 `kubectl -n "$OPENCLAW_NAMESPACE" get pods -l app=openclaw -o wide` 记录源节点，记录 Gateway Pod UID、两个 PVC 的 UID 和绑定的 PV，以及 `/workspace/result.txt` 的 SHA-256。选择同 CBS 可用区内另一个 Ready、可调度且标记为 `agc.cloud.tencent.com/cube-ready=true` 的节点，取其 `kubernetes.io/hostname` 标签值。
2. 执行 `kubectl -n "$OPENCLAW_NAMESPACE" scale deployment/openclaw --replicas=0`。等待旧 Pod 删除、CBS 从旧节点解除挂载，并确认旧节点的 AWV CSI 已完成旧 Pod 的 `node_unpublish_done`，同一卷已出现 `runtime_close_remote_ready`。需要集群管理员权限时，请其按旧 Pod UID 和 AWV 卷句柄核对。随后指定新节点并恢复单副本。

   ```sh
   TARGET_HOSTNAME=your-target-hostname
   kubectl -n "$OPENCLAW_NAMESPACE" patch deployment/openclaw --type=merge \
     -p "{\"spec\":{\"replicas\":1,\"template\":{\"spec\":{\"nodeSelector\":{\"kubernetes.io/hostname\":\"$TARGET_HOSTNAME\"}}}}}"
   kubectl -n "$OPENCLAW_NAMESPACE" rollout status deployment/openclaw --timeout=330s
   ```

3. 核对新节点和 Pod UID、两个原 PVC 及文件校验值。用同一浏览器刷新 Control UI 的原会话，确认仍显示 `OPENCLAW_AGC_FIRST_42`，然后发送下面的消息。

   ```text
   OPENCLAW_AGC_RESUME. In this same session, use exec to run node --test sum.test.cjs again, read the existing result.txt and append the resume marker. Report the tool result.
   ```

4. 会话显示 `OPENCLAW_AGC_RESUME_42`。`make -C examples/openclaw-on-agc verify` 应显示测试再次通过，`result.txt` 包含原标记和新的续跑标记。

## Cube 原生暂停恢复

[暂停恢复指引](pause-resume_zh.md)使用独立 OpenClaw Pod，通过 AGC 的 `PodSnapshot` 和 `PodRestore` 恢复原 Gateway 进程与会话。工作区可以放在 Cube 文件系统或 AWV 上。AWV 跨节点实测复用了原 PVC，暂停前打开的文件句柄在目标节点继续写入，原会话也完成了新任务。[验证记录](validation.md#december-7-native-cross-node-restore-with-awv)

## 排障

| 现象 | 检查 |
| --- | --- |
| Gateway Pod 为 Pending | 查看 Pod 事件和 PVC。确认 Cube 节点可调度、CBS 类与目标节点同区、AWV 支持 RWOP。跨节点重建时，检查旧 Pod 与卷的交接是否结束。 |
| 镜像拉取超时 | 查看 Pod 事件和节点到镜像仓库的连通性。在新加坡验证时，GHCR 拉取超时，Docker Hub 的同 digest 官方镜像可以拉取。 |
| 页面无法连接或要求再次配对 | 确认端口转发运行中、本机端口与部署时相同。链接失效时结束旧转发，再运行 `make example-run` 获取新的链接。 |
| UI 没有返回预期标记 | 核对消息开头的场景标记，再看 `kubectl -n "$OPENCLAW_NAMESPACE" logs deploy/openclaw-fixture` 的 `tool-result`。需查看工具错误时，可在会话里展开该次工具调用。 |

## 清理

结束端口转发。确认当前上下文和命名空间属于本次示例，按需先导出会话和文件。删除命名空间会删除 PVC，底层卷是否回收由 PV 回收策略决定。先记下 PV 名称，便于随后核对使用 `Retain` 策略的卷。

```sh
kubectl config current-context
kubectl get namespace "$OPENCLAW_NAMESPACE" --show-labels
kubectl -n "$OPENCLAW_NAMESPACE" get pvc
kubectl -n "$OPENCLAW_NAMESPACE" delete deployment openclaw openclaw-access openclaw-fixture
kubectl -n "$OPENCLAW_NAMESPACE" wait --for=delete pods --all --timeout=180s
kubectl delete namespace "$OPENCLAW_NAMESPACE"
```
