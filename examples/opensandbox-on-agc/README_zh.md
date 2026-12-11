# 在 AGC 上运行 OpenSandbox 和双 Agent 独立工作区

[English](README.md)

用原版 OpenSandbox Python SDK 在腾讯云 Agent 集群（AGC）运行两个 Agent。A 和 B 各用一块 Agent 工作区卷（AWV），都挂到自己的 `/workspace`。A 安全释放旧 Cube 后，在另一台节点挂回原盘接着执行。B 在原 Cube 上持续写入。

## 演示视频

https://github.com/user-attachments/assets/24a2dac3-c03b-40ec-b00e-2068eab50ee9

[下载 MP4（1:57）](media/opensandbox-on-agc-demo.mp4)

视频使用晓伊旁白和中文字幕，回放 AGC 复跑的实测记录。**0:27** 展示原版 SDK 操作，**0:57** 回放 A 安全解挂期间 B 继续写入，**1:13** 展示 A 跨节点挂回原盘。

## 方案说明

集群管理员准备 OpenSandbox 1.2.0 的 CRD 和 Controller，选择两台健康的 Cube 节点，并在两个独立的测试命名空间中各创建一个 AWV PVC。示例在两个命名空间分别部署原版 Helm Chart 的 Server 和 Gateway，共用 Controller。Server 使用 BatchSandbox **模板模式**，通过模板设置 Cube RuntimeClass 和节点选择条件，并在创建沙箱时接收业务指定的 PVC。

业务开发者安装原版 `opensandbox==1.2.0`。管理员提供对应的 Server 地址、Gateway 访问方式、API Key 和 PVC 名称。SDK 调用 Server 创建和释放沙箱，通过 Server 返回的 Gateway 地址读写文件、执行命令。示例通过本地端口转发访问两个服务，每个命名空间使用独立凭据。

### 架构图

```mermaid
flowchart LR
    SDK["业务端 / OpenSandbox Python SDK 1.2.0"]
    CTRL["共用 OpenSandbox Controller 1.2.0"]

    subgraph A["Agent A 命名空间"]
        SA["Server A"]
        GA["Gateway A"]
        BA["BatchSandbox A"]
        A1["源节点上的原 Cube"]
        A2["目标节点上的新 Cube"]
        VA["PVC A / AWV A"]
        SA --> BA
        GA --> A1
        GA --> A2
        BA --> A1
        BA -.-> A2
        A1 -->|"释放旧挂载"| VA
        A2 -->|"挂回原工作区"| VA
    end

    subgraph B["Agent B 命名空间"]
        SB["Server B"]
        GB["Gateway B"]
        BB["BatchSandbox B"]
        B1["源节点上的原 Cube"]
        VB["PVC B / AWV B"]
        SB --> BB --> B1
        GB --> B1
        B1 -->|"持续写入"| VB
    end

    SDK --> SA
    SDK --> GA
    SDK --> SB
    SDK --> GB
    CTRL --> BA
    CTRL --> BB
```

## 环境准备

- 准备可访问的 AGC kubeconfig 上下文、两台已就绪且可调度的 AMD64 Cube 节点，以及 `RuntimeClass/cube`。节点需有 `agc.cloud.tencent.com/cube-ready=true` 标签，AWV CSI 在两台节点都应就绪。示例默认使用 `awv-btrfs` StorageClass 和 `WaitForFirstConsumer` 绑定模式。
- 集群已安装 [OpenSandbox 1.2.0 的 Kubernetes CRD 和 Controller](https://github.com/opensandbox-group/OpenSandbox/tree/62a64f0b48cdd6b410f36e53c74dc7559c87719a/manifests)。本示例复用 Controller，单独部署两套 Server 和 Gateway。
- 管理员可以安装 Helm Release、创建测试命名空间和 PVC，并授予 Gateway 跨命名空间 `list/watch` BatchSandbox 的只读权限。验证脚本还会读取节点、PV、测试工作负载、测试凭据和 AWV CSI 节点日志。Server 的写权限限定在各自的命名空间。
- 客户端安装 Git、Helm、kubectl、Make 和 uv。示例使用 Python 3.13 虚拟环境。本地需空出 `19080`、`19081`、`19288`、`19289` 端口。

## 部署和运行

从 Cookbook 仓库根目录执行。用目标集群的 kubeconfig 上下文和两台目标节点的 `kubernetes.io/hostname` 标签值。选择一个未使用过的前缀。如果节点需要镜像加速，先[配置集群可达的镜像仓库](#使用集群可达的镜像仓库)。

```sh
export CONTEXT='your-agc-context'
export SOURCE_NODE='source-node-hostname'
export TARGET_NODE='target-node-hostname'
export PREFIX='opensandbox-awv-example'

kubectl --context "$CONTEXT" get nodes -l agc.cloud.tencent.com/cube-ready=true \
  -L kubernetes.io/hostname
kubectl --context "$CONTEXT" get runtimeclass cube
kubectl --context "$CONTEXT" get storageclass awv-btrfs

make example-setup EXAMPLE=opensandbox-on-agc
make example-run EXAMPLE=opensandbox-on-agc
```

部署会创建 `<prefix>-a` 和 `<prefix>-b`，安装两套 Server 和 Gateway，并在源和目标节点预拉执行镜像。验证脚本使用 `127.0.0.1` 端口转发，退出时关闭。如果要选用其他适配的存储类、指定已拉取的上游仓库，或自定义报告位置，可向 Make 传入 `STORAGE_CLASS`、`UPSTREAM` 或 `EVIDENCE`。

### 使用集群可达的镜像仓库

默认从 Docker Hub 拉镜像。节点拉取超时，可将 AMD64 镜像复制到集群可达的仓库，仓库名使用 `server`、`ingress`、`execd` 和 `python`，保留 [lab.py](lab.py) 中的镜像摘要及 Server、Gateway 的 Release 标签。部署和运行使用同样的环境变量。私有仓库需指定仅有拉取权限的 Docker 配置绝对路径。

```sh
export OPENSANDBOX_LAB_MIRROR='registry.example.com/opensandbox-lab'
export OPENSANDBOX_LAB_PULL_CONFIG='/path/to/pull-only/config.json'
```

使用公开仓库时，可省略 `OPENSANDBOX_LAB_PULL_CONFIG`。

### 业务方怎么用 SDK

[verify.py](verify.py) 是完整的 SDK 示例。每个 Agent 调用 `Sandbox.create()`，开启 `secure_access=True`，把管理员准备好的 `PVC` 挂到 `/workspace`。将 `createIfNotExists=False` 和 `deleteOnSandboxTermination=False` 一起传入，PVC 由管理员管理。脚本使用 SDK 各自上传订单 CSV 和 1 MiB 测试文件，通过 `sandbox.commands.run()` 执行 Python，用 `sandbox.files` 读取结果。第一轮 A 得到 **195**，B 得到 **70**。

跨节点接续时，先用 SDK 释放 A 的旧沙箱。管理员侧确认旧 Pod 消失、PVC 没有其他使用者、CSI 日志中出现匹配旧 Pod UID 和原卷标识的 `node_unpublish_done`，且卷进入 `RemoteReady`。随后只调整 Server A 的 BatchSandbox 模板，再用原版 SDK 在目标节点创建沙箱，挂回同一个 PVC。新沙箱读取原测试文件和结果，把 A 的结果接着算到 **200**。这条流程在另一台健康节点启动新的沙箱和 Python 进程，并接续 AWV 中的文件状态。

### 验收结果

脚本输出 `passed`，并在示例目录生成 `.local/<prefix>-validation.json`。核对下面四项。

| 验收项 | 预期结果 |
| --- | --- |
| 双 Agent 独立用盘 | 并发写入各自工作区，PVC UID 和 CSI 卷标识均不同。双方看不到对方的标记文件，Gateway 拒绝将任一方凭据用于另一方的路由。 |
| A 跨节点接续 | 节点、Pod UID 和沙箱 ID 变更，PVC UID、PV 和 CSI 卷标识保持一致。1 MiB 文件完整，新沙箱读到 195，再写入 200。 |
| B 持续写入 | B 的沙箱 ID、Pod UID 和容器 ID 保持一致，容器零重启。A 解挂、解挂后等待接续及接续成功后三段均有已确认的 `fsync` 写入，文件中的序列与回执完整对应。 |
| 安全回收 | A 和 B 的沙箱最终释放，两块 PVC 保留至清理步骤，两块卷均回到 `RemoteReady`。 |

首轮和干净命名空间复跑结果见 [AGC 验证记录](validation.md)。

## 排障

| 现象 | 如何检查 |
| --- | --- |
| 创建沙箱前 PVC 是 Pending | `WaitForFirstConsumer` 会等 Cube 被调度后绑定。创建沙箱后仍 Pending 时，检查 Pod 和 PVC 事件及 AWV CSI 节点组件。 |
| Gateway 一直未就绪 | 检查路由签名密钥 ID 是否只有一个字符，确认 Gateway 有 BatchSandbox 的 `list/watch` 权限。1.2.0 即使按命名空间配置数据面，仍会启动集群级只读监听。 |
| 执行镜像拉取超时 | 查看 `<prefix>-a` 的事件，按可达镜像仓库步骤核对摘要和拉取权限。 |
| A 解挂或重新挂回失败 | 检查源节点和匹配旧 Pod UID、原卷标识的 CSI 日志。确认零使用者且卷进入 `RemoteReady` 后再允许新写者启动。 |
| 脚本在创建沙箱后中断 | 根据输出的沙箱 ID 检查对应工作负载及 PVC。用 SDK 释放剩余测试沙箱，确认安全解挂后再用新前缀复跑。 |

## 清理

以下命令会删除两个测试命名空间及其中的测试 PVC。采用示例的 `Delete` 回收策略时，底层测试 AWV 也随之删除。脚本先检查沙箱是否已经释放、卷是否安全解挂，再清理测试资源。

```sh
make -C examples/opensandbox-on-agc cleanup
```

上游源码及许可固定在 [release-1.2.0](https://github.com/opensandbox-group/OpenSandbox/releases/tag/release-1.2.0)。[Apache-2.0](https://github.com/opensandbox-group/OpenSandbox/blob/62a64f0b48cdd6b410f36e53c74dc7559c87719a/LICENSE)
