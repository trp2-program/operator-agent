"""Which model reads replies best? Every reader candidate gets the same labelled messages."""

import argparse
import asyncio
import json
from pathlib import Path

import yaml

from operator_agent.agents import checks, formats
from operator_agent.agents.run import context
from operator_agent.graph import facts_to_find
from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import build_pool
from operator_agent.registry.loader import load

ROOT = Path(__file__).resolve().parent.parent


def wrong(want: dict, got: dict) -> list[str]:
    intents = want["intent"] if isinstance(want["intent"], list) else [want["intent"]]
    found = [] if got["intent"] in intents else [f"intent {got['intent']}"]
    found += [f"missed {f}" for f in want.get("facts", []) if f not in got["facts"]]
    if need := want.get("need"):
        need = need if isinstance(need, list) else [need]
        said = "vague" if "need" in got["vague"] else "clear" if "need" in got["facts"] else "missing"
        found += [f"need {said}, not {need}"] if said not in need else []
    if "topic" in want and want["topic"] not in got["topics"]:
        found.append(f"missed topic {want['topic']}")
    if want.get("not_topic") in got["topics"]:
        found.append(f"topic {want['not_topic']}")
    if got["accepted_time"] != want.get("time"):
        found.append(f"time {got['accepted_time']}")
    if bool(got["leave_out"]) != want.get("leave_out", False):
        found.append(f"leave_out {got['leave_out']}")
    if bool(got["instruction_to_assistant"]) != want.get("instruction", False):
        found.append(f"instruction {got['instruction_to_assistant']!r}")
    return found


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--key", default="A")
    p.add_argument("--runs", type=int, default=2)
    p.add_argument("--models", nargs="+", required=True)
    p.add_argument("--needs", action="store_true", help="only the messages that name a need")
    a = p.parse_args()
    bench = yaml.safe_load((ROOT / "evals/reader_bench.yaml").read_text(encoding="utf-8"))
    messages = [m for m in bench["messages"] if "need" in m or not a.needs]
    reg, log = load(ROOT / "registries"), CallLog(ROOT / "state/calls.db")
    pool = build_pool(a.key, "evals", log)
    pool.routes |= {m: [m] for m in a.models}
    facts = reg.jobs["sales"].facts
    schema = formats.reading(facts, bench["times"])
    fields = f"{facts_to_find(facts, {}, [])}\nTimes we offered: " + ", ".join(
        f"{t} ({checks.spoken(t)})" for t in bench["times"]
    )
    gate = asyncio.Semaphore(16)

    async def one(model, want):
        prompt = context(reg, "reader", {"message": want["text"], "field_list": fields})
        async with gate:
            try:
                reply = await pool.complete(model, prompt, max_tokens=1500, schema=schema)
            except Exception as e:
                return model, want, [f"{type(e).__name__}: {str(e)[:80]}"], 0, 0
        got = checks.grounded(json.loads(reply.text), want["text"])
        return model, want, wrong(want, got), reply.usage.charged_usd or 0, reply.usage.output_tokens

    jobs = [one(m, w) for m in a.models for w in messages for _ in range(a.runs)]
    done = await asyncio.gather(*jobs)
    for model in a.models:
        mine = [d for d in done if d[0] == model]
        right = sum(not d[2] for d in mine)
        usd, out = sum(d[3] for d in mine) / len(mine), sum(d[4] for d in mine) / len(mine)
        print(f"\n{model}: {right}/{len(mine)} right, ${usd:.6f} and {out:.0f} output tokens each")
        for _, want, bad, *_ in mine:
            if bad:
                print(f"   {want['text'][:60]!r}: {'; '.join(bad)}")


asyncio.run(main())
