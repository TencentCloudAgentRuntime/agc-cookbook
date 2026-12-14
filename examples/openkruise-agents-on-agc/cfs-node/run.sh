#!/usr/bin/env bash
cd "$(dirname "$0")"
source env.sh
: "${E2B_API_KEY:?Use the existing Manager test key}"
pids=()
trap 'for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done' EXIT
for spec in sandbox-manager:41980:8080 sandbox-gateway:41988:7788; do
    svc=${spec%%:*}
    kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward --address 127.0.0.1 "svc/$svc" "${spec#*:}" >".lab/$svc.log" 2>&1 &
    pids+=("$!")
done
python3 -u adapter.py >.lab/adapter.jsonl 2>.lab/adapter.err &
pids+=("$!")
for i in {1..60}; do
    for pid in "${pids[@]}"; do kill -0 "$pid"; done
    if grep -q 'Forwarding from' .lab/sandbox-manager.log && grep -q 'Forwarding from' .lab/sandbox-gateway.log && grep -q '"ready"' .lab/adapter.jsonl; then
        python3 -u verify.py | tee .lab/test.jsonl
        python3 readback.py
        exit 0
    fi
    sleep 1
done
echo 'See .lab logs' >&2
exit 1
