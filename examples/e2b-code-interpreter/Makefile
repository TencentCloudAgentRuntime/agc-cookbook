.PHONY: setup run notebook check-env

setup:
	uv sync --locked

run: check-env
	uv run --locked --env-file .env python quickstart.py

notebook: check-env
	uv run --locked --group notebook --env-file .env jupyter lab cookbook.ipynb

check-env:
	@test -f .env || { printf '%s\n' 'Copy .env.example to .env and configure the example first.' >&2; exit 1; }
