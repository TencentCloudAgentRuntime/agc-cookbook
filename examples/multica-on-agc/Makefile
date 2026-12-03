.DEFAULT_GOAL := help
SHELL := /bin/bash

NAMESPACE ?= multica-demo
RUNTIME_NAME ?= runtime-a
WORKSPACE_STORAGE_CLASS ?= awv-btrfs
MULTICA_PAT_SECRET ?= multica-runtime-auth
MODEL_KEY_SECRET ?= model-auth
OPENCODE_CONFIGMAP ?= multica-opencode-config

export RUNTIME_NAME WORKSPACE_STORAGE_CLASS MULTICA_PAT_SECRET MODEL_KEY_SECRET OPENCODE_CONFIGMAP
export MULTICA_RUNTIME_IMAGE MULTICA_WORKSPACE

.PHONY: help setup run

help:
	@printf '%s\n' 'make setup — check tools and fetch the pinned chart metadata' 'make run — apply the Cube Runtime after preparing Multica and its credentials'

setup:
	@for tool in kubectl helm envsubst; do \
	  command -v "$$tool" >/dev/null || { printf 'Missing tool %s\n' "$$tool" >&2; exit 1; }; \
	done
	@helm show chart oci://ghcr.io/multica-ai/charts/multica --version 0.14.0 >/dev/null

run:
	@set -eu -o pipefail; \
	: "$${MULTICA_RUNTIME_IMAGE:?Set MULTICA_RUNTIME_IMAGE to the built image}"; \
	: "$${MULTICA_WORKSPACE:?Set MULTICA_WORKSPACE to the Multica workspace slug}"; \
	envsubst '$${RUNTIME_NAME} $${WORKSPACE_STORAGE_CLASS} $${MULTICA_PAT_SECRET} $${MODEL_KEY_SECRET} $${OPENCODE_CONFIGMAP} $${MULTICA_RUNTIME_IMAGE} $${MULTICA_WORKSPACE}' < runtime.yaml | \
	  kubectl -n "$(NAMESPACE)" apply -f -
	@kubectl -n "$(NAMESPACE)" rollout status "deployment/$(RUNTIME_NAME)" --timeout=4m
