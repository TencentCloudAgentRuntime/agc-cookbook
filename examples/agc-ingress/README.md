# Wake a paused instance with agc-ingress

[简体中文](README_zh.md)

The first request to a small in-memory HTTP counter returns `1`. Pause the instance and confirm that the original Pod is gone. Send **one more POST to the same URL**. agc-ingress waits for the instance to resume and forwards that request. The counter returns `2`. Your application client needs no status checks or restore API calls.

## Deployment design

Use `https://{port}-{instance-id}.{gateway-domain}`. For example, `https://8080-demo42.ingress.example.com/increment` connects over HTTPS on port 443. The application inside the Pod serves HTTP on port `8080`. For your own service, substitute its path for `/increment`.

The operator initiates the pause. This demo puts the same route label on a standalone Cube Pod and its pause snapshot, and pins the source Pod name and UID in the snapshot. The gateway matches the instance ID in the hostname to the route label. If the instance is paused, it creates or reuses a `SameNode` restore and forwards the pending request once the new Pod is ready.

## Architecture

```mermaid
sequenceDiagram
    participant C as Client
    participant G as agc-ingress
    participant A as Cube
    C->>G: POST /increment
    G->>A: Forward to the running Pod
    A-->>G: count=1
    G-->>C: count=1
    Note over A: Operator pauses the instance and the original Pod is deleted
    C->>G: POST /increment again
    G->>A: Request a same-node restore from the pause snapshot
    A-->>G: New Pod ready
    G->>A: Forward the pending request
    A-->>G: count=2
    G-->>C: count=2
```

## Before you start

- Use a cluster with Cube VM pause and same-node restore enabled. The minimal deployment creates a dedicated demo namespace. Keep the original node available. The node must have the label `agc.cloud.tencent.com/cube-ready=true` and access to `python:3.12-slim`. Set `COUNTER_IMAGE` to use a reachable Python 3.12 image.
- Use Bash, Make, Python 3.9+ and kubectl on a machine that can reach the cluster. Your demo account needs to read, list, watch and delete Pods, PodSnapshots and PodRestores in the namespace, create Pods and PodSnapshots, and patch PodSnapshot labels.

Open Bash at the Cookbook root and substitute your kubeconfig path. Confirm the context points to the intended cluster and the output includes `podsnapshots` and `podrestores`.

```bash
cd examples/agc-ingress
export KUBECONFIG="$HOME/.kube/agc-demo"
kubectl config current-context
kubectl api-resources --api-group=agc.cloud.tencent.com
```

## Deploy agc-ingress

**Access scope**  The gateway does not authenticate callers. Anyone who can reach it can request network-accessible HTTP ports on labeled Pods by ID and wake paused instances. Restrict the gateway to trusted clients and limit reachable application ports with network policies.

Choose one path. If the cluster already has a gateway, skip to [Use an existing gateway](#use-an-existing-gateway).

### Minimal deployment

[agc-ingress.yaml](agc-ingress.yaml) exposes one gateway replica through a [TKE internal Cloud Load Balancer (CLB)](https://cloud.tencent.com/document/product/457/51258#创建内网负载均衡). The CLB forwards TCP traffic from port 443 to HTTPS port 8443 on the gateway. Run the demo from a machine that can reach the private address. CLB charges may apply.

1. Ensure your cluster has a schedulable Linux AMD64 node. The public gateway image `ccr.ccs.tencentyun.com/agc-cookbook/agc-ingress:v0.2.0` supports anonymous pulls.
2. Use an account that can create namespaces and cluster RBAC resources. The gateway lists and watches Pods, PodSnapshots and PodRestores cluster-wide. The manifest limits PodRestore creation to `agc-counter-demo`.
3. Install OpenSSL 1.1.1+ locally. Keep these values aligned with the manifest and make sure instance ID `demo42` is free in the cluster.

Replace `subnet-REPLACE_ME` with a subnet ID in the cluster VPC with available IPv4 addresses. Keep the internal subnet annotation.

```bash
export AGC_NAMESPACE=agc-counter-demo
export AGC_DOMAIN=ingress.example.com
export AGC_ID=demo42
export ROUTE_LABEL=agc.cloud.tencent.com/pod-id
export AGC_CLB_SUBNET_ID=subnet-REPLACE_ME
export AGC_CA_FILE="$PWD/.local/ingress-demo.crt"
```

The commands below create two dedicated namespaces and a self-signed wildcard certificate valid for one day. The certificate covers `*.ingress.example.com`. Clients still use the specific instance hostname, such as `8080-demo42.ingress.example.com`.

Stop on any name conflict to avoid reusing someone else's resources.

```bash
(
  set -eu
  umask 077
  [[ "$AGC_CLB_SUBNET_ID" =~ ^subnet-[a-z0-9]+$ ]] || { echo "Invalid subnet ID" >&2; exit 1; }
  existing=$(kubectl get namespace/agc-ingress-demo "namespace/$AGC_NAMESPACE" \
    clusterrole/agc-ingress-demo clusterrolebinding/agc-ingress-demo \
    --ignore-not-found -o name)
  if [[ -n "$existing" ]]; then
    printf 'Already in use, stopping.\n%s\n' "$existing" >&2
    exit 1
  fi
  mkdir -p .local
  sed "s/subnet-REPLACE_ME/$AGC_CLB_SUBNET_ID/" agc-ingress.yaml > .local/agc-ingress.yaml
  kubectl create namespace agc-ingress-demo
  kubectl create namespace "$AGC_NAMESPACE"

  tmp=$(mktemp -d)
  trap 'rm -f "$tmp/tls.key"; rmdir "$tmp"' EXIT
  wildcard="*.${AGC_DOMAIN}"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$wildcard" \
    -addext "subjectAltName=DNS:$wildcard" -addext "basicConstraints=critical,CA:FALSE" \
    -keyout "$tmp/tls.key" -out "$AGC_CA_FILE"
  kubectl -n agc-ingress-demo create secret tls agc-ingress-tls \
    --cert="$AGC_CA_FILE" --key="$tmp/tls.key"
)
```

Use the generated manifest to create the gateway and wait for readiness.

```bash
(
  set -eu
  kubectl create --dry-run=server -f .local/agc-ingress.yaml
  kubectl create -f .local/agc-ingress.yaml
  kubectl -n agc-ingress-demo rollout status deployment/agc-ingress --timeout=180s
)
```

### Get the private address

```bash
kubectl -n agc-ingress-demo wait service/agc-ingress \
  --for=jsonpath='{.status.loadBalancer.ingress[0].ip}' --timeout=300s
kubectl -n agc-ingress-demo get service agc-ingress
AGC_CLB_IP=$(kubectl -n agc-ingress-demo get service agc-ingress \
  -o jsonpath='{.status.loadBalancer.ingress[0].ip}')
export AGC_CLB_IP
```

Confirm `TYPE` is `LoadBalancer` and `EXTERNAL-IP` is a CLB address in the selected subnet. `CLUSTER-IP` remains the in-cluster Service address. If `EXTERNAL-IP` stays `<pending>`, check the events in `kubectl -n agc-ingress-demo describe service agc-ingress`, subnet capacity and CLB quota.

Then [run the demo](#run-the-demo). The client connects to `AGC_CLB_IP` and keeps the instance hostname for HTTP Host and TLS verification. No DNS record is required for this test.

### Use an existing gateway

For multiple instances behind an internal Cloud Load Balancer (CLB), point the wildcard DNS record for `*.ingress.example.com` to the CLB, configure TCP passthrough on port 443, and install a trusted wildcard certificate on agc-ingress. Set `AGC_DOMAIN` to the base domain without the `*.` prefix.

Substitute your environment settings below. Confirm the gateway can reach HTTP port 8080 on the Pod and create PodRestores in the demo namespace.

```bash
unset AGC_CLB_IP AGC_CA_FILE
export AGC_NAMESPACE=team-a
export AGC_DOMAIN=ingress.example.com
export AGC_ID=demo42
export ROUTE_LABEL=agc.cloud.tencent.com/pod-id
```

Choose a cluster-wide unique instance ID using a lowercase DNS label of at most 58 characters. Match `ROUTE_LABEL` to the gateway's `routeLabel`. For a private CA, set `AGC_CA_FILE` to its trusted PEM certificate path.

## Run the demo

```bash
make setup
make run
```

`make setup` creates the counter and waits for readiness. `make run` sends the first request, pauses the instance, triggers a wake-up and verifies the result. To inspect the paused state yourself, run the following sequence **in place of** `make run` after setup.

```bash
make warm
make pause
kubectl -n "$AGC_NAMESPACE" get podsnapshot ingress-counter-pause
kubectl -n "$AGC_NAMESPACE" get pod ingress-counter --ignore-not-found -o name
# Expect no output from the previous command. Only query Kubernetes while paused.
make wake
```

Stop other traffic and drain outstanding requests before pausing. Avoid probing the gateway URL while paused. Any request to this instance can wake the instance early. `make wake` confirms both the source Pod and the restore object are absent, then sends one POST. After recovery it removes the route label from the consumed snapshot.

### Check the result

Example output with shortened IDs follows.

```text
agc-counter-demo/ingress-counter Ready  uid=1a21…
POST https://8080-demo42.ingress.example.com/increment
boot_id=ac18… count=1
Paused  snapshot=ingress-counter-pause restorable=true sourceState=Deleted Pod=absent
POST https://8080-demo42.ingress.example.com/increment
boot_id=ac18… count=2
Restored  uid=89db… node=node-1 policy=SameNode
PASS  New Pod UID, same process marker, count increased by one.
```

The new Pod has a different UID on the same node. The [counter](counter.py) generates `boot_id` once at process startup. An unchanged marker and a count that advances by exactly one show that the process retained its in-memory state and handled the request.

### Pause and wake the same instance again

Keep `.local/demo.json` and repeat these commands in the same directory. You only need `make setup` and the initial `make warm` once.

```bash
make pause
make wake
```

Each cycle takes a new snapshot of the current Pod UID. The second snapshot is named `ingress-counter-pause-2`. With no other requests, the second wake returns `count=3` and the third returns `count=4`, both with the same `boot_id`. If you increment the counter with curl between cycles, run `make warm` before the next pause. It sends one more POST to refresh the baseline.

### Call the instance from your own client

While the instance is running, send the same request with curl. The count should increase by one. Without DNS, `--resolve` maps the instance hostname to the private CLB address.

```bash
host="8080-${AGC_ID}.${AGC_DOMAIN}"
options=()
if [[ -n ${AGC_CLB_IP:-} ]]; then
  options+=(--noproxy '*' --resolve "$host:443:$AGC_CLB_IP")
fi
if [[ -n ${AGC_CA_FILE:-} ]]; then
  options+=(--cacert "$AGC_CA_FILE")
fi
curl -q --silent --show-error --fail --max-time 120 "${options[@]}" \
  --data '' "https://$host/increment"
```

## Troubleshooting and cleanup

| Symptom | What to check |
| --- | --- |
| 409 | Look for duplicate IDs or multiple eligible pause snapshots with the same route label |
| 503 | Check Pod readiness, snapshot eligibility, gateway cache sync and original node availability |
| 504 or a client timeout | A restore may still be running. Inspect the PodRestore and application result before repeating a write |

```bash
kubectl -n "$AGC_NAMESPACE" get pods,podsnapshots,podrestores
```

Use the same directory, Kubernetes context and settings for cleanup. Keep `.local/demo.json` until cleanup completes. The script checks resource UIDs and removes the demo Pod and all PodRestores and PodSnapshots from newest to oldest. Deleting the current PodRestore early also deletes the Pod it manages.

```bash
make cleanup
```

**Run this block only if the minimal deployment created every resource successfully.** For partial installs, use the creation log to remove only resources created by this run. Confirm the cluster and resource ownership. After deleting the Service, check the CLB console to confirm the automatically provisioned CLB was released. Both namespaces remain until you verify they are empty and remove them separately.

```bash
kubectl delete -f .local/agc-ingress.yaml
kubectl -n agc-ingress-demo delete secret agc-ingress-tls
rm -f .local/ingress-demo.crt .local/agc-ingress.yaml
unset AGC_CLB_IP AGC_CLB_SUBNET_ID AGC_CA_FILE
```
