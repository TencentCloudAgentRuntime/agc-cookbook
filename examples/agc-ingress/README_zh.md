# 用 agc-ingress 自动唤醒暂停的实例

[English](README.md)

一个 HTTP 计数器只把计数存在内存里。第一次请求返回 `1`。暂停实例、确认原 Pod 已删除后，再向**同一地址发一次 POST**。agc-ingress 等待实例恢复，把这条请求交给它处理，计数变为 `2`。调用方无需查询实例状态或调用恢复 API。

## 方案说明

访问地址是 `https://{端口}-{实例 ID}.{入口域名}`。例如 `https://8080-demo42.ingress.example.com/increment` 通过 HTTPS 443 接入，`8080` 是应用在 Pod 内监听的 HTTP 端口。接入自己的服务时，把 `/increment` 换成业务路径。

暂停由实例管理方主动发起。示例给独立 Cube Pod 和暂停快照设置相同的路由标签，并在快照中固定源 Pod 的名称和 UID。网关用域名中的实例 ID 匹配路由标签。如果实例已暂停，网关创建或复用 `SameNode` 恢复，等新 Pod 就绪后转发原请求。

## 架构图

```mermaid
sequenceDiagram
    participant C as 调用方
    participant G as agc-ingress
    participant A as Cube
    C->>G: POST /increment
    G->>A: 转发到运行中的 Pod
    A-->>G: count=1
    G-->>C: count=1
    Note over A: 管理方暂停实例，原 Pod 删除
    C->>G: 再次 POST /increment
    G->>A: 根据暂停快照发起同节点恢复
    A-->>G: 新 Pod 就绪
    G->>A: 转发等待中的原请求
    A-->>G: count=2
    G-->>C: count=2
```

## 开始前准备

- 集群已启用 Cube 的 VM 暂停和同节点恢复。演示使用独立的命名空间，最小部署会创建它。演示期间原节点需保持可用。节点需有 `agc.cloud.tencent.com/cube-ready=true` 标签并能拉取 `python:3.12-slim`。可用 `COUNTER_IMAGE` 指定可访问的 Python 3.12 镜像。
- 本机需有 Bash、Make、Python 3.9+ 和 kubectl，能连通集群。演示账号需能在该命名空间读取、列举、监听和删除 Pod、PodSnapshot、PodRestore，创建 Pod 和 PodSnapshot，以及修改 PodSnapshot 标签。

在 Cookbook 根目录打开 Bash，替换 kubeconfig 路径。确认当前集群正确，且资源列表包含 `podsnapshots` 和 `podrestores`。

```bash
cd examples/agc-ingress
export KUBECONFIG="$HOME/.kube/agc-demo"
kubectl config current-context
kubectl api-resources --api-group=agc.cloud.tencent.com
```

## 部署 agc-ingress

**访问范围**　网关不校验调用者身份。能连到网关的客户端可按 ID 访问带路由标签的 Pod 上网络可达的 HTTP 端口，也能触发恢复。请仅向可信调用方开放入口，并通过网络策略限制可访问的业务端口。

选择一种接入方式。已有网关可直接跳到[使用现有网关](#使用现有网关)。

### 最小部署

[agc-ingress.yaml](agc-ingress.yaml) 通过 TKE 的 [内网 CLB](https://cloud.tencent.com/document/product/457/51258#创建内网负载均衡) 暴露单副本网关。CLB 将 TCP 443 流量透传到网关的 HTTPS 8443 端口。请在能访问该内网地址的机器上运行演示。创建 CLB 可能产生费用。

1. 准备一台可调度的 Linux AMD64 节点。网关使用公开镜像 `ccr.ccs.tencentyun.com/agc-cookbook/agc-ingress:v0.2.0`，可匿名拉取。
2. 使用具备创建命名空间和集群 RBAC 权限的账号。网关需在集群范围列举、监听 Pod、PodSnapshot 和 PodRestore。清单仅允许它在 `agc-counter-demo` 创建 PodRestore。
3. 本机准备 OpenSSL 1.1.1+。保持下列示例值与清单一致，确认集群内无人使用实例 ID `demo42`。

将 `subnet-REPLACE_ME` 替换为集群所在 VPC 内有可用 IPv4 地址的子网 ID。保留清单中的内网子网注解。

```bash
export AGC_NAMESPACE=agc-counter-demo
export AGC_DOMAIN=ingress.example.com
export AGC_ID=demo42
export ROUTE_LABEL=agc.cloud.tencent.com/pod-id
export AGC_CLB_SUBNET_ID=subnet-REPLACE_ME
export AGC_CA_FILE="$PWD/.local/ingress-demo.crt"
```

以下命令创建两个专用命名空间，并生成有效期为一天的自签名泛域名证书。证书覆盖 `*.ingress.example.com`，客户端仍使用具体实例域名，如 `8080-demo42.ingress.example.com`。

遇到同名资源时请停止操作，避免复用他人的资源。

```bash
(
  set -eu
  umask 077
  [[ "$AGC_CLB_SUBNET_ID" =~ ^subnet-[a-z0-9]+$ ]] || { echo "Invalid subnet ID" >&2; exit 1; }
  existing=$(kubectl get namespace/agc-ingress-demo "namespace/$AGC_NAMESPACE" \
    clusterrole/agc-ingress-demo clusterrolebinding/agc-ingress-demo \
    --ignore-not-found -o name)
  if [[ -n "$existing" ]]; then
    printf 'Already in use, stopping.\n%s\n' "$existing" >&2
    exit 1
  fi
  mkdir -p .local
  sed "s/subnet-REPLACE_ME/$AGC_CLB_SUBNET_ID/" agc-ingress.yaml > .local/agc-ingress.yaml
  kubectl create namespace agc-ingress-demo
  kubectl create namespace "$AGC_NAMESPACE"

  tmp=$(mktemp -d)
  trap 'rm -f "$tmp/tls.key"; rmdir "$tmp"' EXIT
  wildcard="*.${AGC_DOMAIN}"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$wildcard" \
    -addext "subjectAltName=DNS:$wildcard" -addext "basicConstraints=critical,CA:FALSE" \
    -keyout "$tmp/tls.key" -out "$AGC_CA_FILE"
  kubectl -n agc-ingress-demo create secret tls agc-ingress-tls \
    --cert="$AGC_CA_FILE" --key="$tmp/tls.key"
)
```

使用生成的清单创建网关并等待就绪。

```bash
(
  set -eu
  kubectl create --dry-run=server -f .local/agc-ingress.yaml
  kubectl create -f .local/agc-ingress.yaml
  kubectl -n agc-ingress-demo rollout status deployment/agc-ingress --timeout=180s
)
```

### 获取内网地址

```bash
kubectl -n agc-ingress-demo wait service/agc-ingress \
  --for=jsonpath='{.status.loadBalancer.ingress[0].ip}' --timeout=300s
kubectl -n agc-ingress-demo get service agc-ingress
AGC_CLB_IP=$(kubectl -n agc-ingress-demo get service agc-ingress \
  -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
export AGC_CLB_IP
```

确认 `TYPE` 为 `LoadBalancer`，`EXTERNAL-IP` 是所选子网内的 CLB 地址。`CLUSTER-IP` 仍是集群内部的 Service 地址。若 `EXTERNAL-IP` 为 `<pending>`，先查看 `kubectl -n agc-ingress-demo describe service agc-ingress` 的事件，检查子网、可用 IP 和 CLB 配额。

确认地址后[运行演示](#运行演示)。示例通过 `AGC_CLB_IP` 直连内网 CLB，同时使用实例域名发送 HTTP Host 和校验 TLS 证书，无需提前配置 DNS。

### 使用现有网关

通过内网 CLB 接入多个实例时，将 `*.ingress.example.com` 的 DNS 记录指向 CLB 地址，配置 TCP 443 透传，并在 agc-ingress 上安装客户端信任的泛域名证书。`AGC_DOMAIN` 只填写基础域名，不带 `*.` 前缀。

按实际环境设置以下变量。确认网关可访问 Pod 的 HTTP 8080 端口，并有权在演示命名空间创建 PodRestore。

```bash
unset AGC_CLB_IP AGC_CA_FILE
export AGC_NAMESPACE=team-a
export AGC_DOMAIN=ingress.example.com
export AGC_ID=demo42
export ROUTE_LABEL=agc.cloud.tencent.com/pod-id
```

选择集群内唯一的实例 ID，使用小写 DNS 标签，最长 58 个字符。`ROUTE_LABEL` 与网关的 `routeLabel` 一致。使用私有 CA 时，设置 `AGC_CA_FILE` 为可信 PEM 证书路径。

## 运行演示

```bash
make setup
make warm
make pause
kubectl -n "$AGC_NAMESPACE" get podsnapshot ingress-counter-pause
kubectl -n "$AGC_NAMESPACE" get pod ingress-counter --ignore-not-found -o name
# 上一条命令应无输出。此时只向 Kubernetes 查询状态。
make wake
```

暂停前先停止其他访问并等在途请求结束。暂停后，请勿用入口 URL 做探活，任何发往该实例的请求都可能提前唤醒实例。`make wake` 先确认原 Pod 和恢复对象都不存在，再发送一次 POST。恢复成功后，脚本移除已用快照的路由标签。

### 怎样判断唤醒成功

以下为示例输出，标识已缩写。

```text
agc-counter-demo/ingress-counter Ready  uid=1a21…
POST https://8080-demo42.ingress.example.com/increment
boot_id=ac18… count=1
Paused  snapshot=ingress-counter-pause restorable=true sourceState=Deleted Pod=absent
POST https://8080-demo42.ingress.example.com/increment
boot_id=ac18… count=2
Restored  uid=89db… node=node-1 policy=SameNode
PASS  New Pod UID, same process marker, count increased by one.
```

新 Pod 的 UID 变了，所在节点相同。[计数器](counter.py)只在进程启动时生成一次 `boot_id`。这个值保持不变、计数恰好增加 1，说明新 Pod 延续了暂停前的内存状态，并处理了这一次请求。

### 再次暂停和唤醒

保留 `.local/demo.json`，在同一目录重复执行以下命令。首轮成功后无需再执行 `make setup` 或 `make warm`。

```bash
make pause
make wake
```

每轮使用当前 Pod 的 UID 创建新快照，第二轮的快照名为 `ingress-counter-pause-2`。若没有其他请求，第二次唤醒返回 `count=3`，第三次返回 `count=4`，`boot_id` 始终相同。如果期间用 curl 增加了计数，下次暂停前先执行一次 `make warm`，它会再发一次 POST 并更新计数基线。

### 从自己的客户端访问

实例运行时，用 curl 再发一次相同请求，计数应增加 1。未配置 DNS 时，`--resolve` 将实例域名指向内网 CLB。

```bash
host="8080-${AGC_ID}.${AGC_DOMAIN}"
options=()
if [[ -n ${AGC_CLB_IP:-} ]]; then
  options+=(--noproxy '*' --resolve "$host:443:$AGC_CLB_IP")
fi
if [[ -n ${AGC_CA_FILE:-} ]]; then
  options+=(--cacert "$AGC_CA_FILE")
fi
curl -q --silent --show-error --fail --max-time 120 "${options[@]}" \
  --data '' "https://$host/increment"
```

## 排查和清理

| 现象 | 处理方法 |
| --- | --- |
| 409 | 检查实例 ID 是否重复，是否有多份可用的暂停快照带着相同路由标签 |
| 503 | 检查 Pod 就绪状态、快照是否可恢复、网关缓存是否同步、原节点是否可用 |
| 504 或客户端超时 | 恢复可能仍在继续。先检查 PodRestore 和业务结果，避免重复提交写请求 |

```bash
kubectl -n "$AGC_NAMESPACE" get pods,podsnapshots,podrestores
```

在原目录使用部署时的 Kubernetes 上下文和相同配置执行清理。保留 `.local/demo.json` 直到清理完成，脚本按 UID 核对身份，从最近一轮开始删除本次演示各轮的 PodRestore、PodSnapshot 和演示 Pod。请勿提前删除管理当前 Pod 的 PodRestore，否则控制器会删除该 Pod。

```bash
make cleanup
```

**仅在本次最小部署的所有资源都创建成功后执行。** 若中途出错，按创建记录逐项回收本次创建的资源，勿整份删除清单。核对集群和资源归属后卸载网关。删除 Service 后，请在 CLB 控制台确认自动创建的内网 CLB 已释放。两个命名空间会保留，确认空置后可自行回收。

```bash
kubectl delete -f .local/agc-ingress.yaml
kubectl -n agc-ingress-demo delete secret agc-ingress-tls
rm -f .local/ingress-demo.crt .local/agc-ingress.yaml
unset AGC_CLB_IP AGC_CLB_SUBNET_ID AGC_CA_FILE
```
