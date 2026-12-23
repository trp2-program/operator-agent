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

check:
	sh scripts/check.sh

provider-test:
	uv run --env-file .env python -m scripts.provider_test

evals:
	uv run --env-file .env python -m evals.runner --name $(NAME) --runs 3

offer:
	uv run python -m scripts.build_offer

results:
	uv run python scripts/build_results.py

.PHONY: test lint fmt trace check provider-test evals offer results
