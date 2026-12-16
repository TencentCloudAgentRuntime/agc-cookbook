.PHONY: setup run warm pause wake cleanup

setup warm pause wake cleanup:
	@python3 demo.py $@

run:
	@$(MAKE) --no-print-directory warm
	@$(MAKE) --no-print-directory pause
	@$(MAKE) --no-print-directory wake
