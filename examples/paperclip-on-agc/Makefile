.PHONY: setup run images status

REGISTRY ?=
NPM_REGISTRY ?= https://registry.npmjs.org

images:
	@test -n "$(REGISTRY)" || { printf '%s\n' 'Set REGISTRY to your registry hostname and namespace.' >&2; exit 1; }
	docker buildx build --platform linux/amd64 --build-arg NPM_REGISTRY="$(NPM_REGISTRY)" -f Dockerfile.runtime -t "$(REGISTRY)/paperclip-cube:opencode-1.19.6" --push .
	docker buildx build --platform linux/amd64 --build-arg NPM_REGISTRY="$(NPM_REGISTRY)" -f Dockerfile.server -t "$(REGISTRY)/paperclip-server:2026.1202.0" --push .

setup:
	python3 deploy.py

run:
	python3 run.py run

status:
	python3 run.py status
