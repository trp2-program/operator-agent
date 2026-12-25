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

pages:
	uv run python -m scripts.build_pages

results:
	uv run python scripts/build_results.py
	uv run python -m scripts.build_autonomy

graded:
	uv run --env-file .env python -m scripts.keep_running python -m market.week --name $(NAME) --key B --graded

simhours-look:
	uv run --env-file .env python -m scripts.keep_running python -m simhours --look

simhours:
	uv run --env-file .env python -m scripts.keep_running python -m simhours --key B

simhours-graded:
	uv run --env-file .env python -m scripts.keep_running python -m simhours --key B --graded

.PHONY: simhours simhours-look simhours-graded graded test lint fmt trace check provider-test evals pages results
