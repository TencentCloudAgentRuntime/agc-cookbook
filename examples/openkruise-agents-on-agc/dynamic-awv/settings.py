"""Shared settings for the isolated dynamic AWV Cookbook lab."""
import os
import re

NAMESPACE = os.environ.get("AWV_NAMESPACE", "agc-openkruise-dynamic-awv")
if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", NAMESPACE):
    raise SystemExit("AWV_NAMESPACE must be a Kubernetes namespace name")

NODE = os.environ.get("AWV_NODE")
STORAGE_CLASS = os.environ.get("AWV_STORAGE_CLASS", "awv-btrfs")
DRIVER = "agent-workspace.tke.cloud.tencent.com"
LABEL = "validation.agc.tencent.com/run"
PYTHON_IMAGE = "docker.io/library/python@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d"


def selected_node():
    if not NODE:
        raise SystemExit("Set AWV_NODE to the kubernetes.io/hostname label on a Ready AMD64 Cube node")
    return NODE


def kubectl_args():
    args = [os.environ.get("KUBECTL", "kubectl")]
    if os.environ.get("KUBE_CONTEXT"):
        args.extend(["--context", os.environ["KUBE_CONTEXT"]])
    return [*args, "-n", NAMESPACE]


def target_node():
    node = os.environ.get("AWV_TARGET_NODE")
    if not node or node == selected_node():
        raise SystemExit("Set AWV_TARGET_NODE to a different Cube node name")
    return node
