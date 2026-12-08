.DEFAULT_GOAL := help
NAMESPACE ?= open-webui-on-agc
MODE ?= dual
PORT ?= 18086
DEMO_STATE ?= .state/$(NAMESPACE)
CUBE_RUNTIME_CLASS ?= cube
AWV_STORAGE_CLASS ?= awv-btrfs

export DEMO_STATE CUBE_RUNTIME_CLASS AWV_STORAGE_CLASS

.PHONY: help setup run access configure

help:
	@printf '%s\n' 'make setup' 'make run' 'make access' 'make configure'

setup:
	@test -n "$$CBS_STORAGE_CLASS" || { printf '%s\n' 'Set CBS_STORAGE_CLASS to a block storage class.'; exit 1; }
	kubectl get runtimeclass "$(CUBE_RUNTIME_CLASS)"
	kubectl get storageclass "$(AWV_STORAGE_CLASS)" "$$CBS_STORAGE_CLASS"
	@if [ "$(MODE)" = checkpoint ]; then kubectl get crd podsnapshots.agc.cloud.tencent.com podrestores.agc.cloud.tencent.com; fi

run:
	python3 deploy.py "$(NAMESPACE)" --mode "$(MODE)"
	kubectl -n "$(NAMESPACE)" rollout status deployment/webui --timeout=300s
	@if [ -z "$$MODEL_URL" ]; then kubectl -n "$(NAMESPACE)" rollout status deployment/fixture --timeout=180s; fi
	@if [ "$(MODE)" = checkpoint ]; then \
		kubectl -n "$(NAMESPACE)" wait pod/terminal-pause --for=condition=Ready --timeout=220s; \
	else \
		kubectl -n "$(NAMESPACE)" rollout status deployment/terminal-a --timeout=220s && \
		kubectl -n "$(NAMESPACE)" rollout status deployment/terminal-b --timeout=220s; \
	fi

access:
	kubectl -n "$(NAMESPACE)" port-forward --address=127.0.0.1 svc/webui "$(PORT)":8080

configure:
	python3 setup-users.py "http://127.0.0.1:$(PORT)" "$(DEMO_STATE)" --mode "$(MODE)"
