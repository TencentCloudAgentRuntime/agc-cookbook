.DEFAULT_GOAL := help
NAMESPACE ?= agc-openkruise-e2b
DEMO_STATE ?= .local/$(NAMESPACE)
MODE ?= dynamic-awv
export NAMESPACE DEMO_STATE

.PHONY: help setup run

help:
	@printf '%s\n' 'make setup' 'make run [MODE=dynamic-awv|cfs-csi|cfs-subpath|static-awv]'

setup:
	@test -n "$(KUBE_CONTEXT)" && test "$(KUBE_CONTEXT)" = "$$(kubectl config current-context)" || { echo 'Set KUBE_CONTEXT to the active test context'; exit 1; }
ifeq ($(MODE),cfs-csi)
	bash cfs-csi/apply.sh
else
	sh deploy/prepare.sh "$(DEMO_STATE)"
	sh deploy/install.sh "$(NAMESPACE)" "$(DEMO_STATE)"
endif

run:
	@test -n "$(KUBE_CONTEXT)" && test "$(KUBE_CONTEXT)" = "$$(kubectl config current-context)" || { echo 'Set KUBE_CONTEXT to the active test context'; exit 1; }
ifeq ($(MODE),static-awv)
	python3 static-awv/verify.py "$(NAMESPACE)" "$(DEMO_STATE)/client-layer.tar.gz" --evidence "$(DEMO_STATE)/validation.json"
else ifeq ($(MODE),cfs-csi)
	bash cfs-csi/test.sh
else ifeq ($(MODE),cfs-subpath)
	bash cfs-subpath/lab.sh
else ifeq ($(MODE),dynamic-awv)
	bash dynamic-awv/lab.sh
else
	$(error Unknown MODE)
endif
