#!/usr/bin/env bash
cd "$(dirname "$0")"
source env.sh
: "${E2B_API_KEY:?Use the existing Manager test key}"
if test -e .lab/proof-a; then exec bash ha/run.sh; fi
pids=()
trap 'for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done' EXIT
for spec in cfs-direct-manager:42880:8080 sandbox-gateway:42888:7788; do
    svc=${spec%%:*}
    kubectl --context "$KUBE_CONTEXT" -n "$NAMESPACE" port-forward --address 127.0.0.1 "svc/$svc" "${spec#*:}" >".lab/$svc.log" 2>&1 &
    pids+=("$!")
done
for i in {1..60}; do
    for pid in "${pids[@]}"; do kill -0 "$pid"; done
    if grep -q 'Forwarding from' .lab/cfs-direct-manager.log && grep -q 'Forwarding from' .lab/sandbox-gateway.log; then
        python3 -u verify.py | tee .lab/test.jsonl
        python3 readback.py | tee .lab/readback
        python3 proof.py | tee .lab/proof.json
        if test "${CHECK_BUSY:-yes}" = yes; then
            python3 busy.py | tee .lab/busy.jsonl
        fi
        exit 0
    fi
    sleep 1
done
echo 'See .lab logs' >&2
exit 1
