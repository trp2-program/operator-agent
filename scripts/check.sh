#!/bin/sh
# Lint, trace and tests side by side; stops at once if the code doesn't import.
cd "$(dirname "$0")/.." || exit 1
uv run python -c "import market.week, evals.runner, operator_agent.cli" || exit 1
out=$(mktemp -d)
uv run ruff check . --output-format concise >"$out/lint" 2>&1 & a=$!
uv run python scripts/trace_requirements.py >"$out/trace" 2>&1 & b=$!
uv run pytest -q -n 6 --dist loadgroup --color=no "$@" >"$out/tests" 2>&1 & c=$!
wait $a; ra=$?; wait $b; rb=$?; wait $c; rc=$?
tail -15 "$out/lint"
tail -1 "$out/trace"
[ $rb -ne 0 ] && grep -i problem "$out/trace"
grep -E "^E  |^FAILED|^ERROR|passed|failed" "$out/tests" | cut -c1-240 | tail -40
rm -r "$out"
exit $((ra + rb + rc))
