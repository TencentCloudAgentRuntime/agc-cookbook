.DEFAULT_GOAL := help

PYTHON := .venv/bin/python
PREFIX ?= opensandbox-awv-lab
STORAGE_CLASS ?= awv-btrfs
UPSTREAM ?= .local/upstream
EVIDENCE ?= .local/$(PREFIX)-validation.json
REVISION := 62a64f0b48cdd6b410f36e53c74dc7559c87719a

.PHONY: help setup run cleanup context nodes

help:
	@printf '%s\n' 'See README.md or README_zh.md for setup, run and cleanup.'

context:
	@test -n "$(CONTEXT)" || { printf '%s\n' 'Set CONTEXT to the target AGC kubeconfig context.' >&2; exit 1; }

nodes: context
	@test -n "$(SOURCE_NODE)" && test -n "$(TARGET_NODE)" && test "$(SOURCE_NODE)" != "$(TARGET_NODE)" || { printf '%s\n' 'Set SOURCE_NODE and TARGET_NODE to two distinct Cube node hostnames.' >&2; exit 1; }

setup: nodes
	@mkdir -p .local
	@test -d "$(UPSTREAM)/.git" || git clone --branch release-1.2.0 --depth 1 https://github.com/opensandbox-group/OpenSandbox.git "$(UPSTREAM)"
	@test "$$(git -C "$(UPSTREAM)" rev-parse HEAD)" = "$(REVISION)"
	@test -x "$(PYTHON)" || uv venv --python 3.13 .venv
	uv pip install --python "$(PYTHON)" -r requirements.txt
	"$(PYTHON)" lab.py --context "$(CONTEXT)" --prefix "$(PREFIX)" install --upstream "$(UPSTREAM)" --storage-class "$(STORAGE_CLASS)" --source-node "$(SOURCE_NODE)"
	"$(PYTHON)" lab.py --context "$(CONTEXT)" --prefix "$(PREFIX)" warm-images --source-node "$(SOURCE_NODE)" --target-node "$(TARGET_NODE)"

run: nodes
	"$(PYTHON)" verify.py --context "$(CONTEXT)" --prefix "$(PREFIX)" --source-node "$(SOURCE_NODE)" --target-node "$(TARGET_NODE)" --evidence "$(EVIDENCE)"

cleanup: context
	"$(PYTHON)" lab.py --context "$(CONTEXT)" --prefix "$(PREFIX)" cleanup
