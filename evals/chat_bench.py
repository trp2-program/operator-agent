"""Does a real model turn the owner's words into the right command? Nothing is run, only offered."""

import argparse
import asyncio
import tempfile
from collections import Counter
from pathlib import Path

import yaml

from operator_agent import chat, cli
from operator_agent.core.store import Store
from operator_agent.effects.request import request_effect
from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import build_pool
from operator_agent.registry.loader import load

ROOT = Path(__file__).resolve().parent.parent
PEOPLE = [
    ("dana", "northwind", "Dana Reyes"),
    ("lee", "northwind", "Lee Park"),
    ("kit", "otherco", "Kit Moss"),
]


def setting(folder: Path, reg) -> Store:
    store = Store(folder / "records.db", "run-1")
    store.start_clock("2027-01-04T09:00:00")
    for cid, name in (("northwind", "Northwind Tours"), ("otherco", "Otherco Freight")):
        store.add_company(cid, name, "small-software-team", {})
        store.open_case(cid, "sales", cid, "new", "harness-changes")
    for pid, company, name in PEOPLE:
        store.add_person(pid, company, name, f"{pid}@{company}.example")
    for pid, company in (("dana", "northwind"), ("kit", "otherco")):
        params = {"person": pid, "campaign": "sales", "step": 0, "text": f"Hello {pid}."}
        flags = frozenset({"new_template"})
        request_effect(store, reg, "send-message", params, case_id=company, actor="bench", flags=flags)
    return store


def right(want: list | None, got: list | None) -> bool:
    if not want or not got:
        return want == got
    return len(want) == len(got) and all(w in ("*", g) for w, g in zip(want, got, strict=True))


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--key", default="A")
    p.add_argument("--runs", type=int, default=3)
    a = p.parse_args()
    reg, pool = load(ROOT / "registries"), build_pool(a.key, "evals", CallLog(ROOT / "state/calls.db"))
    said = yaml.safe_load((ROOT / "evals/chat_bench.yaml").read_text(encoding="utf-8"))["messages"]
    gate = asyncio.Semaphore(8)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store = setting(Path(folder), reg)

        async def one(m):
            async with gate:
                answer = await chat.propose(pool, store, reg, cli.parser(), m["say"])
            return m["say"], right(m["want"], answer.argv), answer.say

        done = await asyncio.gather(*(one(m) for m in said for _ in range(a.runs)))
        store.db.close()
    print(f"{sum(ok for _, ok, _ in done)} of {len(done)} right")
    for (say, _, offered), n in Counter(d for d in done if not d[1]).items():
        print(f"  {n}x {say!r}: {offered}")


asyncio.run(main())
