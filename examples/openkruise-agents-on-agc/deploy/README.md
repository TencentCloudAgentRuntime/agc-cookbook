# Lab teardown · 验证环境回收

[AWV](../dynamic-awv/runbook.md#cleanup) · [CFS](../cfs-subpath/README.md#clean-up) · [静态挂载](../static-awv/README_zh.md#清理)

Only for the dedicated cluster created by this lab. Complete the relevant storage procedure first. Keep the namespace, PVCs, bound PVs and backend resources for workspaces you need again. Store the tenant and Agent assignment separately. Check the actual PV reclaim policy before any data deletion.

仅用于本例独占的测试环境。先按对应指南释放沙箱，检查解挂和远端状态。需要复用的工作区保留命名空间、PVC、绑定的 PV、后端存储及租户和 Agent 映射。删除 PVC 前逐一检查实际 PV 的回收策略。

```bash
set -euo pipefail
test "$KUBE_CONTEXT" = "$(kubectl config current-context)"
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" get sandboxsets,sandboxes,pods,pvc
kubectl --context "$KUBE_CONTEXT" get pv -o wide
helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" list
```

If **all** sandboxes, test pools and helpers are gone, no other users depend on this installation and only the lab control plane remains, uninstall these two releases. Skip releases already removed.

确认已无沙箱、测试池、挂载组件和其他使用者，仅剩本次安装的控制面时，卸载两个 Helm release。已卸载的跳过。

```bash
helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" uninstall agents-sandbox-manager --wait
helm --kube-context "$KUBE_CONTEXT" -n "$NAMESPACE" uninstall agents-sandbox-controller --wait
kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" get pods,pvc,secrets
kubectl --context "$KUBE_CONTEXT" get crd -o name | grep 'agents.kruise.io'
```

For disposable data only, confirm backups and remove only the appropriate lab claims (`awv-a` and `awv-b`, or `cfs-shared`). Recheck the PV and backend before removing the dedicated namespace. A `Delete` policy can remove backend storage. With `Retain`, a released PV requires manual recovery or disposal. Helm can leave CRDs and the Manager key Secret. Remove only lab-created CRDs after confirming no users or objects cluster-wide. Revoke lab credentials, remove retained secrets and private key files and keep only sanitized evidence.

仅在测试数据确认可丢弃且已按需备份后，逐一回收对应测试 PVC。复查 PV 和后端卷，再决定是否删除独立命名空间。`Delete` 可能删除后端数据，`Retain` 需要管理员处理已释放的 PV。Helm 可能保留 CRD 和 Manager 密钥 Secret。确认全局无人使用且无对象后才能删除本次安装的 CRD。撤销测试授权、清理保留的密钥和本地凭据，证据脱敏后归档。
