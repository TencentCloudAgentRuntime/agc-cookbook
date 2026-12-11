.DEFAULT_GOAL := help
NAMESPACE ?= agc-openkruise-e2b
DEMO_STATE ?= .local/$(NAMESPACE)

.PHONY: help setup run

help:
	@printf '%s\n' 'make setup' 'make run'

setup:
	sh prepare.sh "$(DEMO_STATE)"
	sh install.sh "$(NAMESPACE)" "$(DEMO_STATE)"

run:
	python3 verify.py "$(NAMESPACE)" "$(DEMO_STATE)/client-layer.tar.gz" --evidence "$(DEMO_STATE)/validation.json"
