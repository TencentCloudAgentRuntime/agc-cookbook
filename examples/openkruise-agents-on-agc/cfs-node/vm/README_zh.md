# 动态 CFS 工作区随 Cube 跨节点恢复

[English](README.md) · [基础教程](../README_zh.md) · [两轮记录](evidence.json)

适用于多个 Agent 共用腾讯云 CFS、领取预热 Cube 时选择 `subPath` 的场景。独立工作盘仍首选[每个 Agent 一块 AWV](../../dynamic-awv/README_zh.md)。本实验使用原版 E2B Python SDK 2.50.0，直连两副本 Manager，无本机适配器。管理员需要定制 OpenKruise Agents v0.6.0 的 Manager 和 Controller。仅安装公共 Chart 无法复现。

## 业务方怎样使用

管理员提供 Manager 和 Gateway 地址、E2B Key 及该目录专用的凭据。A 与 B 使用相同模板、PV、`/workspace`，分别使用自己的 `X-Workspace-Proof`。暂停前停止写入，关闭文件并离开工作目录。先保存沙箱 ID，恢复时使用原 ID。

```python
import json, os, uuid
from e2b import Sandbox

opts = dict(api_url=os.environ["E2B_API_URL"],
            sandbox_url=os.environ["E2B_SANDBOX_URL"],
            api_key=os.environ["E2B_API_KEY"],
            api_headers={"X-Workspace-Proof": os.environ["WORKSPACE_PROOF"]},
            request_timeout=260, retries=0)
volume = dict(pvName="pv-cfs-workspace", subPath="agent-a",
              mountPath="/workspace", readOnly=False)
a = Sandbox.create("workspace-pool", timeout=600, metadata={
    "e2b.agents.kruise.io/create-on-no-stock": "false",
    "e2b.agents.kruise.io/csi-volume-config": json.dumps([volume]),
}, **opts)
sid = a.sandbox_id
path = "/workspace/check-" + uuid.uuid4().hex
a.files.write(path, sid)
a.commands.run("sync")
if not a.pause():
    raise RuntimeError("Check the lease and PodSnapshot")
a = Sandbox.connect(sid, timeout=600, **opts)
assert a.files.read(path) == sid
a.files.write(path, "resumed")
a.kill()
```

## 为什么要增加一个空目录卷

```mermaid
sequenceDiagram
    participant SDK
    participant M as Manager
    participant D as Node CSI + guest
    participant C as Controller + AGC
    SDK->>M: create(subPath=agent-a)
    M->>D: publish under source Pod UID and verify marker
    M-->>SDK: original sandbox ID
    SDK->>M: pause()
    M->>D: guest detach, then NodeUnpublishVolume
    M->>C: PodSnapshot (VM, Pause)
    C-->>M: Ready, source Pod removed
    M-->>SDK: paused, directory reserved
    SDK->>M: Sandbox.connect(original ID)
    M->>C: PodRestore (DifferentNode)
    C-->>M: Ready, new UID and node
    M->>D: publish again and verify /workspace/.workspace-id
    M-->>SDK: same sandbox, original process
```

原方案把子目录发布到目标 Pod 的 `emptyDir`。跨节点恢复后，CSI 返回成功，原进程却看不到挂载，重试仍返回 503。现在只把同一个文件系统中的专用空目录绑定为 `pv-cfs-slot → cfs-slot`，通过 `HostToContainer` 挂到 `/mnt/awv`。这里沿用模板路径名，底层为 CFS。节点客户端把授权子目录发布到 `pods/<当前 UID>/volumes/kubernetes.io~csi/pv-cfs-slot/mount/workspace`。工作负载通过 `/workspace` 访问。根目录只供初始化和管理员回读使用。

**仅给空目录 PV 配置 `mountOptions: [nosharecache]`。** 默认参数下，父子挂载设备号相同，驱动报告解挂成功后子挂载仍存在。父卷报 `device is busy`，快照停在 `SourceDeletionPending`，残留子挂载还导致 `CSI submounts differ from checkpoint`。修正后重新创建预热池，节点挂载表显示父子设备号不同，A 暂停后子挂载消失。空目录只放一个只读权限的空 `workspace` 占位目录，禁止存放业务数据。不要给共享数据卷增加此选项，参见 [NFS 缓存风险](https://man7.org/linux/man-pages/man5/nfs.5.html)。

## 管理员部署

**1. 准备专用集群。** 完成[基础教程](../README_zh.md)①至③，停在 `cfs-node` 目录。使用全新实验命名空间和独立控制面，确认没有其他工作负载。两台 AMD64 节点都需要 Cube、托管 CFS 插件、AGC 原生 VM 快照和跨节点恢复能力。按[双副本实验](../ha/README_zh.md)准备 Lease 权限和已启用认证的 E2B Key。节点客户端能调用 CSI socket，辅助容器有挂载权限，内部 HMAC 不提供传输加密。仅限隔离的可信测试网络。

```bash
k get crd podsnapshots.agc.cloud.tencent.com podrestores.agc.cloud.tencent.com
k get sandbox -A
export AGC_CFS_SLOT="/agc-slot-$(openssl rand -hex 6)"
CONFIRM_NEW_SLOT=yes bash vm/slot.sh
k get pvc cfs-shared cfs-slot
k get pv pv-cfs-slot -o jsonpath='{.spec.mountOptions}'
```

首次执行 [slot.sh](slot.sh) 需要在专用 CFS 根下新建目录的权限。已有本例空目录卷时跳过创建，使用 `export AGC_CFS_SLOT="$(k get pv pv-cfs-slot -o jsonpath='{.spec.csi.volumeAttributes.path}')"`。

**2. 部署实验 Controller。** [构建脚本](controller.sh)将命名空间写入[补丁](controller.patch)。请预留 `workspace-pool-`、`vm3-plain-`、`vm3-awv-` 名称前缀。以下镜像步骤适用于单容器 `manager` 使用 `/manager` 的独立测试 Deployment，使用自己的镜像仓库。已有快照权限时跳过两条 RBAC 创建命令。实测使用相同二进制经临时卷装载，以下镜像发布方式供管理员复现。

```bash
bash vm/controller.sh
ctl=agents-sandbox-controller
sa=$(k get deploy "$ctl" -o jsonpath='{.spec.template.spec.serviceAccountName}')
k create role cfs-vm-snapshots --verb=get,create --resource=podsnapshots.agc.cloud.tencent.com,podrestores.agc.cloud.tencent.com
k create rolebinding cfs-vm-snapshots --role=cfs-vm-snapshots --serviceaccount="$NAMESPACE:$sa"
k get deploy "$ctl" -o json | jq -e '.spec.template.spec.containers | length==1 and .[0].name=="manager" and ((.[0].command // ["/manager"])[0]=="/manager")'
base=$(k get deploy "$ctl" -o jsonpath='{.spec.template.spec.containers[0].image}')
printf '%s' "$base" > .lab/original-image
export VM_IMAGE="registry.example.com/lab/cfs-controller:$(shasum -a 256 .lab/controller | cut -c1-16)"
ctx=$(mktemp -d .lab/image.XXXXXXXX)
cp .lab/controller "$ctx/manager"
chmod 0555 "$ctx/manager"
printf 'FROM %s\nCOPY manager /manager\n' "$base" > "$ctx/Dockerfile"
docker build --platform linux/amd64 -t "$VM_IMAGE" "$ctx"
docker push "$VM_IMAGE"
k set image deployment/"$ctl" manager="$VM_IMAGE"
k rollout status deployment/"$ctl" --timeout=180s
```

**3. 部署并验证。** [构建脚本](../build.sh)依次应用直连、HA、[VM Manager](manager.patch) 补丁，并切换[节点客户端](client.patch)和[辅助容器](worker.py)。辅助容器在恢复后保留旧环境变量，通过签名请求、沙箱主机名和当前目标 UID 核验请求。切勿混用普通模式的预热池或旧快照。

```bash
export CFS_HA=yes CFS_VM=yes CONFIRM_DEDICATED_MANAGER=yes CONFIRM_VM_CONTROLLER=yes
export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime
test -n "${E2B_API_KEY:?}"
bash deploy.sh
bash vm/run.sh
```

核对两台节点上的父挂载实际含 `nosharecache`，并检查暂停后源 UID 的 `mount/workspace` 消失。管理员可在相应节点的 CFS 插件容器里只读查看 `/proc/self/mountinfo`，按 `pv-cfs-slot` 过滤。业务接入使用 `cfs-direct-manager:8080` 和 `sandbox-gateway:7788`，通过安全渠道分别交付 `.lab/proof-a` 和 `.lab/proof-b`。[验收脚本](run.sh)仅在管理机回环地址转发两个副本与 Gateway，以指定不同副本处理领取和恢复。

## 验收与故障处理

[A 的探针](vm.py)核对预热 Pod UID、沙箱 ID、Sandbox UID、快照和恢复对象。两轮均跨节点，PID 及内存随机值不变，计数从 41 到 42。`/tmp` 与原 CFS 文件均可读，独立只读 Pod 读回恢复后的新写入。暂停时重复领取 A 返回 409。[B 的探针](pair.py)保留原容器，两轮分别完成 110、113 次写入、`fsync` 和回读，其中在记录暂停完成到恢复完成之间分别有 20、23 次。最终两把 Lease 都为 `free`。这是两次独立实验，每个沙箱只恢复一次。

Manager 等待暂停完成的上限为 60 秒。超时、恢复失败或工作区标记不匹配时，保留锁和现场。依次核对源 Pod 删除、快照 `Ready` 与 `restorable`、目标 UID、父子挂载、目录标记。禁止仅凭 CSI 返回成功清锁、强制卸载或交付空目录。未覆盖暂停中断自动修复、同一沙箱反复暂停或节点宕机。

```bash
k get sandbox,podsnapshot,podrestore
k get lease -l app=cfs-direct-manager -o json | jq '.items[] | [.metadata.name,.metadata.annotations.phase]'
k logs -l app=cfs-direct-manager -c controller --tail=500 | grep 'CFS '
```

## 回收

仅在租约均为 `free`、无业务子挂载、快照和恢复对象已回收后执行。使用上面的镜像示例时，确认期间没有其他版本变更。保留 CFS、两对 PV/PVC 和文件供复用。只删除本次新建的 RBAC。

```bash
CONFIRM_ALL_RELEASED=yes bash cleanup.sh
test "$(k get deploy "$ctl" -o jsonpath='{.spec.template.spec.containers[0].image}')" = "$VM_IMAGE"
k set image deployment/"$ctl" manager="$(cat .lab/original-image)"
k rollout status deployment/"$ctl" --timeout=180s
# Only if created in step 2
k delete rolebinding cfs-vm-snapshots
k delete role cfs-vm-snapshots
```
