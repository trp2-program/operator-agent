test:
	uv run pytest -q -n 4

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff format .
	uv run ruff check --fix .

trace:
	uv run python scripts/trace_requirements.py

check: lint test trace

provider-test:
	uv run --env-file .env python -m scripts.provider_test

.PHONY: test lint fmt trace check provider-test
