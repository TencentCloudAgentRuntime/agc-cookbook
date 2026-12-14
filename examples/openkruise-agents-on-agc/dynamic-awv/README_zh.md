# 在领取预热 Cube 时动态挂载已有 AWV

[English](README.md) · [管理员复现步骤](runbook.md) · [实测记录](validation.md) · [节点级 CFS-CSI 视频](../README_zh.md#演示视频)

适用于业务已经为每个 Agent 准备好独立 AWV，希望多个 Agent 共用一个预热池，在领取时挂回各自原盘的场景。预热 Cube 启动时有独立的空挂载目录。收到领取请求后，集群内的 E2B 适配服务为这一块盘登记写入权，领取原预热 Cube，并在 Guest 看到 AWV 挂载后返回沙箱。

```mermaid
flowchart LR
    SDK["E2B SDK"] -->|"领取或销毁"| Adapter["AWV 生命周期适配服务"]
    Adapter -->|"校验 PVC 归属并登记写入"| PVC["原 PVC / PV"]
    Adapter -->|"领取 Ready Cube"| Manager["OpenKruise Manager"]
    Adapter -->|"挂载或解挂"| CSI["AWV 节点 CSI"]
    CSI -->|"按 Pod UID 隔离挂载目录"| Cube["预热 Cube"]
    Adapter -->|"核对 Guest 挂载"| Cube
    SDK -->|"命令和文件"| Gateway["OpenKruise Gateway"]
    Gateway --> Cube
```

## 业务方如何用

向管理员获取 E2B 生命周期地址、Gateway 地址、自己的 API Key、模板名和获准使用的 PVC 名。两个 Agent 可以使用同一个模板和容器内的 `/workspace` 路径，各自传入自己的 PVC 名。

```python
import os
from e2b import Sandbox

sandbox = Sandbox.create(
    template=os.environ["E2B_TEMPLATE"],
    volume_mounts={"/workspace": os.environ["E2B_WORKSPACE_PVC"]},
    api_url=os.environ["E2B_API_URL"],
    sandbox_url=os.environ["E2B_SANDBOX_URL"],
    api_key=os.environ["E2B_API_KEY"],
    timeout=600,
    request_timeout=105,
)
try:
    print(sandbox.commands.run("ls -la /workspace").stdout)
finally:
    sandbox.kill()
```

业务填 PVC 名。管理员侧读取其绑定 PV 的真实 `volumeHandle` 交给 AWV CSI。跨归属的申请被拒绝。同一块盘仍在用或正在解挂时，领取返回冲突。挂载失败会返回错误，SDK 不会拿到可用沙箱。

## 管理员如何提供

1. 在独立验证命名空间部署官方 OpenKruise Agents，并设置两个预热副本。创建两块测试 AWV，提前写入不同标记。
2. 部署适配服务与两个节点各自的 AWV 管理 Pod。每个预热 Pod 的挂载目录按 Pod UID 隔离。为两个业务 Key 分别登记对应的 PVC。
3. 将适配服务地址作为 E2B `api_url`，将官方 Gateway 作为 `sandbox_url`。测试使用 ClusterIP 和端口转发，Manager 的生命周期端口限制在受信组件内。
4. 业务方先停止写入，再调用 `kill()`。由 Guest 管理容器正常解挂，随后等待 AWV CSI 完成解挂及 PV 到达 `RemoteReady`。管理端这时才回收 Cube、释放写入登记。

验证器先让 A、B 在源节点领取，再把同一 SandboxSet 的空闲副本调往目标节点。A 释放后用同一个模板名和 PVC 重新领取，读回 41 并写入 42。B 保持原 Pod 和容器运行。这里验证的是文件接续，未测试进程恢复、超时回收、节点故障和适配服务高可用。[管理员步骤](runbook.md) · [返回主教程](../README_zh.md)
