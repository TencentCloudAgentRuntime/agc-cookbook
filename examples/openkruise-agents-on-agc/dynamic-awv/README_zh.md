# 在领取预热 Cube 时动态挂载已有 AWV

[English](README.md) · [管理员复现步骤](runbook.md) · [实测记录](validation.md)

**推荐为每个 Agent 分配一块独立的 AWV，统一挂到 `/workspace`。** 管理员为每个 Agent 创建独立 PVC。业务后端按授权查找 PVC，并用同一个模板领取预热 Cube，无需处理 `subPath`。集群内的适配服务校验归属、登记单写权限并确认挂载后再交付。

**释放沙箱时保留原 PVC 及其绑定的 PV。** 下一次领取时挂回同一块盘，换一个 Cube 也能接着读写。使用 COS 后端时，AWV 自动将变更同步到腾讯云对象存储，业务无需自行上传。跨节点交接前要等原卷完成远端提交。

正常停写并解挂后，确认 PV 为 `RemoteReady` 且原节点归属已清空，再向新节点交付。一次文件写入成功不能证明数据已提交到 COS。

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
