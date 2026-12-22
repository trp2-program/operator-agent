"""Compares models on the research task, where the facts settle the answer."""

import argparse
import asyncio
import json
import re
import time
from pathlib import Path

from market.engine import read_prospects
from operator_agent.agents import checks, formats
from operator_agent.agents.run import context
from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import build_pool
from operator_agent.models.transport import CallFailed
from operator_agent.registry.loader import load

DEEPSEEK, MIMO = "deepseek/deepseek-v4.1-flash", "xiaomi/mimo-v2.6-flash"
GPT, QWEN = "openai/gpt-oss-120b", "qwen/qwen4-35b-a3b"
MODELS = [DEEPSEEK, MIMO, GPT, QWEN]
WEEKLY = re.compile(r"every week|weekly|times a week|every day|daily|a week", re.I)
ROOT = Path(__file__).resolve().parent.parent


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--key", default="A")
    p.add_argument("--companies", type=int, default=10)
    a = p.parse_args()
    reg, log = load(ROOT / "registries"), CallLog(ROOT / "state" / "calls.db")
    pool, signs = build_pool(a.key, "bench", log), reg.products["harness-changes"].fit_signs
    gate = asyncio.Semaphore(10)

    async def one(model, company):
        shown = "\n".join(f"{k}: {v}" for k, v in company.public.items())
        parts = {"public_facts": shown, "fit_signs": "\n".join(f"{n}. {s}" for n, s in enumerate(signs, 1))}
        agent, spec = reg.agents["research"], pool.models[model]
        async with gate:
            started = time.monotonic()
            call = log.begin(pool.budget, "bench", "research", model, 0.002)
            try:
                r = await pool.transport.complete(
                    pool.key,
                    model,
                    context(reg, "research", parts),
                    spec["ceiling"],
                    agent.max_output_tokens,
                    schema=formats.findings(agent.returns, len(signs)),
                )
                said, ok = json.loads(r.text), True
            except (CallFailed, ValueError) as e:
                pool._record(
                    call,
                    model,
                    getattr(e, "kind", "not_json"),
                    getattr(e, "usage", None),
                    started,
                    str(e)[:300],
                )
                return {"right": 0, "of": 3, "failed": str(e)[:80]}
            pool._record(call, model, "ok", r.usage, started)
        signs_said = formats.marks(said["fit"]).items()
        got = {n: s["verdict"] if checks.quoted(s["quote"], shown) else "unknown" for n, s in signs_said}
        team = re.search(r"team: (\d+)", shown)
        want = {1: bool(WEEKLY.search(shown)), 3: "GitHub" in shown}
        if team:
            want[2] = int(team.group(1)) <= 10
        wrong = [f"{company.id}/{n}" for n, w in want.items() if (got.get(n) == "yes") != w]
        right = len(want) - len(wrong)
        return {
            "right": right,
            "of": len(want),
            "wrong": wrong,
            "tokens": r.usage.output_tokens,
            "usd": r.usage.charged_usd,
            "s": time.monotonic() - started,
            "ok": ok,
        }

    companies = read_prospects()[: a.companies]
    for model, rows in zip(
        MODELS,
        await asyncio.gather(*(asyncio.gather(*(one(m, c) for c in companies)) for m in MODELS)),
        strict=True,
    ):
        good = [r for r in rows if "ok" in r]
        n = max(len(good), 1)
        print(
            f"{model}: {sum(r['right'] for r in rows)} of {sum(r['of'] for r in rows)} right,"
            f" {len(rows) - len(good)} failed, {sum(r['tokens'] for r in good) / n:.0f} tokens,"
            f" ${sum(r['usd'] or 0 for r in good) / n:.6f}, {sum(r['s'] for r in good) / n:.1f} s",
            [w for r in good for w in r["wrong"]],
        )


if __name__ == "__main__":
    asyncio.run(main())
