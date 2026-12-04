# 在 AGC 上运行 Multica

[English](README.md) · [验证记录](validation.md)

在客户自己的 Agent 集群上部署 Multica，为研发团队提供一个常驻的 Coding Agent 执行环境。团队成员在 Issue 中发起任务，在原 Issue 查看执行日志和 Agent 回复。

## 演示视频

https://github.com/user-attachments/assets/01002aae-eb6e-4b58-a42d-b06ae871d6c5

[下载 MP4（2 分 09 秒）](media/multica-on-agc-cookbook.mp4)

视频配有中文旁白和字幕，介绍方案架构和部署流程，并展示如何在 Issue 中触发任务、在 Cube 中执行 Bash，以及在原 Issue 查看 Agent 回写的结果。演示使用固定模型响应。

## 方案说明

- **任务管理**。使用上游 Helm Chart 部署 Multica Web、API 和 PostgreSQL。Multica 负责团队协作、任务分派和 Run 状态。数据库和附件使用各自的 PVC。
- **任务执行**。每个团队可以部署一个常驻 Cube Runtime。Pod 中的 Multica daemon 向 API 注册、领取 Run、调用 OpenCode，并将执行日志和结果送回 Multica。示例从单团队、单 Runtime、单并发开始。
- **工作区与团队边界**。AWV PVC 挂载到执行 Pod 的 Home 目录，保存 daemon 身份和工作文件。实测在 Run 完成后将执行 Pod 重建到另一节点，原 Runtime 重新上线，旧文件仍可读取。同一 Runtime 的 Run 共用一个 Cube 和该 Runtime 的凭据。划分团队边界时，为各团队配置独立的 Runtime、PVC 和凭据，并限制 Runtime 的可见范围。

[Multica 任务执行流程](https://multica.ai/docs/how-multica-works) · [AGC 工作区](https://cloud.tencent.com/document/product/1814/138532) · [本例验证记录](validation.md)

## 架构图

```mermaid
flowchart TB
    User["研发人员 · 在 Issue 中 @ Agent"]

    subgraph AGC["客户 AGC 集群"]
        subgraph Service["Multica 服务 · 上游 Helm Chart"]
            direction LR
            Web["Multica Web"] --> API["Multica API"]
            API --> DB[("PostgreSQL · 数据库 PVC")]
            API --> Uploads[("附件 PVC")]
        end

        subgraph Cube["常驻执行端 · Cube Pod"]
            direction LR
            Daemon["Multica daemon"] -->|"启动 CLI"| CLI["OpenCode"]
            CLI -->|"工具输出"| Daemon
        end

        AWV[("AWV PVC · daemon 身份与工作文件")]
        Fixture["固定模型响应服务 · 验收用"]
    end

    User --> Web
    Daemon <-->|"注册、领取 Run、回写日志和回复"| API
    Daemon -->|"保存身份"| AWV
    CLI -->|"读写工作文件"| AWV
    CLI -->|"Chat Completions"| Fixture
    CLI -. "可接入" .-> Model["客户模型服务"]
    CLI -. "按仓库授权访问" .-> Git["企业 Git"]
```

验收时，固定模型响应服务返回工具调用，实际 Bash 命令由 OpenCode 在 Cube 内执行。接入客户模型时，OpenCode 改用所配置的 Chat Completions 服务，并按同样的流程验证多轮工具调用和结果回写。

## 准备环境

- 具备 Kubernetes 访问权限的 AGC 测试集群，有就绪的 AMD64 Cube 节点、`cube` RuntimeClass、支持 `ReadWriteOncePod` 和 `fsGroup: 1000` 的 `awv-btrfs` 存储类。示例使用 `cbs` 为数据库和附件各申请 10 GiB。可在 values 文件中改成环境中合适的存储类。
- 构建机安装 Bash、Helm、kubectl、`envsubst`、Python 3、curl、OpenSSL 和 `crane`，可以访问上游发布地址，并已登录一个集群可拉取的镜像仓库。
- 本例固定 Multica `v0.14.0` 和 OpenCode `v1.19.6`。使用随附的固定模型响应先验证任务链路时，无需购买模型额度。 [Multica 自托管指南](https://github.com/multica-ai/multica/blob/v0.14.0/SELF_HOSTING.md#kubernetes-deployment-alternative) · [OpenCode v1.19.6](https://github.com/anomalyco/opencode/releases/tag/v1.19.6)

下面的命令从本示例目录运行。先核对当前的 Kubernetes 上下文，再填写自己的镜像路径和登录邮箱。

```bash
kubectl config current-context
export NAMESPACE=multica-demo
export IMAGE_PREFIX=registry.example.com/your-team
export MULTICA_RUNTIME_IMAGE="$IMAGE_PREFIX/multica-opencode:0.14.0-1.19.6"
export MULTICA_LOGIN_EMAIL=your-test-email@example.com

make setup
./build-runtime-image.sh "$MULTICA_RUNTIME_IMAGE"
kubectl create namespace "$NAMESPACE"
```

## 1. 部署 Multica 服务

创建登录签名密钥和 PostgreSQL 密码。首次部署时执行以下命令，后续升级复用该 Secret。

```bash
{
  printf 'JWT_SECRET=%s\n' "$(openssl rand -hex 32)"
  printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 16)"
} | kubectl -n "$NAMESPACE" create secret generic multica-secrets --from-env-file=/dev/stdin
```

如果节点只能访问内网镜像仓库，先镜像两个上游 AMD64 制品，然后在 Helm 命令中增加 `--set-string "images.backend.repository=$IMAGE_PREFIX/multica-backend" --set-string "images.frontend.repository=$IMAGE_PREFIX/multica-web"`。使用私有仓库时，先为这个示例的命名空间配置授权的拉取凭据。该版本的上游 Chart 使用默认 ServiceAccount，可在此专用命名空间的默认 ServiceAccount 上配置 `imagePullSecrets`。

```bash
crane copy --platform linux/amd64 ghcr.io/multica-ai/multica-backend:v0.14.0 "$IMAGE_PREFIX/multica-backend:v0.14.0"
crane copy --platform linux/amd64 ghcr.io/multica-ai/multica-web:v0.14.0 "$IMAGE_PREFIX/multica-web:v0.14.0"
```

使用私有镜像时，将 `REGISTRY_AUTH_FILE` 指向仅包含本示例仓库凭据的 Docker 鉴权文件，然后在示例命名空间配置拉取凭据。

```bash
kubectl -n "$NAMESPACE" create secret generic multica-registry \
  --type=kubernetes.io/dockerconfigjson --from-file=.dockerconfigjson="$REGISTRY_AUTH_FILE"
kubectl -n "$NAMESPACE" patch serviceaccount default --type=merge \
  -p '{"imagePullSecrets":[{"name":"multica-registry"}]}'
```

```bash
helm upgrade --install multica oci://ghcr.io/multica-ai/charts/multica \
  --version 0.14.0 -n "$NAMESPACE" \
  -f control-plane.values.yaml \
  --set-string "backend.config.accessAllowedEmails=$MULTICA_LOGIN_EMAIL" \
  --wait --timeout 8m

kubectl -n "$NAMESPACE" port-forward --address 127.0.0.1 svc/multica-frontend 18083:3000
```

打开 [Multica 测试页面](http://localhost:18083)，用上面的邮箱请求验证码。测试实例未配置邮件服务时，从另一个终端查看 `kubectl -n "$NAMESPACE" logs deploy/multica-backend --since=5m` 里的验证码。登录后创建工作区，记下 URL 中的工作区 slug。在个人设置的 **API Tokens** 创建一个短期 PAT，将它保存到仅当前用户可读的文件。此流程使用本地端口转发和邮箱白名单，组织内长期使用可按上游指南配置正式域名和邮件。 [Multica 登录与验证码](https://github.com/multica-ai/multica/blob/v0.14.0/SELF_HOSTING.md#step-5--log-in)

## 2. 注册 Cube Runtime

将下方的 workspace slug 和 PAT 文件路径换成自己的值。固定模型响应服务只对样例命令生成 Bash 工具调用，并根据工具返回值生成回复。实际 Bash 命令由 Cube 内的 OpenCode 执行。如果节点无法直拉固定响应服务使用的 `node:22-bookworm`，也需镜像该镜像，并修改 `smoke-model.yaml`。

```bash
export MULTICA_WORKSPACE=your-workspace-slug
export MULTICA_PAT_FILE=/path/to/your/multica-pat

kubectl -n "$NAMESPACE" create secret generic multica-runtime-auth --from-file=pat="$MULTICA_PAT_FILE"
kubectl -n "$NAMESPACE" create secret generic model-auth --from-literal=key=fixture-only
kubectl -n "$NAMESPACE" create configmap smoke-model --from-file=smoke-model.mjs
kubectl -n "$NAMESPACE" apply -f smoke-model.yaml
kubectl -n "$NAMESPACE" rollout status deploy/smoke-model --timeout=2m
kubectl -n "$NAMESPACE" create configmap multica-opencode-config --from-file=opencode.json=opencode.example.json

make run
```

如需接入自己的模型，在应用前复制并修改 `opencode.example.json`。填写 OpenAI 兼容的 Chat Completions 服务地址、支持工具调用的模型 ID 和该模型的上下文限制。将模型密钥从私有文件写入 `model-auth` 的 `key`，并用自己的配置文件创建 `multica-opencode-config`。这时可以跳过固定响应服务的部署。模型上线验收包含多轮工具调用和结果回写。 [OpenCode 自定义模型配置](https://opencode.ai/docs/migrate-v1/#providers)

在 Multica 工作区打开 **Runtimes**。运行时名称为 `Opencode (runtime-a)`，状态应为 **Online**。然后在 **Agents** 创建一个 Agent，绑定该 Runtime 并选 `agc/agc-smoke` 或所配置的实际模型。Pod `Running` 后还需等到 Runtime 注册在线。

## 3. 验收 Issue 和工作区

1. 创建一个测试 Issue，在评论输入 `@`，从列表里选中刚创建的 Agent。把下面整行命令作为评论中的代码发出，请 Agent 执行并回复 stdout。使用固定响应时，可以直接复制。

   ```sh
   printf '42\n' > answer-fixture.txt && grep -qx 42 answer-fixture.txt && echo MULTICA_AGC_FIXTURE_42
   ```

2. 打开 Issue 的执行日志。成功时同一个 Run 有 Bash 工具输出 `MULTICA_AGC_FIXTURE_42`、Run 状态为 **Completed**，Issue 中也有 Agent 回复。核对 Cube 中的文件实际包含 `42`。

   ```bash
   kubectl -n "$NAMESPACE" get pods -l app=runtime-a \
     -o 'custom-columns=NAME:.metadata.name,CLASS:.spec.runtimeClassName,NODE:.spec.nodeName'
   kubectl -n "$NAMESPACE" exec deploy/runtime-a -- sh -c \
     'file="$(find "$HOME/workspaces" -type f -name answer-fixture.txt -print -quit)"; test -n "$file" && cat "$file"'
   ```

3. Run 完成后执行 `kubectl -n "$NAMESPACE" rollout restart deploy/runtime-a`，等待 Deployment 和原 Runtime 就绪，重新读取文件。再在新 Issue 的评论中 `@` 同一 Agent，执行下面一行，按相同方式核对新文件和回复。需要验证跨节点时，可以在重建前将 Deployment 的节点选择器指向另一台就绪的 Cube 节点，并核对重建前后的 Pod UID、节点、PVC UID 和 Runtime ID。

   ```sh
   printf '42\n' > answer-rebuilt.txt && grep -qx 42 answer-rebuilt.txt && echo MULTICA_AGC_REBUILT_42
   ```

如果出现 `ImagePullBackOff`，检查节点能否访问镜像仓库及拉取凭据。如果 PVC Pending，检查存储类和卷容量。如果 Pod 就绪而 Runtime 离线，先看 `kubectl -n "$NAMESPACE" logs deploy/runtime-a`，核对 PAT、workspace slug 和 Pod 到 Multica API 的连接。 [本例验证记录](validation.md)

## 清理

保存所需的验证结果后，卸载 Helm Release，并删除本次创建的执行端和固定响应服务。确认专用命名空间里已无 Pod 后，再删除命名空间。此操作会删除数据库、附件和工作区 PVC。仅为本例准备的镜像可以从自己的仓库一并清理。

```bash
helm uninstall multica -n "$NAMESPACE"
kubectl -n "$NAMESPACE" delete deployment "${RUNTIME_NAME:-runtime-a}" smoke-model --ignore-not-found
kubectl -n "$NAMESPACE" get pods
# 确认已无 Pod 后执行。
kubectl delete namespace "$NAMESPACE"
```
