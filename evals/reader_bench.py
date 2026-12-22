"""Which model reads replies best? Every reader candidate gets the same labelled messages."""

import argparse
import asyncio
import json
from pathlib import Path

import yaml

from operator_agent.agents import checks, formats
from operator_agent.agents.run import context
from operator_agent.graph import facts_to_find, message_fields
from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import build_pool
from operator_agent.registry.loader import load

ROOT = Path(__file__).resolve().parent.parent


def wrong(want: dict, got: dict) -> list[str]:
    intents = want["intent"] if isinstance(want["intent"], list) else [want["intent"]]
    found = [] if got["intent"] in intents else [f"intent {got['intent']}"]
    found += [f"missed {f}" for f in want.get("facts", []) if f not in got["facts"]]
    found += [f"wrongly found {f}" for f in want.get("not_facts", []) if f in got["facts"]]
    if need := want.get("need"):
        need = need if isinstance(need, list) else [need]
        said = "vague" if "need" in got["vague"] else "clear" if "need" in got["facts"] else "missing"
        found += [f"need {said}, not {need}"] if said not in need else []
    if "topic" in want and want["topic"] not in got["topics"]:
        found.append(f"missed topic {want['topic']}")
    if want.get("not_topic") in got["topics"]:
        found.append(f"topic {want['not_topic']}")
    if "agrees" in want and bool(got["confirmed"]) != want["agrees"]:
        found.append(f"confirmed {got['confirmed']}")
    if "orders" in want and bool(got.get("accepted_offer")) != want["orders"]:
        found.append(f"accepted_offer {got.get('accepted_offer')!r}")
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
    p.add_argument(
        "--only",
        choices=["need", "agrees", "orders", "person", "instruction"],
        help="only messages with this label",
    )
    a = p.parse_args()
    bench = yaml.safe_load((ROOT / "evals/reader_bench.yaml").read_text(encoding="utf-8"))
    messages = [m for m in bench["messages"] if a.only is None or a.only in m]
    reg, log = load(ROOT / "registries"), CallLog(ROOT / "state/calls.db")
    pool = build_pool(a.key, "evals", log)
    pool.routes |= {m: [m] for m in a.models}
    facts = reg.jobs["sales"].facts
    gate, limit = asyncio.Semaphore(16), reg.agents["reader"].max_output_tokens

    async def one(model, want):
        said, offer = {"need": want["said"]} if "said" in want else {}, want.get("offer")
        asked = [f.means for f in facts if f.id in want.get("asked", [])]
        what_it_is = message_fields(bench["times"], offer, asked)
        halves = [
            (what_it_is, formats.reading(bench["times"], bool(offer))),
            (facts_to_find(facts, said, want.get("asked", [])), formats.telling(facts, said)),
        ]
        answer, usd, out = {}, 0, 0
        for fields, schema in halves:
            prompt = context(reg, "reader", {"message": want["text"], "field_list": fields})
            async with gate:
                try:
                    reply = await pool.complete(model, prompt, max_tokens=limit, schema=schema)
                except Exception as e:
                    return model, want, [f"{type(e).__name__}: {str(e)[:80]}"], usd, out
            answer |= json.loads(reply.text)
            usd, out = usd + (reply.usage.charged_usd or 0), out + reply.usage.output_tokens
        return model, want, wrong(want, checks.grounded(answer, want["text"])), usd, out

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
