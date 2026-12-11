"""Deploy isolated OpenSandbox 1.2.0 Server/Gateway pairs on an existing controller."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import base64
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

import yaml


HERE = Path(__file__).resolve().parent
RELEASE = "release-1.2.0"
REVISION = "62a64f0b48cdd6b410f36e53c74dc7559c87719a"
OWNER = "app.kubernetes.io/part-of"
PROJECT = "opensandbox-awv-lab"
POD_LABEL = "batch-sandbox.sandbox.opensandbox.io/name"
DRIVER = "agent-workspace.tke.cloud.tencent.com"
IMAGE = {
    "server": ("docker.io/opensandbox/server", "sha256:c6cc933bf7f5264999de26d262b9263c75855131128f72201de44a482ae3deff"),
    "gateway": ("docker.io/opensandbox/ingress", "sha256:28b3a5b0338f5e6782bc4ee2c59430cd1fe5f3eb6ca48d9dd119b234bc616436"),
    "execd": ("docker.io/opensandbox/execd", "sha256:696fd4233460a9bf3d4a6d02367a402f906b14c1b3c597a3ccab09fcddcbf80d"),
    "python": ("docker.io/library/python", "sha256:0f6686ddd2ccdb042d2b5b15f1cc6f015b2fdf5dc159fcccd9d4ad9d70904898"),
}
API_PORT = {"a": 19080, "b": 19081}
GATEWAY_PORT = {"a": 19288, "b": 19289}
PULL_SECRET = "opensandbox-registry"


def image(component):
    repo, digest = IMAGE[component]
    if mirror := os.environ.get("OPENSANDBOX_LAB_MIRROR"):
        repo = f"{mirror.rstrip('/')}/{repo.rsplit('/', 1)[-1]}"
    return repo, digest


def pull_secrets():
    return [{"name": PULL_SECRET}] if os.environ.get("OPENSANDBOX_LAB_PULL_CONFIG") else []


def command(args, *, text_input=None, timeout=45, log=False):
    proc = subprocess.run(args, input=text_input, text=True, check=True,
                          stdout=None if log else subprocess.PIPE, timeout=timeout)
    return proc.stdout


class Lab:
    def __init__(self, context, prefix):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,32}[a-z0-9]", prefix):
            raise ValueError("Use a short Kubernetes name for the lab prefix")
        self.context = context
        self.prefix = prefix

    def ns(self, lane):
        return f"{self.prefix}-{lane}"

    def labels(self):
        return {OWNER: PROJECT, "validation.agc.tencent.com/run": self.prefix}

    def k(self, *args, lane=None, data=None, timeout=45):
        namespace = ["-n", self.ns(lane)] if lane else []
        return command(["kubectl", "--context", self.context, *namespace, *args],
                       text_input=json.dumps(data) if data is not None else None, timeout=timeout)

    def get(self, *args, lane=None):
        return json.loads(self.k("get", *args, "-o", "json", lane=lane))

    def helm(self, *args, lane, timeout=210, log=False):
        return command(["helm", "--kube-context", self.context, "-n", self.ns(lane), *args],
                       timeout=timeout, log=log)

    def owns_namespace(self, lane):
        labels = self.get("namespace", self.ns(lane))["metadata"].get("labels", {})
        if any(labels.get(k) != v for k, v in self.labels().items()):
            raise RuntimeError(f"Namespace {self.ns(lane)} belongs to a different deployment")

    def find_node(self, host):
        candidates = []
        for node in self.get("nodes", "-l", f"kubernetes.io/hostname={host}")["items"]:
            if (node["metadata"]["labels"].get("agc.cloud.tencent.com/cube-ready") == "true"
                    and node["status"]["nodeInfo"]["architecture"] == "amd64"
                    and any(c["type"] == "Ready" and c["status"] == "True" for c in node["status"]["conditions"])):
                candidates.append(node["metadata"]["name"])
        (name,) = candidates
        return name

    def obj(self, kind, name, lane, *, api="v1", **fields):
        return {"apiVersion": api, "kind": kind, "metadata": {
            "name": name, "namespace": self.ns(lane), "labels": self.labels(),
        }, **fields}

    def create_pull_secret(self, lane):
        if registry_config := os.environ.get("OPENSANDBOX_LAB_PULL_CONFIG"):
            data = base64.b64encode(Path(registry_config).read_bytes()).decode()
            secret = self.obj("Secret", PULL_SECRET, lane, type="kubernetes.io/dockerconfigjson",
                              data={".dockerconfigjson": data})
            self.k("create", "-f", "-", lane=lane, data=secret)

    def template(self, lane, hostname):
        self.find_node(hostname)
        template = {
            "apiVersion": "sandbox.opensandbox.io/v1alpha1", "kind": "BatchSandbox",
            "spec": {"template": {"spec": {
                "runtimeClassName": "cube", "automountServiceAccountToken": False,
                "imagePullSecrets": pull_secrets(),
                "nodeSelector": {"kubernetes.io/hostname": hostname,
                                 "agc.cloud.tencent.com/cube-ready": "true"},
            }}},
        }
        return self.obj("ConfigMap", "cube-template", lane,
                        data={"batchsandbox.yaml": yaml.safe_dump(template)})

    def prepare(self, lane, hostname, storage_class):
        ns = self.ns(lane)
        if self.k("get", "namespace", ns, "--ignore-not-found", "-o", "name").strip():
            raise RuntimeError(f"Choose an unused prefix. Namespace {ns} already exists")
        self.k("create", "-f", "-", data={
            "apiVersion": "v1", "kind": "Namespace",
            "metadata": {"name": ns, "labels": self.labels()},
        })
        inputs = [
            self.template(lane, hostname),
            self.obj("Secret", "opensandbox-api", lane, type="Opaque",
                     stringData={"key": secrets.token_urlsafe(32)}),
            self.obj("Secret", "opensandbox-route", lane, type="Opaque", stringData={
                "keys": "a=" + base64.b64encode(secrets.token_bytes(32)).decode(),
                "active-key": "a",
            }),
            self.obj("PersistentVolumeClaim", "workspace", lane, spec={
                "storageClassName": storage_class, "accessModes": ["ReadWriteOnce"],
                "resources": {"requests": {"storage": "1Gi"}},
            }),
            self.obj("NetworkPolicy", "sandbox-ingress", lane, api="networking.k8s.io/v1", spec={
                "podSelector": {"matchExpressions": [{"key": POD_LABEL, "operator": "Exists"}]},
                "policyTypes": ["Ingress"],
                "ingress": [{"from": [{"podSelector": {"matchExpressions": [{
                    "key": "app.kubernetes.io/instance", "operator": "In",
                    "values": [f"{ns}-server", f"{ns}-gateway"],
                }]}}], "ports": [{"port": 44772, "protocol": "TCP"}]}],
            }),
        ]
        self.k("create", "-f", "-", lane=lane, data={"apiVersion": "v1", "kind": "List", "items": inputs})
        self.create_pull_secret(lane)
        self.gateway_watch(lane)

    def gateway_watch(self, lane):
        ns = self.ns(lane)
        name = f"{ns}-gateway-batchsandbox-watch"
        meta = {"name": name, "labels": self.labels()}
        group = "rbac.authorization.k8s.io"
        # The v1.2.0 gateway discovers BatchSandbox IDs with a cluster-wide
        # read-only informer even when it routes to a configured namespace.
        # Pod access remains namespaced and the Server has no cluster grant.
        role = {"apiVersion": group + "/v1", "kind": "ClusterRole", "metadata": meta,
                "rules": [{"apiGroups": ["sandbox.opensandbox.io"],
                           "resources": ["batchsandboxes"], "verbs": ["list", "watch"]}]}
        binding = {"apiVersion": group + "/v1", "kind": "ClusterRoleBinding", "metadata": meta,
                   "roleRef": {"apiGroup": group, "kind": "ClusterRole", "name": name},
                   "subjects": [{"kind": "ServiceAccount", "name": "gateway", "namespace": ns}]}
        self.k("create", "-f", "-", data={"apiVersion": "v1", "kind": "List", "items": [role, binding]})

    def values(self, lane, component):
        ns = self.ns(lane)
        repo, digest = image(component)
        common = {"namespaceOverride": ns, "fullnameOverride": component, "imagePullSecrets": pull_secrets()}
        if component == "gateway":
            return {**common, "gateway": {
                "dataplaneNamespace": ns, "providerType": "batchsandbox",
                "gatewayRouteMode": "header", "replicaCount": 1,
                "secureAccess": {"existingSecret": "opensandbox-route"},
                "image": {"repository": repo, "tag": f"{RELEASE}@{digest}"},
            }}
        execd_repo, execd_digest = image("execd")
        return {**common, "server": {
            "replicaCount": 1, "image": {"repository": repo, "tag": f"{RELEASE}@{digest}"},
            "env": [{"name": "OPENSANDBOX_SERVER_API_KEY", "valueFrom": {
                "secretKeyRef": {"name": "opensandbox-api", "key": "key"},
            }}],
            "volumes": [{"name": "cube-template", "configMap": {"name": "cube-template"}}],
            "volumeMounts": [{"name": "cube-template", "mountPath": "/etc/opensandbox/lab", "readOnly": True}],
            "gateway": {"enabled": True, "host": f"127.0.0.1:{GATEWAY_PORT[lane]}",
                        "gatewayRouteMode": "header", "secureAccess": {"existingSecret": "opensandbox-route"}},
        }, "configToml": f'''[server]
host = "0.0.0.0"
port = 80
[runtime]
type = "kubernetes"
execd_image = "{execd_repo}@{execd_digest}"
[kubernetes]
namespace = "{ns}"
workload_provider = "batchsandbox"
batchsandbox_template_file = "/etc/opensandbox/lab/batchsandbox.yaml"
sandbox_create_timeout_seconds = 240
'''}

    def install_component(self, upstream, lane, component):
        kit = "ingress-gateway" if component == "gateway" else "server"
        ns = self.ns(lane)
        # Values contain only Secret references. Keep the upstream chart while
        # replacing its cluster-wide RBAC with per-namespace RBAC.
        args = ["helm", "--kube-context", self.context, "-n", ns, "install",
                f"{ns}-{component}", str(upstream / "manifests/charts" / kit), "-f", "-",
                "--post-renderer", sys.executable, "--post-renderer-args", str(HERE / "scope-rbac.py"),
                "--post-renderer-args", ns, "--wait", "--timeout", "360s"]
        log = command(args, text_input=yaml.safe_dump(self.values(lane, component)), timeout=380)
        print(f"{ns} {component} ready", flush=True)
        return log

    def install(self, upstream, start, storage_class):
        path = upstream.resolve()
        if command(["git", "-C", str(path), "rev-parse", "HEAD"]).strip() != REVISION:
            raise RuntimeError(f"Check out OpenSandbox {RELEASE} ({REVISION})")
        if command(["git", "-C", str(path), "status", "--porcelain", "--", "manifests/charts"]).strip():
            raise RuntimeError("Use the unmodified upstream charts")
        if self.get("runtimeclass", "cube")["handler"] != "cube":
            raise RuntimeError("The Cube RuntimeClass was not found")
        storage = self.get("storageclass", storage_class)
        if storage["provisioner"] != DRIVER or storage.get("volumeBindingMode") != "WaitForFirstConsumer":
            raise RuntimeError("Use an AWV StorageClass with WaitForFirstConsumer")
        if not self.k("get", "crd", "batchsandboxes.sandbox.opensandbox.io", "-o", "name").strip():
            raise RuntimeError("Install the matching upstream CRDs and Controller before running the lab")
        for lane in "ab":
            self.prepare(lane, start, storage_class)
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(self.install_component, path, lane, component)
                     for lane in "ab" for component in ("server", "gateway")]
            for task in tasks:
                task.result()

    def warm_images(self, source, target):
        lane = "a"
        self.owns_namespace(lane)
        for name, hostname in (("prepare-source", source), ("prepare-target", target)):
            self.find_node(hostname)
            def preload(component):
                return {
                    "name": component, "image": "@".join(image(component)),
                    "command": ["/bin/sh", "-ec", "exit 0"],
                    "resources": {"requests": {"cpu": "100m", "memory": "256Mi"}},
                }
            pod = self.obj("Pod", name, lane, spec={
                "runtimeClassName": "cube",
                "nodeSelector": {"kubernetes.io/hostname": hostname,
                                 "agc.cloud.tencent.com/cube-ready": "true"},
                "automountServiceAccountToken": False, "restartPolicy": "Never",
                "imagePullSecrets": pull_secrets(),
                "initContainers": [preload("execd")], "containers": [preload("python")],
            })
            self.k("create", "-f", "-", "--request-timeout=140s", data=pod, lane=lane, timeout=150)
        self.k("wait", "--for=jsonpath={.status.phase}=Succeeded", "pod/prepare-source",
               "pod/prepare-target", "--timeout=600s", lane=lane, timeout=610)
        print("Sandbox images are present on both Cube nodes", flush=True)

    def set_a_node(self, hostname):
        self.owns_namespace("a")
        for kind in ("batchsandboxes.sandbox.opensandbox.io", "pods"):
            args = ["-l", POD_LABEL] if kind == "pods" else []
            if self.get(kind, *args, lane="a")["items"]:
                raise RuntimeError("A still has a sandbox workload")
        self.k("apply", "-f", "-", lane="a", data=self.template("a", hostname))
        self.k("rollout", "restart", "deployment/server", lane="a")
        self.k("rollout", "status", "deployment/server", "--timeout=120s", lane="a", timeout=135)

    def clean(self):
        lanes = []
        for lane in "ab":
            if not self.k("get", "namespace", self.ns(lane), "--ignore-not-found", "-o", "name").strip():
                continue
            self.owns_namespace(lane)
            lanes.append(lane)
            if self.get("batchsandboxes.sandbox.opensandbox.io", lane=lane)["items"] or self.get(
                    "pods", "-l", POD_LABEL, lane=lane)["items"]:
                raise RuntimeError(f"Finish releasing the sandbox in lane {lane} before cleanup")
            pvc = self.k("get", "pvc", "workspace", "--ignore-not-found", "-o", "json", lane=lane)
            pv_name = json.loads(pvc)["spec"].get("volumeName") if pvc.strip() else None
            if pv_name:
                pv = self.get("pv", pv_name)
                if pv["metadata"].get("annotations", {}).get(f"{DRIVER}/placement-phase") != "RemoteReady":
                    raise RuntimeError(f"Wait for lane {lane} AWV to reach RemoteReady before cleanup")
        if "a" in lanes:
            self.k("delete", "pod", "prepare-source", "prepare-target", "--ignore-not-found",
                   "--wait", "--timeout=110s", lane="a", timeout=125)
        for lane in lanes:
            ns = self.ns(lane)
            releases = self.helm("list", "--all", "--short", lane=lane).splitlines()
            for component in ("server", "gateway"):
                if (release := f"{ns}-{component}") in releases:
                    self.helm("uninstall", release, "--wait", "--timeout", "100s", lane=lane, log=True)
            name = f"{ns}-gateway-batchsandbox-watch"
            self.k("delete", "clusterrolebinding,clusterrole", name, "--ignore-not-found")
            if self.k("get", "pods", "-o", "name", lane=lane).strip():
                self.k("wait", "--for=delete", "pods", "--all", "--timeout=60s", lane=lane, timeout=70)
            self.k("delete", "namespace", ns, "--timeout=120s", timeout=135)
            print(f"{ns} removed", flush=True)


def parse():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--context", required=True)
    parser.add_argument("--prefix", default="opensandbox-awv-lab")
    sub = parser.add_subparsers(dest="action", required=True)
    setup = sub.add_parser("install")
    setup.add_argument("--upstream", type=Path, required=True)
    setup.add_argument("--source-node", required=True)
    setup.add_argument("--storage-class", default="awv-btrfs")
    warm = sub.add_parser("warm-images")
    warm.add_argument("--source-node", required=True)
    warm.add_argument("--target-node", required=True)
    sub.add_parser("cleanup")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse()
    lab = Lab(args.context, args.prefix)
    if args.action == "install":
        lab.install(args.upstream, args.source_node, args.storage_class)
    elif args.action == "warm-images":
        lab.warm_images(args.source_node, args.target_node)
    else:
        lab.clean()
