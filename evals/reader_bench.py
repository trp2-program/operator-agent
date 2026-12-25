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
from operator_agent.models.pool import AllDown, build_pool
from operator_agent.registry.loader import load

ROOT = Path(__file__).resolve().parent.parent
LABELS = "need agrees orders person instruction mixed verdict told fresh turned starts".split()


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
    if "starts" in want and bool(got.get("asks_to_order")) != want["starts"]:
        found.append(f"asks_to_order {got.get('asks_to_order')!r}")
    if "declines" in want and bool(got.get("declined_offer")) != want["declines"]:
        found.append(f"declined_offer {got.get('declined_offer')!r}")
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
        choices=LABELS,
        help="only messages with this label",
    )
    p.add_argument("--second", action="store_true", help="add the second look at whatever is still unread")
    a = p.parse_args()
    bench = yaml.safe_load((ROOT / "evals/reader_bench.yaml").read_text(encoding="utf-8"))
    messages = [m for m in bench["messages"] if a.only is None or a.only in m]
    reg, log = load(ROOT / "registries"), CallLog(ROOT / "state/calls.db")
    pool = build_pool(a.key, "evals", log)
    pool.routes |= {m: [m] for m in a.models}
    facts = reg.jobs["sales"].facts
    gate, limit = asyncio.Semaphore(10), reg.agents["reader"].max_output_tokens

    async def ask(model, prompt, schema):
        """A provider that refuses for a moment says nothing about how well a model reads."""
        for wait in (10, 20, 40, 60, 0):
            try:
                async with gate:
                    return await pool.complete(model, prompt, max_tokens=limit, schema=schema)
            except AllDown:
                if not wait:
                    raise
                await asyncio.sleep(wait)

    async def look(model, text, fields, schema):
        prompt = context(reg, "reader", {"message": text, "field_list": fields})
        return json.loads((await ask(model, prompt, schema)).text)

    async def again(model, want, answer, first, said) -> list[str]:
        text, asked = want["text"], want.get("asked", [])
        known = [w for f, w in first["facts"].items() if f not in first["vague"]]
        orders = (answer.get("accepted_offer"), answer.get("asks_to_order"))
        used = [u for u in (*known, *orders, *first["confirmed"].values()) if u]
        left = [f for f in facts if f.id in asked and (f.id in first["vague"] or f.id not in first["facts"])]
        left = [f for f in left if f.id not in checks.judged(first)]
        said = {
            f: s for f, s in said.items() if f not in first["confirmed"] and not answer.get("accepted_offer")
        }
        said = {f: s for f, s in said.items() if answer["confirmed"][f]["answer"] != "changes"}
        unread = checks.unread(text, used, bool(asked or said))
        if not (left or said) or not unread:
            return wrong(want, first)
        fields = "Look again. " + facts_to_find(left, said, asked)
        got = await look(model, " ".join(unread), fields, formats.telling(left, said))
        more = checks.grounded({**answer, "clarity": {}, **got}, text)
        return wrong(want, checks.with_second_look(first, more)[0])

    async def one(model, want):
        said, offer = {"need": want["said"]} if "said" in want else {}, want.get("offer")
        asked = [f.means for f in facts if f.id in want.get("asked", [])]
        what_it_is = message_fields(bench["times"], offer, asked, "starts" in want)
        halves = [
            (what_it_is, formats.reading(bench["times"], bool(offer), "starts" in want)),
            (facts_to_find(facts, said, want.get("asked", [])), formats.telling(facts, said)),
        ]
        answer, usd, out = {}, 0, 0
        for fields, schema in halves:
            prompt = context(reg, "reader", {"message": want["text"], "field_list": fields})
            try:
                reply = await ask(model, prompt, schema)
            except Exception as e:
                return model, want, [f"{type(e).__name__}: {str(e)[:80]}"], usd, out
            answer |= checks.accepted(json.loads(reply.text))
            usd, out = usd + (reply.usage.charged_usd or 0), out + reply.usage.output_tokens
        first = checks.grounded(answer, want["text"])
        after = await again(model, want, answer, first, said) if a.second else []
        return model, want, wrong(want, first), usd, out, after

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
        if a.second:
            left = [(d[1]["text"], bad) for d in mine if (bad := d[5] if len(d) > 5 else d[2])]
            print(f"\nwith a second look: {len(mine) - len(left)}/{len(mine)} right")
            for text, bad in left:
                print(f"   {text[:60]!r}: {'; '.join(bad)}")


asyncio.run(main())
