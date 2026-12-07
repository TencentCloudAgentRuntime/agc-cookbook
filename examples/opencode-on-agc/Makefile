.PHONY: setup run verify

OPENCODE_NAMESPACE ?= opencode-agc
OPENCODE_MODE ?= ha
OPENCODE_LOCAL_PORT_A ?= 19401
OPENCODE_LOCAL_PORT_B ?= 19402
OPENCODE_PASSWORD_DIR ?= $(CURDIR)/.state/$(OPENCODE_NAMESPACE)
export OPENCODE_MODE OPENCODE_PASSWORD_DIR

setup:
	python3 deploy.py "$(OPENCODE_NAMESPACE)"

run:
ifeq ($(OPENCODE_MODE),checkpoint)
	@printf '%s\n' 'Open http://127.0.0.1:$(OPENCODE_LOCAL_PORT_A)/ and use $(OPENCODE_PASSWORD_DIR)/pause.password.'
	kubectl -n "$(OPENCODE_NAMESPACE)" port-forward --address=127.0.0.1 service/opencode-pause "$(OPENCODE_LOCAL_PORT_A):4096"
else
	@printf '%s\n' 'A: http://127.0.0.1:$(OPENCODE_LOCAL_PORT_A)/ and $(OPENCODE_PASSWORD_DIR)/a.password' \
		'B: http://127.0.0.1:$(OPENCODE_LOCAL_PORT_B)/ and $(OPENCODE_PASSWORD_DIR)/b.password'
	kubectl -n "$(OPENCODE_NAMESPACE)" port-forward --address=127.0.0.1 service/opencode-entry "$(OPENCODE_LOCAL_PORT_A):8081" "$(OPENCODE_LOCAL_PORT_B):8082"
endif

verify:
	kubectl -n "$(OPENCODE_NAMESPACE)" exec deploy/opencode-a -c opencode -- sh -ec 'cd /workspace/repo; sh sum.test.sh; grep -Fx OPENCODE_AGC_A_FIRST_42 demo-result.txt; git status --short'
	kubectl -n "$(OPENCODE_NAMESPACE)" exec deploy/opencode-b -c opencode -- sh -ec 'cd /workspace/repo; sh sum.test.sh; grep -Fx OPENCODE_AGC_B_FIRST_42 demo-result.txt; git status --short'
