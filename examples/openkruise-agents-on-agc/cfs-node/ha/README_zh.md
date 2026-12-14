# 双 Manager 直连实验

[English](README.md) · [基础六步教程](../README_zh.md) · [实测结果](evidence.json)

两个 Manager 共享一个 Service。使用原版 E2B Python SDK 2.50.0，一个副本退出后，另一个副本能连接并释放运行中的原沙箱。本页默认关闭暂停。需要恢复已暂停的沙箱时，使用[动态 CFS 跨节点恢复实验](../vm/README_zh.md)。

## 如何工作

1. Manager 先验证既有 E2B Key 和独立工作区凭据，再检查 `subPath`。A、B 共用一个模板和 PV，分别持有自己的凭据。
2. 每个目录使用一个 Kubernetes Lease。副本按 `resourceVersion` 竞争更新，只有获胜方能领取预热 Cube。Manager 等待节点 CFS-CSI 和容器内标记检查通过后，记录沙箱、Pod UID、节点、卷句柄和到期时间。
3. 显式释放与到期回收共用解挂顺序。先核对绑定，在容器内正常解挂，再调用节点 `NodeUnpublishVolume`，最后删除 Sandbox 并释放 Lease。无法确认解挂结果时保留占用。

## 管理员操作

使用独立测试环境，完成[基础教程](../README_zh.md)第①至③步，跳过单副本部署。两个节点都必须能运行 Manager，并能拉取测试镜像。沿用之前的 Bash 终端、已有的 `E2B_API_KEY` 和干净的 `.lab`。确认 Manager 服务账号具备读取及更新同命名空间 Lease 的权限，部署者具备创建、删除测试 Lease 的权限。

```bash
export CFS_HA=yes CONFIRM_DEDICATED_MANAGER=yes
export CFS_RUNTIME_REPO=docker.io/openkruise/agent-runtime
test -n "${E2B_API_KEY:?}"
bash deploy.sh
k get deploy/cfs-direct-manager ds/cfs-direct-node
k get lease -l app=cfs-direct-manager
```

[构建脚本](../build.sh)先应用[直连补丁](../manager/manager.patch)，再应用[双副本补丁](leases.patch)。[部署配置](ha_config.py)生成本地 `.lab/proof-a` 和 `.lab/proof-b`，Manager 接收其 SHA-256 摘要。每个后端只能取得自己的凭据，不要把凭据写入 metadata、仓库、日志或客户端页面。

## 业务调用

使用[基础教程第⑤步](../README_zh.md)的集群内地址。通过受控方式把对应凭据放入业务后端的 `WORKSPACE_PROOF`。下面以 A 为例，B 同时换成 B 的凭据和 `agent-b`。

```python
import json, os
from e2b import Sandbox

opts = dict(
    api_url=os.environ["E2B_API_URL"],
    sandbox_url=os.environ["E2B_SANDBOX_URL"],
    api_key=os.environ["E2B_API_KEY"],
    api_headers={"X-Workspace-Proof": os.environ["WORKSPACE_PROOF"]},
    request_timeout=120,
)
s = Sandbox.create(
    "workspace-pool", timeout=600, **opts,
    metadata={
        "e2b.agents.kruise.io/create-on-no-stock": "false",
        "e2b.agents.kruise.io/csi-volume-config": json.dumps([{
            "pvName": "pv-cfs-workspace", "mountPath": "/workspace",
            "subPath": "agent-a", "readOnly": False,
        }]),
    },
)
try:
    peer = Sandbox.connect(s.sandbox_id, timeout=600, **opts)
    print(peer.files.read("/workspace/.workspace-id"))
finally:
    s.kill()
```

## 验收和回收

选择一条命令。默认检查越权、并发竞争、跨副本操作和 30 秒到期回收。第二条额外删除本实验中完成领取的一个 Manager Pod，强制另一副本接管。脚本把两个 Pod 分别转发到 `42980` 和 `42981`，Gateway 转发到 `42988`，仅用于准确指定副本。

```bash
bash run.sh
# OR
CONFIRM_MANAGER_FAILOVER=yes bash run.sh
```

同一目录竞争预期一个成功、另一个 409。跨目录领取和跨身份 connect、kill 均应为 403。接管后 Pod UID、容器 ID 和文件不变。客户端未调用 kill 时，检查 Manager 日志出现 `reaping`，两个 Lease 最终都应回到 `free`。确认无挂载残留后回收。

```bash
k get lease -l app=cfs-direct-manager -o json | jq '.items[] | [.metadata.name,.metadata.annotations.phase]'
k logs -l app=cfs-direct-manager -c controller --tail=-1 | grep 'CFS lease'
CONFIRM_ALL_RELEASED=yes bash cleanup.sh
```

## 适用边界

- 可信内网实验。共享上游 Key，证明的是定制 Manager 对指定 API 的访问控制。必须限制其他 Manager、Gateway、集群 API 的访问。未验证恶意租户隔离、凭据轮换或公网安全。
- 活跃租约由 Manager 每 3 秒扫描。示例创建超时范围 30–900 秒，上游超时临时延长至 3600 秒。不要把实验时限用于生产计费或故障保证。遇到 `locked`、`reaping` 或 `quarantine` 长时间未释放，保留客户端和卷，核对原 Sandbox、Pod UID 及两端挂载，切勿直接清空 Lease。
- 实测覆盖交付后单个 Manager Pod 退出。预热领取或解挂中途崩溃、节点失联和双副本同时退出都未验证。测试二进制依靠临时卷和脚本重新装载，长期运行需构建固定镜像。
- [旧实验记录](evidence.json)中的 `vm_experiment` 使用 `emptyDir`。节点发布成功，但容器看不到子挂载，延迟重试仍返回 503。新实验将挂载入口改为独立 CSI 卷，[两轮反向跨节点恢复都通过](../vm/evidence.json)。
