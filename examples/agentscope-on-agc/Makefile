.DEFAULT_GOAL := help
NAMESPACE ?= agentscope-on-agc
DEMO_STATE ?= .local/$(NAMESPACE)
AWV_STORAGE_CLASS ?= awv-btrfs
PORT ?= 18091

export NAMESPACE DEMO_STATE AWV_STORAGE_CLASS

.PHONY: help setup run access verify handoff

help:
	@printf '%s\n' 'make setup' 'make run' 'make access' 'make verify' 'make handoff'

setup:
	@test -n "$$CBS_STORAGE_CLASS" || { printf '%s\n' 'Set CBS_STORAGE_CLASS to a block storage class.' >&2; exit 1; }
	kubectl get runtimeclass cube
	kubectl get storageclass "$(AWV_STORAGE_CLASS)" "$$CBS_STORAGE_CLASS"
	kubectl get namespace "$(NAMESPACE)"

run:
	@test -n "$$APP_IMAGE" && test -n "$$REDIS_IMAGE" || { printf '%s\n' 'Set APP_IMAGE and REDIS_IMAGE.' >&2; exit 1; }
	python3 deploy.py redis
	kubectl -n "$(NAMESPACE)" rollout status deployment/redis --timeout=240s
	python3 deploy.py service
	kubectl -n "$(NAMESPACE)" rollout status deployment/agentscope --timeout=300s

access:
	kubectl -n "$(NAMESPACE)" port-forward --address=127.0.0.1 svc/agentscope "$(PORT)":8080

verify:
	@python3 smoke.py "http://127.0.0.1:$(PORT)" "$(DEMO_STATE)" a first & a=$$!; \
	python3 smoke.py "http://127.0.0.1:$(PORT)" "$(DEMO_STATE)" b first & b=$$!; \
	status=0; wait "$$a" || status=1; wait "$$b" || status=1; exit "$$status"

handoff:
	@test -n "$$CUBE_TARGET_NODE" || { printf '%s\n' 'Set CUBE_TARGET_NODE to the second Cube node.' >&2; exit 1; }
	python3 handoff.py "$(NAMESPACE)" "http://127.0.0.1:$(PORT)" "$(DEMO_STATE)" "$$CUBE_TARGET_NODE" --evidence "$(DEMO_STATE)/handoff.json"
