"""Runs the operator agent through simulated weeks of the market, and reports where everyone ended."""

import argparse
import asyncio
import json
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from market.engine import Market, Prospect, read_prospects
from market.owner import ScriptedOwner
from operator_agent.connectors.ours import sandbox
from operator_agent.core.engine import Engine
from operator_agent.core.export import export_weeks
from operator_agent.core.inbox import receive
from operator_agent.core.store import Store
from operator_agent.effects.gate import later
from operator_agent.graph import MessagePath
from operator_agent.registry.loader import load

ROOT = Path(__file__).resolve().parent.parent
START = "2027-01-04T09:00:00"
BATCH = 10


def next_hour(at: str) -> str:
    t = datetime.fromisoformat(at)
    whole = t.replace(minute=0, second=0, microsecond=0)
    return (whole if whole == t else whole + timedelta(hours=1)).isoformat()


class Week:
    """Everything lives in one folder. Starting again on the same folder continues the run."""

    def __init__(self, folder: Path, pool, *, days=28, seed=1, prospects=None, checkpointer=None, wait_s=0.0):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.end, self.wait_s = folder, later(START, days=days), wait_s
        self.registries = folder / "registries"
        if not self.registries.exists():
            shutil.copytree(ROOT / "registries", self.registries)
        self.prospects: list[Prospect] = prospects or read_prospects()
        self.store = Store(folder / "records.db", folder.name)
        self.store.start_clock(START)
        self.services = sandbox(folder / "services.db")
        self.market = Market(self.prospects, folder / "market.json", seed)
        self.owner = ScriptedOwner(self.store, self.registries)
        path = MessagePath(pool, self.services, checkpointer, exports=folder / "exports")
        self.engine = Engine(self.store, lambda: load(self.registries), self.services, path, holder="week")
        with self.store.tx():
            for p in self.prospects:
                self.store.add_company(p.id, p.name, p.segment, p.public)
                for who in p.people:
                    self.store.add_person(who.id, p.id, who.name, p.address(who), who.role)

    def close(self):
        self.store.close()
        for s in self.services.values():
            s.db.close()

    def _mondays(self) -> list[tuple[str, list[Prospect]]]:
        chunks = [self.prospects[i : i + BATCH] for i in range(0, len(self.prospects), BATCH)]
        return [(later(START, days=7 * n), chunk) for n, chunk in enumerate(chunks)]

    def _open_cases(self):
        for monday, chunk in self._mondays():
            for p in chunk:
                if monday <= self.store.now() and self.store.case(p.id) is None:
                    with self.store.tx():
                        self.store.open_case(p.id, "sales", p.id, "new", "harness-changes")
                        self.store.record_event(f"new:{p.id}", "case.new", {"case": p.id})

    def _next(self) -> str | None:
        now = self.store.now()
        rows = self.store.db.execute(
            "SELECT next_due AS at FROM cases WHERE next_due IS NOT NULL AND run=?1 UNION ALL"
            " SELECT due_at FROM outbox WHERE status='ready' AND due_at IS NOT NULL AND run=?1",
            (self.store.run,),
        )
        times = [r["at"] for r in rows] + [
            m for m, chunk in self._mondays() if self.store.case(chunk[0].id) is None
        ]
        times += [self.market.next_at(), self.owner.next_at()]
        coming = [next_hour(t) for t in times if t]
        after = [t for t in coming if t > now]
        return min(after, default=None)

    async def step(self):
        """Everything that is due by now: new cases, answers from the market, the owner, then a heartbeat."""
        self._open_cases()
        for q in self.market.due(self.store.now()):
            receive(self.store, q["who"], f"mail:{q['id']}", q["text"], at=q["at"])
            self.market.delivered(q["id"])
        self.owner.act()
        await self.engine.tick()
        self.market.read_mail(self.services["mail"].all(), self.store.now())

    async def run(self, until: str | None = None, tell=lambda line: None):
        """Moves the clock from one thing that is due to the next, an hour at a time at most."""
        end = until or self.end
        while True:
            await self.step()
            for _ in range(5):
                if not self.store.pending_events():
                    break
                await asyncio.sleep(self.wait_s)
                await self.engine.tick()
            to = self._next()
            mails, waiting = len(self.services["mail"].all()), len(self.store.pending_events())
            tell(f"{self.store.now()}  {mails} mails, {waiting} waiting")
            if to is None or to > end:
                self.store.advance(max(end, self.store.now()))
                await self.step()
                export_weeks(self.store, self.folder / "exports")
                return
            self.store.advance(to)

    def report(self) -> dict:
        rows, wrong = [], list(self.market.state["wrong"])
        for p in self.prospects:
            case = self.store.case(p.id)
            end = case["end_state"] if case else None
            if end:
                ok, why = (
                    end in p.allowed,
                    "" if end in p.allowed else f"only {', '.join(p.allowed) or 'pending'}",
                )
            elif case is None:
                ok, why = False, "never contacted"
            else:
                due = case["next_due"]
                ok = bool(p.pending and due)
                why = f"next step {due}" if due else "no next step"
            rows.append(
                {
                    "prospect": p.id,
                    "end": end or "pending",
                    "stage": case["stage"] if case else None,
                    "ok": ok,
                    "why": why,
                }
            )
        return {"right": sum(r["ok"] for r in rows), "of": len(rows), "prospects": rows, "wrong": wrong}


async def play(folder: Path, pool, **kw) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    tell = kw.pop("tell", lambda line: None)
    async with AsyncSqliteSaver.from_conn_string(str(folder / "graph.db")) as saver:
        await saver.conn.execute("PRAGMA secure_delete=ON")
        week = Week(folder, pool, checkpointer=saver, **kw)
        await week.run(tell=tell)
        report = week.report()
        week.close()
    return report


def main():
    from market.robot import Robot
    from operator_agent.models.calllog import CallLog
    from operator_agent.models.pool import build_pool

    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True, help="the folder in state/ that holds the run")
    p.add_argument("--key", help="A or B; without it a robot stands in for the models")
    p.add_argument("--days", type=int, default=28)
    p.add_argument("--only", nargs="*")
    a = p.parse_args()
    log = CallLog(ROOT / "state" / "calls.db")
    pool = build_pool(a.key, "week", log) if a.key else Robot()
    before, started = log.spent(a.key) if a.key else 0, time.monotonic()
    chosen = [x for x in read_prospects() if not a.only or x.id in a.only]
    folder = ROOT / "state" / "weeks" / a.name
    r = asyncio.run(play(folder, pool, days=a.days, prospects=chosen, wait_s=20 if a.key else 0, tell=print))
    for row in r["prospects"]:
        mark = "ok " if row["ok"] else "BAD"
        print(f"{mark} {row['prospect']:22} {row['end']:16} {row['stage']:16} {row['why']}")
    print("\n".join(f"WRONG {w}" for w in r["wrong"]))
    spent = log.spent(a.key) - before if a.key else 0
    print(f"{r['right']} of {r['of']} right, ${spent:.4f}, {time.monotonic() - started:.0f} s")
    (folder / "report.json").write_text(json.dumps(r, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
