# 备选方案 · 在 Cube 内运行 CFS-CSI，直接通过 Manager 领取沙箱

[English](README.md) · [主教程](../README_zh.md) · [注入模板](cfs-csi.template.json) · [SandboxSet](sandboxset.yaml) · [实测结果](validation.json) · [推荐 · 节点级 CFS-CSI](../cfs-node/README_zh.md)

**目标**　两个 Agent 共用一个 SandboxSet 和一套腾讯云文件存储 CFS。领取时，业务后端传入 `agent-a` 或 `agent-b`。沙箱内始终读写 `/workspace`，释放沙箱后文件仍保留在对应目录。

```mermaid
flowchart LR
  Cloud["腾讯云 CFS API"] -->|"文件系统 ID + VPC → 挂载点"| PV["静态 CSI PV"]
  PV --> M
  App["可信后端 · E2B SDK"] -->|"模板名 + PV + subPath"| M["Manager"]
  M -->|"领取并挂载"| Pool["cfs-pool · 两个 Cube"]
  Pool --> A["Cube A · cfs-node"]
  Pool --> B["Cube B · cfs-node"]
  A -->|"NFSv4"| DA["同一 CFS /agent-a"]
  B -->|"NFSv4"| DB["同一 CFS /agent-b"]
  App -->|"命令与文件"| G["Gateway"]
  G --> A
  G --> B
```

**CFS-CSI 在哪里运行？** 本例使用腾讯云官方 `csi-tencentcloud-cfs` v2.0.6。每个 Cube 的 `cfs-node` 容器都运行一个 CSI Node 服务，由 [bridge.go](bridge.go) 启动和调用。集群无需为这条路径预先注册 CFS `CSIDriver`。复用 AGC 托管驱动请看[节点级 CFS-CSI](../cfs-node/README_zh.md)。

| 阶段 | 访问腾讯云 CFS 的方式 |
| --- | --- |
| ① 初始化、⑥ 独立回读 | 管理 Pod 通过 `spec.nfs` 访问同一挂载点，用于准备和核对数据 |
| ② 配置、③ 注入、④ 预热 | 静态 `spec.csi` PV 描述挂载点，预热 Cube 内准备好 CSI Node 服务 |
| ⑤ 领取、⑥ 释放 | `NodePublishVolume` 发布指定子目录，正常解挂后调用 `NodeUnpublishVolume`，最后释放沙箱 |

这里使用 `cfs-pool` 和 `e2b.agents.kruise.io/csi-volume-config` 直连 Manager。视频演示的 [本机适配服务](../cfs-subpath/README_zh.md) 使用 `workspace-pool` 和 `x-mounts`。两套流程分别部署，不能混用领取参数和解挂方式。

| 操作人 | 步骤 | 完成后得到什么 |
|---|---|---|
| 集群管理员 | ① 准备 CFS　② 绑定 PV/PVC | 一套共享存储、两个工作目录 |
| 集群管理员 | ③ 安装 CFS-CSI 注入模板　④ 创建预热池 | 可按需挂载目录的两个空闲 Cube |
| 业务后端与管理员 | ⑤ 领取并读写　⑥ 解挂并回读 | 两个沙箱使用不同目录的验证记录 |

**适用范围**　面向专用、可信的测试环境。使用已有的 AGC 集群、已适配 Cube 的 OpenKruise Agents 控制面及可用的 E2B 接口。原版 E2B SDK 无需修改。v0.6.0 公共 Chart 缺少本例的 csi 模板，需部署本目录的 Provider 和挂载辅助程序。共用 UID 和文件系统的目录映射不提供强租户隔离。

## ① 准备 CFS 和两个工作目录

### 1.1　在腾讯云上准备文件系统

打开[腾讯云 CFS 控制台](https://console.cloud.tencent.com/cfs)，选择 AGC 所在地域。可以使用已有的专用空白 CFS，或按下表新建。新建会产生云资源费用。**本例的存储后端是腾讯云 CFS，NFSv4 是访问协议。** 无需自行搭建 NFS 服务器。

| 操作 | 填写或检查 |
| --- | --- |
| 权限组 → 新建 | 仅允许初始化节点和两个 Cube 的实际来源地址读写。初始化节点需要创建目录和 `chown` 权限，按需临时授予，初始化后收回 |
| 文件系统 → 新建 | 选通用标准型（`SD`）、NFS、与 AGC 互通的 VPC 和子网，绑定专用权限组 |
| 文件系统详情 → 挂载点 | 确认可用，记录地域代码、文件系统 ID（`cfs-…`）、挂载点所在 VPC ID（`vpc-…`） |

参见[腾讯云 CFS 使用指南](https://cloud.tencent.com/document/product/582/11523)和[权限组配置](https://cloud.tencent.com/document/product/582/10951)。NFSv4 权限组变更后请预留约两分钟生效。请勿将业务数据盘用于此实验。

### 1.2　让管理机查询云上挂载点

准备两个支持原生 Sidecar、共享 PID 命名空间和 NFSv4 的 AMD64 Cube 节点。初始化节点还需支持 Kubernetes NFS 卷。管理机安装 Bash、Git、Go 1.25.9、Python 3.12、kubectl、jq 和 tar，具备 PV、Pod、ConfigMap、Deployment、SandboxSet 及 Pod exec 的管理权限。构建机需可访问 GitHub 和 Go 依赖，节点需可拉取本目录指定的镜像。

**执行 · 管理机**　先查看上下文，执行 export 前将 my-agc-context 和 sandbox-system 换成专用控制面的实际值。下列命令在同一个终端运行。

```bash
# 已有完整仓库时，直接进入 examples/openkruise-agents-on-agc/cfs-csi
git clone --depth 1 --filter=blob:none --sparse https://github.com/TencentCloudAgentRuntime/agc-cookbook.git
git -C agc-cookbook sparse-checkout set examples/openkruise-agents-on-agc/cfs-csi
cd agc-cookbook/examples/openkruise-agents-on-agc/cfs-csi
kubectl config get-contexts
export KUBE_CONTEXT=my-agc-context
export NAMESPACE=sandbox-system
source client.sh
k get nodes -L kubernetes.io/hostname,agc.cloud.tencent.com/cube-ready
k get deploy,svc
```

确认 Manager、Gateway、Controller 均就绪。Manager 使用长 ID（`enableShortSandboxId: false`），返回 `命名空间--Pod名`。如需镜像副本，请在此处设置 `PYIMAGE` 和 `CFS_IMAGE`，保持与默认镜像内容一致。同一命名空间应有 sandbox-injection-config，包含 agent-runtime 和 envd-volume。通过受控凭证工具向管理机注入 `TENCENTCLOUD_SECRET_ID`、`TENCENTCLOUD_SECRET_KEY`，临时凭证还需要 `TENCENTCLOUD_SESSION_TOKEN`。此次查询只需要 `cfs:DescribeCfsFileSystems` 和 `cfs:DescribeMountTargets` 两项读取权限。将下方三个示例值换成控制台实际值。云凭证不要写入脚本、PV、ConfigMap 或 E2B 请求。

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install 'tencentcloud-sdk-python-cfs==3.1.218'
export TENCENTCLOUD_REGION=ap-singapore
export CFS_FS_ID=cfs-example
export CFS_VPC_ID=vpc-example
python3 cloud_cfs.py
python3 cloud_cfs.py --cached
```

[cloud_cfs.py](cloud_cfs.py) 检查文件系统规格、协议、状态和 VPC，在目标 VPC 中只接受一个可用挂载点。`--cached` 打印内网 IPv4，应与控制台一致。后续脚本从本地 `.build/cloud-cfs.json` 取出地址作为 `CFS_SERVER`，无需填写 IP。缓存只含资源标识和挂载点地址，请勿提交。此后可撤销当前会话中的 CFS API 凭证。

### 1.3　初始化两个工作目录

将下方两个节点名替换成不同的 hostname 标签值。确认资源专用、CFS 为空后再设两个确认变量。

```bash
export CFS_NODE=node-a
export CFS_TARGET_NODE=node-b
export CONFIRM_EMPTY_CFS=yes
export CONFIRM_DEDICATED_MANAGER=yes
bash 01-prepare.sh
k logs cfs-lab-seed
```

**成功标志**　看到 seeded。脚本通过临时 Pod 用 NFSv4 兼容的客户端访问同一腾讯云 CFS，创建 /agent-a 与 /agent-b，属主设为 1000:1000，权限为 0750，并在各目录写入 .workspace-id。脚本会备份原注入配置到 .build/before.json。后文的 k 是 client.sh 定义的 kubectl 命令，已绑定上下文与命名空间。

## ② 创建并绑定 PV 和 PVC

**管理员操作。** 使用一个静态 PV 描述共享文件系统。Manager 需要读取 PV 的权限。领取时 SDK 引用 PV 名，两个 Agent 不需要各建一个 PVC。

| 配置项 | 本例取值 |
|---|---|
| PV / PVC | pv-cfs-workspace / cfs-shared |
| spec.csi.driver | com.tencent.cloud.csi.cfs |
| volumeAttributes | host 自动取自腾讯云挂载点，path 为 /，vers 为字符串 4 |
| 访问模式 / 回收策略 | ReadWriteMany / Retain |
| 容量 | 10Gi 为绑定声明值，不限制单个 Agent 的实际用量 |

**执行**　脚本依据环境变量生成 .build/storage.json，先做服务端预检，再创建静态 PV 和 PVC。完整 YAML 示例见 [cfs-pv-pvc.yaml](cfs-pv-pvc.yaml)。

```bash
bash 02-storage.sh
k get pv pv-cfs-workspace
k get pvc cfs-shared
k get pv pv-cfs-workspace -o json | jq '.spec.csi'
```

**成功标志**　PV、PVC 均显示 Bound，host 与 CFS 挂载点一致。此时尚未向业务容器挂载任何目录。

<a id="cfs-csi"></a>

## ③ 配置 CFS-CSI 注入模板

**管理员操作。** 这一步让预热 Cube 具备挂载能力。管理员配置一次，业务后端在第⑤步选目录。脚本会更新共享注入配置并重启 Manager，仅在专用控制面执行。

### 3.1　检查模板及挂载组件

[cfs-csi.template.json](cfs-csi.template.json) 是构建输入。它会生成 sandbox-injection-config 中名为 csi 的配置。先在本地查看三个部分。

```bash
jq '.mainContainer' cfs-csi.template.json
jq '.csiSidecar[] | {name,image,securityContext}' cfs-csi.template.json
jq '.volume' cfs-csi.template.json
```

| 模板字段 | 如何配置 | 作用 |
|---|---|---|
| mainContainer.volumeMounts | cfs-root 挂至 /run/csi/mount-root | 提供业务容器内的挂载位置 |
| csiSidecar[0] | install-cfs-cli，使用 PYIMAGE | 拼接并校验工具分片，安装存储工具和 /tool/bridge |
| csiSidecar[1] | cfs-node，启动 /tool/bridge serve，restartPolicy 为 Always | 在 Cube 内启动腾讯云 CFS CSI Node，执行挂载和解挂 |
| volume | cfs-tool、cfs-root 使用 emptyDir，cfs-parts 使用 projected | 分别存放辅助程序、挂载点和只读分片 |

cfs-node 使用 SYS_ADMIN、SYS_PTRACE、SYS_CHROOT 和 DAC_OVERRIDE。请先评估安全策略。主容器与辅助容器共享 Pod PID 命名空间，辅助程序把选定的 NFS 子目录挂入同一 Cube 的业务容器。初始模板中的变量由 render.py 填充，不能直接拿模板文件创建 ConfigMap。

### 3.2　构建工具并生成最终 JSON

**执行**　以下命令只在本地构建。默认镜像已按摘要固定。

```bash
bash 03-build.sh
jq '.csiSidecar[] | {name,image}' .build/cfs-csi.json
jq -r '.[].configMap.name' .build/parts.json
jq -r '.data["agent-runtime"]' .build/patch.json | jq '.mainContainer.lifecycle'
```

[build.sh](build.sh) 从 OpenKruise Agents v0.6.0 源码构建 Linux AMD64 存储工具。[provider.go](provider.go) 校验 CFS 地址、目录和挂载路径，[bridge.go](bridge.go) 调用 CSI NodePublishVolume 与 NodeUnpublishVolume。render.py 按当前二进制摘要生成分片名称，并将实际镜像、SHA-256 和分片列表写入 .build/cfs-csi.json。

| 模板占位符 | 来源 |
| --- | --- |
| `${PYIMAGE}` | [env.sh](env.sh) 中用于安装工具和运行业务容器的 Python 镜像 |
| `${CFS_IMAGE}` | [render.py](render.py) 中的腾讯云 CFS CSI Node v2.0.6 镜像 |
| `${SHA256}` | 当次编译的 `sandbox-runtime-storage` 的 SHA-256 |
| `${PARTS}` | `.build/parts.json` 中的 ConfigMap 引用数组 |

**成功标志**　容器列表依次显示 install-cfs-cli、cfs-node，分片清单非空。构建结果与 CFS_SERVER 绑定，不能混用其他环境的分片或摘要。

### 3.3　写入 ConfigMap 并启用 Manager 驱动

**执行**　先检查专用环境的 `csi` 配置。若已有配置，停止并由管理员评估合并方案。不要直接覆盖。

```bash
k get cm sandbox-injection-config -o json | jq '.data | keys'
bash 03-install.sh
```

[03-install.sh](03-install.sh) 依次创建 .build/part-*.json 对应的不可变 ConfigMap，将生成的 JSON 作为字符串写入 data.csi，并保留原配置中的其他键。补丁同时将 agent-runtime 的启动日志从 /proc/1/fd/1 调整至 /tmp/cfs-envd.log，以适配共享 PID 命名空间。随后为 Manager 加入驱动并等待滚动更新。

**脚本内部关键命令 · 无需重复执行**

```bash
k patch cm sandbox-injection-config --type=merge --patch-file .build/patch.json
k set env deployment/sandbox-manager DYNAMIC_STORAGE_DRIVER_LIST=com.tencent.cloud.csi.cfs
k rollout status deployment/sandbox-manager --timeout=180s
```

**验收**　从集群读回模板，与本地 JSON 做完整比较，再核对驱动名。

```bash
k get cm sandbox-injection-config -o json | jq -e --slurpfile want .build/cfs-csi.json '(.data.csi|fromjson)==$want[0]'
k set env deployment/sandbox-manager --list | grep '^DYNAMIC_STORAGE_DRIVER_LIST='
```

**成功标志**　返回 true，驱动列表显示 com.tencent.cloud.csi.cfs，Manager 滚动更新成功。若报 injection template csi not found，先确认 Controller 读取的命名空间与 ConfigMap，再检查 data.csi 是否可解析。

## ④ 创建双副本 SandboxSet

**管理员操作。** 使用 cfs-pool 模板，设置 replicas 为 2，按顺序引用 agent-runtime 和 csi。强制反亲和使两份预热实例分布在两个节点。模板中不配置固定的 subPath，业务目录在领取时确定。

**执行**　完整清单见 [sandboxset.yaml](sandboxset.yaml)。实际部署使用带有本次节点名、命名空间和镜像的 .build/pool.json。保留示例中的 tail -f /proc/self/stat 入口，辅助程序依靠它定位业务容器。

```bash
jq '.spec | {replicas,runtimes}' .build/pool.json
bash 04-pool.sh
k get sandboxset cfs-pool
k get pods -l app.kubernetes.io/name=cfs-pool -o wide
POD=$(k get pods -l app.kubernetes.io/name=cfs-pool -o jsonpath='{.items[0].metadata.name}')
k logs "$POD" -c install-cfs-cli
k logs "$POD" -c cfs-node --tail=10
```

**成功标志**　AVAILABLE 为 2，两个 Pod 位于不同节点。日志分别出现 Installed CFS provider 和 CFS bridge ready。若副本 Pending，先检查节点标签、资源余量和强制反亲和。

## ⑤ 用原版 E2B SDK 领取沙箱并传入 subPath

**管理员交付连接信息。** 提供 Manager 和 Gateway 的完整 URL、受控的 E2B_API_KEY、模板名及允许使用的工作区。管理员用内部 Manager 的 `POST /api-keys` 签发业务 Key，`teamName` 取本次命名空间。管理 Key 留在管理端。本次验收用一个受信后端 Key 验证两个目录，目录授权由后端负责。以下演示在管理机使用本地端口转发。保持两个后台进程运行，到第⑥步再关闭。

```bash
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward svc/sandbox-manager 41280:8080 >.build/manager.log 2>&1 &
MANAGER_PF=$!
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward svc/sandbox-gateway 41788:7788 >.build/gateway.log 2>&1 &
GATEWAY_PF=$!
export E2B_API_URL=http://127.0.0.1:41280
export E2B_SANDBOX_URL=http://127.0.0.1:41788
source .venv/bin/activate
python3 -m pip install 'e2b==2.50.0'
cat .build/manager.log .build/gateway.log
```

**业务后端配置。** 将用户身份映射到获准目录。下方只展示创建及校验。完整示例见 [claim.py](claim.py) 和 [verify.py](verify.py)。标记校验失败时禁止交付，进入第⑥步的管理端释放流程。实际验收由后面的脚本统一执行，不要另行领取。API Key 通过密钥管理服务注入后端，不交给浏览器。

```python
import json, os
from e2b import Sandbox

agent = "a"
path = {"a": "agent-a", "b": "agent-b"}[agent]
mount = dict(pvName="pv-cfs-workspace", subPath=path)
mount.update(mountPath="/workspace", readOnly=False)
meta = {}
meta["e2b.agents.kruise.io/csi-volume-config"] = json.dumps([mount])
meta["e2b.agents.kruise.io/create-on-no-stock"] = "false"
opt = dict(timeout=600, request_timeout=120)
opt["api_url"] = os.environ["E2B_API_URL"]
opt["sandbox_url"] = os.environ["E2B_SANDBOX_URL"]
opt["api_key"] = os.environ["E2B_API_KEY"]
sandbox = Sandbox.create(template="cfs-pool", metadata=meta, **opt)
if sandbox.files.read("/workspace/.workspace-id").strip() != path:
    raise RuntimeError("Workspace mismatch")
```

subPath 使用相对路径，metadata 中的挂载列表必须序列化成 JSON 字符串。示例只允许 agent-a 和 agent-b。新增目录时，需同步更新 provider.go、claim.py 的白名单和后端授权映射，重新构建并更新预热池。

**执行 · 管理机联合验收**　两份转发日志均应显示 Forwarding from。先向管理员取得有效 Key，已由环境注入时不用再次输入。脚本还会核对 Pod 和挂载状态，需要 Kubernetes 管理权限，业务调用只需要 E2B 接口。

```bash
if [ -z "${E2B_API_KEY:-}" ]; then
  read -r -s -p 'E2B API Key ' E2B_API_KEY
  echo
  export E2B_API_KEY
fi
bash 05-claim.sh
```

**成功标志**　看到 warm、两条 mounted 和 write。两条 mounted 均应包含 `csi_publish_verified=true`。脚本从各自的 `cfs-node` 日志核对官方驱动的 `NodePublishVolume` 请求和本 Pod 的目录发布记录，同时检查业务容器中实际的 NFSv4 来源。A、B 分别读到 agent-a 和 agent-b，Pod UID 和业务容器 ID 保持不变。两个沙箱各写 24 条记录。看到 Step 6 提示后进入下一步。

## ⑥ 安全解挂、释放沙箱并独立回读

**管理员操作。** 在上一步的终端按回车，脚本会先释放 A。等待超过 60 秒也会自动继续。保持端口转发，等待 complete 后执行回读命令。

**释放顺序**　停止写入并关闭文件，执行 /tool/bridge release，检查返回 UNPUBLISHED 及业务容器无残留 NFS 挂载，再用原版 SDK 调用 sandbox.kill()。A 释放后 B 用原容器写入并读取 sdk-continued，然后按同样顺序释放 B。以下是 verify.py 已执行的核心调用，k 为文件内的 Python 函数，无需手工重复。

```python
cmd = ["/tool/bridge", "release"]
result = k("exec", pod, "-c", "cfs-node", "--", *cmd)
if "UNPUBLISHED" not in result:
    raise RuntimeError("Unpublish failed")
check = ["cat", "/proc/self/mountinfo"]
info = k("exec", pod, "-c", "sandbox", "--", *check)
if " - nfs" in info:
    raise RuntimeError("NFS still mounted")
if not sandbox.kill():
    raise RuntimeError("Release failed")
```

**执行**　使用独立只读 NFS Pod 核对 CFS 上的文件，确认后关闭本轮本地转发。

```bash
bash 06-readback.sh
jq -r '.event' .build/final.jsonl
cat .build/readback.log
kill "$MANAGER_PF"
kill "$GATEWAY_PF"
unset E2B_API_KEY
```

**成功标志**　日志依次出现 released、B_continues、released、complete。两个 sdk-concurrent 文件的 SHA-256 与沙箱内结果相同，并出现 continued-ok。若解挂提示 busy，先排查未关闭的文件和工作目录，再重试正常解挂。请勿强制解挂或提前复用沙箱。

**验证结束**　释放实例后池子会补充空闲 Cube。如不再演示，确认没有领取中的实例，再将专用池缩为零。PV 采用 Retain，云文件系统仍单独保留并可能计费。下方两个脚本中，前者检查领取状态并缩容，后者恢复共享配置并滚动更新 Manager。先停止新领取，参阅[运维说明](OPERATIONS.md)，仅在确认结束实验时执行。

```bash
bash scale-down.sh
bash restore.sh
```

**可选的批量执行**　使用已有专用控制面，在 `examples/openkruise-agents-on-agc` 目录执行 `make setup MODE=cfs-csi` 代替步骤①至④的部署脚本。准备好第⑤步的 Python 环境、转发和 Key 后，执行 `make run MODE=cfs-csi` 代替领取和回读脚本。请勿与分步命令重复执行。

**云上复核**　用 [cloud_cfs.py](cloud_cfs.py) 重新查询了实测文件系统，挂载点地址与原始运行记录一致。重新生成的 PV/PVC、SandboxSet、注入配置和存储工具均与实测版本一致。此次复核未重新领取沙箱。

**实测范围**　2026 年 12 月 14 日，原版 E2B Python SDK 2.50.0、Manager 与 Gateway v0.6.0、腾讯云 CFS CSI Node v2.0.6，沿用含 Cube 适配的 Controller。两个节点上的写入窗口重叠 2.46 秒。A 释放后 B 继续写入，两个沙箱释放后独立回读通过。尚未验证纯上游控制面的全新安装、跨租户强隔离、超时自动回收、暂停恢复和故障接管。
