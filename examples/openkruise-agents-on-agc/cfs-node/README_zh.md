# 推荐方案 · 节点级 CFS-CSI 在领取预热 Cube 时挂载子目录

[English](README.md) · [返回 OpenKruise Agents](../README_zh.md) · [实测记录](validation.json) · [晓伊版演示视频（03:18）](../README_zh.md#演示视频)

管理员在 AGC 安装一次 **CFS** 组件。业务后端用原版 E2B SDK 从同一个 `workspace-pool` 领取 Cube，A、B 分别把同一文件系统的 `/agent-a`、`/agent-b` 映射为 `/workspace`。每个 Cube 内无需运行 CFS 驱动。

```mermaid
flowchart LR
  SDK["可信后端 · E2B SDK"] -->|"create / kill"| API["本机适配器"]
  API -->|"只领预热库存"| M["OpenKruise Manager"]
  API -->|"按 Pod UID 和节点选客户端"| O["节点 CSI 客户端"]
  O -->|"Publish / Unpublish"| D["托管 CFS DaemonSet"]
  D -->|"NFSv4 子目录"| S["Pod 专属 emptyDir 下的挂载点"]
  S -->|"挂载传播 + virtiofs"| C["Cube /workspace"]
  SDK -->|"命令与文件"| G["Gateway"]
  G --> C
```

**挂载流程**　[adapter.py](adapter.py) 校验 SDK 请求中的 `subPath`，将它转换成节点驱动的 `path`。运行中 Pod 的 `volumeMounts` 保持不变。节点插件负责挂载，Cube 只接收自己的目录。另一份[静态 NFS 实验](../cfs-subpath/README_zh.md)使用同名池，请分开部署。

仅用于可信的专用实验环境。节点客户端可以调用 CSI socket，虽然目录只读，调用仍有挂载权限。Cube 内有共享 PID 和用于正常解挂的 `guest-mount-admin`。本机两个端口模拟 A、B，用同一把已有测试密钥，不能代表租户身份。禁止对公网暴露。生产需要把目录归属绑定到已认证身份，隔离节点操作权限，补齐持久租约、超时和异常回收。

## ① 管理员安装节点插件

在 AGC 控制台选目标集群，进入 **集群组件 → 存储 → CFS（腾讯云文件存储）→ 完成**。已有 CFS 时直接查就绪情况。请勿再部署第二套同名驱动。该操作只安装组件，文件系统单独准备。

使用已适配 Cube 的专用 OpenKruise Agents v0.6.0 控制面，长 ID 模式，Manager、Gateway 和 `sandbox-injection-config` 在同一命名空间。准备两台可运行 Cube 的 AMD64 节点，确保能拉取注入模板和 [预热池](manifests.py) 的镜像。管理机需 Bash、kubectl、jq、Go 1.23+、Python 3.12、gzip、shasum 和管理测试资源、读取 PV、执行 Pod exec 的权限。以下命令在仓库根目录开始，同一终端运行，替换示例值。

```bash
cd examples/openkruise-agents-on-agc/cfs-node
python3 -m venv .lab/venv
source .lab/venv/bin/activate
python3 -m pip install -r ../requirements-sdk.txt
export KUBE_CONTEXT=my-context NAMESPACE=sandbox-system
kubectl --context "$KUBE_CONTEXT" -n kube-system get ds csi-nodeplugin-cfsplugin
kubectl --context "$KUBE_CONTEXT" get csinode -o custom-columns='NODE:.metadata.name,DRIVERS:.spec.drivers[*].name'
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" get deploy,svc
```

## ② 管理员准备一个云端文件系统

使用[腾讯云 CFS](https://console.cloud.tencent.com/cfs) 通用标准型 NFS，挂载点与两个节点网络互通。只授权实验节点。全新专用文件系统可在完整 checkout 中按以下命令查询挂载点、初始化目录、绑定静态 RWX PV/PVC。云 API 凭证从管理机的安全环境注入，只需查询文件系统和挂载点。已有本例的卷和标记时跳过此代码块，切勿重新初始化。

```bash
export CFS_NODE=node-a CFS_TARGET_NODE=node-b
export TENCENTCLOUD_REGION=ap-singapore CFS_FS_ID=cfs-example CFS_VPC_ID=vpc-example
export CONFIRM_EMPTY_CFS=yes CONFIRM_DEDICATED_MANAGER=yes
python3 -m pip install 'tencentcloud-sdk-python-cfs==3.1.218'
bash storage/01-prepare.sh
bash storage/02-storage.sh
```

初始化通过独立 NFS 管理 Pod 创建两个 `1000:1000`、`0750` 的目录和各自的 `.workspace-id`。新建时需有创建目录和调整属主的权限。已有环境须先设置 `CFS_NODE` 和 `CFS_TARGET_NODE`，均为与节点名一致的 hostname 标签值。

## ③ 管理员逐节点检查权限

```bash
export CFS_SERVER="$(kubectl --context "$KUBE_CONTEXT" get pv pv-cfs-workspace -o jsonpath='{.spec.csi.volumeAttributes.host}')"
source env.sh
k get pvc cfs-shared
k get pv pv-cfs-workspace -o yaml
bash preflight.sh
```

核对 PV 的 `host` 与控制台挂载点 IP 一致。预检在两个节点分别以 UID 0 和 1000 通过 kubelet 只读挂载同一 PVC，读取两个目录标记。四项均通过再继续。挂载成功仍可能无法读文件。

实测一台匹配 `root_squash` 的节点，普通 PVC 以 UID 0 读取失败，UID 1000 可读。该节点的 Cube 内两种身份均读失败。请检查[权限组规则](https://cloud.tencent.com/document/product/582/10951)、实际来源 IP、属主和目录执行权限。此示例需要管理探针与工作负载均能读取，选用已具备对应权限的专用节点。不要全局放开 root 或把目录改成 0777。

## ④ 管理员创建双副本预热池

```bash
export CONFIRM_DEDICATED_MANAGER=yes
python3 manifests.py pool | jq '.items[] | select(.kind=="SandboxSet")'
bash deploy.sh
```

[部署脚本](deploy.sh) 先做服务端预检，再备份并调整专用控制面的 `agent-runtime` 启动钩子。共享 PID 时 envd 日志写入容器自己的 `/tmp`。每个节点创建一个临时 [CSI 客户端](probe/main.go)，工作负载 Cube 无法访问节点插件 socket。`/mnt/awv` 是复用挂载辅助代码的内部目录名，无需 AWV。若原私库不可拉取且镜像固定了摘要，可在部署前设置 `export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime`，保留原 SHA256。确认池中两台 Cube 均 Ready 且位于不同节点。

## ⑤ 业务后端用原版 SDK 动态传入 subPath

从已有测试环境安全注入 `E2B_API_KEY`。运行下列命令会自动启动本机端口转发和适配器，执行 [verify.py](verify.py)，安全释放两个沙箱并独立回读。本机端口 41980、41981、41982、41988 必须空闲。

```bash
bash run.sh
```

下面是脚本中 A 的领取方式，供理解请求字段。B 使用端口 41982 和 `agent-b`。只有受信后端能选择这些映射。

```python
import json, os
from e2b import Sandbox

s = Sandbox.create(
    "workspace-pool", timeout=600, request_timeout=105,
    api_key=os.environ["E2B_API_KEY"],
    api_url="http://127.0.0.1:41981", sandbox_url="http://127.0.0.1:41988",
    metadata={
        "e2b.agents.kruise.io/create-on-no-stock": "false",
        "e2b.agents.kruise.io/csi-volume-config": json.dumps([{
            "pvName": "pv-cfs-workspace", "mountPath": "/workspace",
            "subPath": "agent-a", "readOnly": False,
        }]),
    },
)
try:
    print(s.files.read("/workspace/.workspace-id"))
finally:
    s.kill()
```

适配器核对 PV/PVC 绑定、Pod UID 和节点，调用 `NodePublishVolume`，确认 Cube 内真实挂载与标记均正确才返回沙箱。挂载失败时按第⑥步检查，禁止交付空目录。

## ⑥ 管理员核对解挂和持久化

```bash
jq -r '[.event,.agent,.uid,.node] | @tsv' .lab/adapter.jsonl
jq 'select(.event=="claimed" or .event=="b_kept_writing")' .lab/test.jsonl
cat .lab/leases.json
k get pods -l placement=cfs-workload -o wide
```

对照领取前后 Pod UID、容器 ID、重启次数和节点。A、B 各写入 24 条并发记录。停止 A 写入后，依次执行 guest 正常解挂、节点 `NodeUnpublishVolume`、Manager 释放。B 持续写入 200 条，覆盖 A 释放前后。两者都释放后，[独立只读 PVC](readback.py) 逐条比对内容，租约为 `{}`。不要用强制解挂或直接删除活跃 Pod 代替上述流程。

**2026-12-14 实测**　托管组件 1.1.15，节点驱动 v2.0.16，6/6 Ready。两个已有 `no_root_squash` 授权的实验节点完成两轮验证。A 的 `kill()` 调用期间，B 分别记录了 47 和 44 条写入。第二轮中，11 条落在节点解挂客户端调用窗口内，155 条落在 A 释放返回后。计数按写入时间戳统计，包含客户端调用开销，不能换算为驱动耗时。释放后预热池补齐 2 个 Ready 副本。

异常时保留 `.lab` 和节点客户端，停写并核实租约、Pod UID、PV 以及驱动日志。仅对明确已发布且尚未释放的本轮挂载，在独立终端运行 `kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward svc/sandbox-manager 41980:8080`，在原终端按实际 Agent 执行 `python3 recover.py a` 或 `python3 recover.py b`。状态不明时人工核对，脚本不处理超时、崩溃或重调度。

正常验收后执行 `bash cleanup.sh`，回收本轮池、客户端和回读 Pod，恢复启动钩子。保留托管组件、云文件系统、PV/PVC 和数据。下次使用新的工作目录，避免覆盖 `.lab` 备份。

也可以用 Make 执行。在专用控制面完成步骤①②，设置 `CFS_SERVER`、`CONFIRM_DEDICATED_MANAGER=yes` 和两台节点后，在示例目录运行 `make setup MODE=cfs-node`，代替步骤③④的预检与部署。注入测试 Key 后运行 `make run MODE=cfs-node` 代替 `bash run.sh`。清理仍在 `cfs-node` 目录中执行。
