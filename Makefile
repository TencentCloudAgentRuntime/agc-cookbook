.DEFAULT_GOAL := help

EXAMPLES := $(sort $(patsubst examples/%/Makefile,%,$(wildcard examples/*/Makefile)))
EXAMPLE ?=

.PHONY: help examples-list example-setup example-run

help:
	@printf '%s\n' 'make examples-list' 'make example-setup EXAMPLE=agentscope-on-agc' 'make example-run EXAMPLE=agentscope-on-agc'

examples-list:
	@printf '%s\n' $(EXAMPLES)

example-setup example-run:
	@test -n "$(EXAMPLE)" || { printf '%s\n' 'Set EXAMPLE to a name from make examples-list.' >&2; exit 1; }
	@test -f "examples/$(EXAMPLE)/Makefile" || { printf '%s\n' 'Unknown example. Run make examples-list.' >&2; exit 1; }
	@$(MAKE) -C "examples/$(EXAMPLE)" $(patsubst example-%,%,$@)
