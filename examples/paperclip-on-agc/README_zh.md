# 在 AGC 上运行 Paperclip

[English](README.md) · [验证记录](validation.md)

在 Paperclip 中创建 Issue，分派给 OpenCode Agent。每次 Run 创建一个 AGC Cube，执行加法修复和 Node.js 测试，再把工作区文件同步回 Paperclip。任务结束后回收该 Run 的 Sandbox、Pod 和临时 Secret。

## 演示视频

https://github.com/user-attachments/assets/1339b29f-fecd-4ae8-a917-0dd0881a38aa

[下载 MP4（2 分 09 秒）](media/paperclip-on-agc-demo.mp4)

视频配有晓伊中文旁白和字幕，展示部署架构、真实 Paperclip Issue、Cube 内的 Bash 测试、工作区回传和沙箱回收。演示使用固定模型响应。

## 方案说明

Paperclip 及 PostgreSQL 运行在集群普通节点，使用独立的持久卷。Kubernetes 插件的 `sandbox-cr` 后端创建 Sandbox CR，由 Agent Sandbox 控制器按 `RuntimeClass cube` 启动 Pod。示例使用集群内固定响应模型驱动真实 OpenCode 和 Bash，支持复现执行、回传和回收。

### 架构图

```mermaid
flowchart LR
  User["用户创建并分派 Issue"] --> Board["Paperclip Web / API"]
  Board --> DB["PostgreSQL + PVC"]
  Board --> Plugin["Paperclip Kubernetes 插件"]
  Plugin -->|每 Run 创建 Sandbox| CR["Agent Sandbox 控制器"]
  CR -->|RuntimeClass cube| Cube["Cube Pod · OpenCode + Git"]
  Fixture["固定响应模型 · ClusterIP"] -->|返回工具调用| Cube
  Cube -->|执行日志和工作区变更| Board
  Board --> Workspace["项目文件 + PVC"]
  Plugin -->|Run 结束回收| CR
```

## 1. 准备集群与镜像

- AMD64 AGC 集群提供 `cube` RuntimeClass、普通计算节点和支持 ReadWriteOnce 的 StorageClass。示例申请两块 10 Gi 的卷。
- 集群已安装 Agent Sandbox **v0.5.6**，并通过 `agents.x-k8s.io/v1alpha1` 提供 Sandbox API。安装前请核对是否有共享控制器。集群无法拉取控制器镜像时，先镜像同步到可访问的仓库。[Agent Sandbox v0.5.6](https://github.com/kubernetes-sigs/agent-sandbox/releases/tag/v0.5.6)
- 构建机需要 Docker Buildx、GitHub 和 npm 访问，部署机需要 Python 3.9+、kubectl 和镜像仓库访问。集群需要 CNI 执行 NetworkPolicy，允许 Cube 访问集群 DNS、Paperclip 和固定模型 Service。
- 构建前先登录自己的镜像仓库。部署端可通过 `REGISTRY_AUTH_FILE` 提供只读拉取凭据。配置文件的 `auths` 中使用内联凭据。

测试集群还没有 Agent Sandbox 时，可由集群管理员安装固定版本的核心控制器。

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
# 私有仓库需要拉取凭据时设置。已配置默认存储类时可省略 STORAGE_CLASS。
export REGISTRY_AUTH_FILE="$HOME/.docker/registry-pull.json"
export STORAGE_CLASS=cbs
```

把镜像仓库、凭据文件路径和存储类换成自己的环境值。部署时可使用仓库返回的镜像 digest。若构建机访问 npm 较慢，可传入可用的 `NPM_REGISTRY`。集群侧无需运行 npm 安装。上游版本为 Paperclip **2026.1202.0**、OpenCode **1.19.6** 和 Tini **0.19.0**。兼容补丁只补齐固定版本 `sandbox-cr` 租约的工作区目录。

## 2. 部署并访问

在示例目录执行 `make setup`，也可以从仓库根目录执行 `make example-setup EXAMPLE=paperclip-on-agc`。默认创建 `paperclip-cookbook` 和 `paperclip-cookbook-run`，已存在的其他部署会被拒绝。需要复跑时，可通过 `PAPERCLIP_NAMESPACE` 和 `PAPERCLIP_RUN_NAMESPACE` 指定两个空命名空间，运行命名空间要有连字符分隔的前缀和后缀。

```sh
make setup
kubectl -n paperclip-cookbook port-forward svc/paperclip-server 19104:3100
```

保持端口转发进程运行。Web 入口为 [本机 Paperclip 控制台](http://127.0.0.1:19104/)。示例先使用仅本机可达的入口完成管理员初始化。另设公网 Demo 时，在管理员初始化后关闭公开注册，设置匹配公网 URL 的受信任来源，再经 TLS 代理暴露 Web Service。

## 3. 提交任务并核对结果

在另一终端沿用镜像及命名空间配置。可以在仓库根目录运行：

```sh
make example-run EXAMPLE=paperclip-on-agc
PAPERCLIP_SMOKE_CASE=second make example-run EXAMPLE=paperclip-on-agc
```

首次执行通过 API 创建管理员、公司、环境、OpenCode Agent 和本地 Git 项目，提交并等待第一条任务。管理员凭据在本机 `.state/<命名空间>/admin.json`，脚本会输出路径。登录后打开 **AGC Cookbook → Cube task demo → Run**，能看到 Bash 工具日志中有一个测试通过。脚本分别核对：

1. 每个 Run 创建带独立 UID 的 Cube Pod。
2. Run 为 `succeeded`，日志中出现测试通过和任务标记。
3. `/paperclip/fixture-workspace/result.txt` 在服务端工作区包含对应标记。两轮依次预期 `PAPERCLIP_AGC_FIRST_42`、`PAPERCLIP_AGC_SECOND_42`。
4. 该 Run 的 Sandbox、Pod 和临时 Secret 回收。脚本随后通过管理 API 将 Issue 标为 Done。

第二条任务保留第一条的历史。固定模型仅响应预设测试输入，真实模型端到端执行需要另外验收。

## 4. 排障与清理

| 现象 | 检查 |
| --- | --- |
| Sandbox API 找不到，或 Pod 未使用 Cube | 核对控制器版本、API 版本、RuntimeClass 和集群 AMD64 节点。 |
| Cube 镜像拉取失败、OpenCode 等待 npm | 核对 Cube 侧到镜像仓库的可达性，以及部署镜像是否已预置 OpenCode 依赖。 |
| `spawn git ENOENT`、缺少远端路径、Git 回传报所有权错误 | 使用构建好的服务端和运行镜像。服务端含 Git 与租约补丁，运行镜像只为 `/workspace` 配置 Git 的 `safe.directory`。 |
| Run 迟迟未完成 | 在示例目录执行 `make status`，打开 Paperclip 中对应 Run 日志，并查看运行命名空间的 Sandbox 和 Pod。 |

完成演示后如需释放资源，先确认是本例的两个命名空间。删除命名空间会移除项目、数据库、PVC 和相关服务，保留 Demo 时跳过。共享 Sandbox 控制器由集群管理员管理。

```sh
app=${PAPERCLIP_NAMESPACE:-paperclip-cookbook}
run=${PAPERCLIP_RUN_NAMESPACE:-"$app-run"}
kubectl get namespace "$app" "$run" --show-labels
kubectl delete namespace "$run" "$app"
kubectl delete clusterrole,clusterrolebinding "$app-namespace-reader"
```

镜像及仓库凭据由各自仓库管理。删除仅用于本例的镜像和凭据前，核对没有其他环境引用。

[Paperclip Kubernetes Sandbox Provider](https://docs.paperclip.ing/reference/adapters/sandbox-providers/) · [Paperclip v2026.1202.0](https://github.com/paperclipai/paperclip/releases/tag/v2026.1202.0)
