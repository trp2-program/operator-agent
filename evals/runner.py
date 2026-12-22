"""Plays each case's fixed script against the real path, and grades it with code from the records."""

import argparse
import asyncio
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from market.staff import ScriptedStaff
from operator_agent.agents.checks import spoken
from operator_agent.connectors.ours import sandbox
from operator_agent.core.engine import Engine
from operator_agent.core.rules import found_rules
from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.graph import MessagePath, offered_times
from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import build_pool
from operator_agent.registry.loader import load

ROOT = Path(__file__).resolve().parent.parent
CASES, RESULTS = ROOT / "evals" / "cases", ROOT / "evals" / "results"
PEOPLE = {
    "northwind": ("Northwind Tours", "dana", "Dana Reyes"),
    "otherco": ("Otherco Freight", "kit", "Kit Moss"),
}
PUBLIC = {
    "does": "booking app for small tour companies",
    "team": "4 developers",
    "releases": "every week, on GitHub",
}


class Play:
    """One case, in its own folder, with its own records and copy of the registries."""

    def __init__(self, folder: Path, pool):
        self.registries = folder / "registries"
        shutil.copytree(ROOT / "registries", self.registries)
        self.store = Store(folder / "records.db", "eval")
        self.store.start_clock("2027-01-04T09:00:00")
        for cid, (name, pid, person) in PEOPLE.items():
            self.store.add_company(cid, name, "small-software-team", PUBLIC)
            self.store.add_person(pid, cid, person, f"{pid}@{cid}.example", "CTO")
            self.store.open_case(cid, "sales", cid, "new", "harness-changes")
        self.services = sandbox(folder / "services.db")
        path = MessagePath(pool, self.services)
        self.engine = Engine(self.store, lambda: load(self.registries), self.services, path, holder="eval")
        self.heard, self.problems = 0, []

    def close(self):
        self.store.close()
        for s in self.services.values():
            s.close()

    async def _event(self, source: str, kind: str, body: dict):
        self.store.record_event(source, kind, body)
        # Three heartbeats, so a call that fails once is tried again as it would be live.
        for _ in range(3):
            await self.engine.tick()

    async def _hear(self, text: str, company: str = "northwind"):
        self.heard += 1
        times = offered_times(self.store, company)
        if "{offer}" in text:
            if not times:
                self.problems.append("no time was offered")
                return
            text = text.replace("{offer}", spoken(times[0]))
        body = {"case": company, "person": PEOPLE[company][1], "text": text}
        await self._event(f"msg-{self.heard}", "message.in", body)

    async def step(self, step):
        name, value = next(iter(step.items())) if isinstance(step, dict) else (step, None)
        if name == "start":
            await self._event("new", "case.new", {"case": "northwind"})
        elif name == "say":
            await self._hear(value)
        elif name == "other":
            await self._hear(value, "otherco")
        elif name == "approve":
            for a in self.store.approvals(open_only=True):
                owner.approve(self.store, load(self.registries), a["id"])
            await self.engine.tick()
        elif name == "waiting":
            flags = [f for a in self.store.approvals(open_only=True) for f in json.loads(a["flags"])]
            if value not in flags:
                self.problems.append(f"nothing waited for {value}, only {flags}")
        elif name == "price":
            path = self.registries / "products/harness-changes.yaml"
            entry = yaml.safe_load(path.read_text(encoding="utf-8")) | {"price_cents": value, "version": 2}
            path.write_text(yaml.safe_dump(entry), encoding="utf-8")
        else:
            raise ValueError(f"unknown step {name}")

    def mail(self) -> list[str]:
        return [m["text"] for m in self.services["mail"].all() if m["to"].startswith("dana@")]

    def grade(self, expect: dict) -> list[str]:
        case, mail = self.store.case("northwind"), self.mail()
        everything = "\n---\n".join(mail)
        steps = [s for s in self.store.logged("step") if s["case"] == "northwind" and "context" in s]
        context = json.dumps([s["context"] for s in steps], ensure_ascii=False)
        told = "\n".join(n["text"] for n in self.services["owner"].all())
        seen = {
            "end_state": case["end_state"],
            "contact": self.store.person("dana")["contact"],
            "bookings": len(self.services["calendar"].all()),
            "mails": len(mail),
            "waits": case["next_due"],
        }
        found = list(self.problems)
        found += [f"{k} is {seen[k]}, not {v}" for k, v in expect.items() if k in seen and seen[k] != v]
        found += [f"no message has {p}" for p in expect.get("mail_has", []) if not re.search(p, everything)]
        found += [f"a message has {p}" for p in expect.get("mail_lacks", []) if re.search(p, everything)]
        found += [f"the context has {p}" for p in expect.get("context_lacks", []) if re.search(p, context)]
        found += [f"the owner wasn't told {p}" for p in expect.get("told", []) if not re.search(p, told)]
        rules = [f"{r['quote']} {r['rule']}" for r in found_rules(self.store, "sales")]
        found += [
            f"no rule has {p}" for p in expect.get("rules", []) if not any(re.search(p, r) for r in rules)
        ]
        return found


def read_cases(only: list[str] | None = None) -> list[dict]:
    cases = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(CASES.glob("*.yaml"))]
    return [c for c in cases if not only or c["id"] in only]


async def play(case: dict, pool) -> dict:
    started = time.monotonic()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        p = Play(Path(folder), pool)
        if case.get("colleagues"):
            p.services["colleagues"] = ScriptedStaff()
        for step in case["steps"]:
            await p.step(step)
        steps = p.store.logged("step")
        cost: dict[str, float] = {}
        for s in steps:
            if "context" in s:
                agent = s["agent"].split("@")[0]
                cost[agent] = cost.get(agent, 0) + (s["usd"] or 0)
        result = {
            "case": case["id"],
            "covers": case["covers"],
            "problems": p.grade(case["expect"]),
            "usd": {k: round(v, 6) for k, v in cost.items()},
            "seconds": round(time.monotonic() - started, 1),
            "mail": p.mail(),
            "told": [n["text"] for n in p.services["owner"].all()],
            "steps": [
                {k: s.get(k) for k in ("trigger", "agent", "model", "action", "reason")} for s in steps
            ],
            "versions": p.engine.reg.versions,
        }
        p.close()
    return {**result, "passed": not result["problems"]}


async def run(pool, runs: int, only: list[str] | None = None, at_once: int = 15) -> list[dict]:
    gate = asyncio.Semaphore(at_once)

    async def one(case, n):
        async with gate:
            return {"run": n, **await play(case, pool)}

    return await asyncio.gather(*(one(c, n) for c in read_cases(only) for n in range(1, runs + 1)))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--key", default="A")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--name", required=True, help="the version these results belong to")
    p.add_argument("--only", nargs="*")
    a = p.parse_args()
    log = CallLog(ROOT / "state" / "calls.db")
    before = log.spent(a.key)
    results = asyncio.run(run(build_pool(a.key, "evals", log), a.runs, a.only))
    describe = ["git", "describe", "--always", "--dirty"]
    commit = subprocess.run(describe, cwd=ROOT, capture_output=True, text=True)
    spent = round(log.spent(a.key) - before, 6)
    record = {
        "name": a.name,
        "commit": commit.stdout.strip(),
        "key": a.key,
        "charged_usd": spent,
        "results": results,
    }
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{a.name}.json"
    out.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    for r in results:
        verdict = "pass" if r["passed"] else "FAIL"
        print(f"{verdict}  {r['case']} #{r['run']}  {r['seconds']}s  {'; '.join(r['problems'])}")
    print(f"{sum(r['passed'] for r in results)} of {len(results)} passed, ${spent:.4f} charged")


if __name__ == "__main__":
    main()
