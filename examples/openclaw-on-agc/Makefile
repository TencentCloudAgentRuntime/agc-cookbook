.PHONY: setup run verify

OPENCLAW_NAMESPACE ?= openclaw-agc
OPENCLAW_LOCAL_PORT ?= 19271
export OPENCLAW_LOCAL_PORT

setup:
	uv run --isolated --with pyyaml==6.0.4 python deploy.py "$(OPENCLAW_NAMESPACE)"

run:
	python3 access.py "$(OPENCLAW_NAMESPACE)" "$(OPENCLAW_LOCAL_PORT)"

verify:
	kubectl -n "$(OPENCLAW_NAMESPACE)" exec deploy/openclaw -c gateway -- node --test /workspace/sum.test.cjs
	kubectl -n "$(OPENCLAW_NAMESPACE)" exec deploy/openclaw -c gateway -- cat /workspace/result.txt
