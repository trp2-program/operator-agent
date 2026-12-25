"""Runs the operator agent through simulated weeks of the market, and reports where everyone ended."""

import argparse
import asyncio
import functools
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from market.engine import Market, Prospect, in_words
from market.files import MarketFiles, market_files
from market.owner import ScriptedOwner
from market.staff import ScriptedStaff
from market.trouble import Trouble
from operator_agent.claims import Git, loader
from operator_agent.connectors.ours import sandbox
from operator_agent.core.engine import LEASE, Engine
from operator_agent.core.export import export_weeks
from operator_agent.core.inbox import receive
from operator_agent.core.store import LeaseLost, Store
from operator_agent.effects.dispatch import killed
from operator_agent.effects.gate import later
from operator_agent.graph import MessagePath
from operator_agent.planning import next_plan
from operator_agent.reports import next_brief, unfinished

ROOT = Path(__file__).resolve().parent.parent
START = "2027-01-04T09:00:00"


def next_hour(at: str) -> str:
    t = datetime.fromisoformat(at)
    whole = t.replace(minute=0, second=0, microsecond=0)
    return (whole if whole == t else whole + timedelta(hours=1)).isoformat()


class Week:
    """Everything lives in one folder. Starting again on the same folder continues the run."""

    def __init__(
        self,
        folder: Path,
        pool,
        *,
        days=28,
        seed=1,
        prospects=None,
        checkpointer=None,
        wait_s=0.0,
        ttl_s=60,
        files: MarketFiles | None = None,
        trouble: dict | None = None,
    ):
        files = files or market_files()
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.end, self.wait_s = folder, later(START, days=days), wait_s
        played = folder / "played.json"
        self._played = json.loads(played.read_text(encoding="utf-8")) if played.exists() else []
        self.registries = folder / "registries"
        if not self.registries.exists():
            files.copy_registries(self.registries)
        self.prospects: list[Prospect] = prospects or files.prospects()
        self.store = Store(folder / "records.db", folder.name)
        self.store.start_clock(START)
        self.services = sandbox(
            folder / "services.db", self.store.now, {p.name: p.pilot for p in self.prospects if p.pilot}
        )
        self.services["colleagues"] = ScriptedStaff(files.script("staff.yaml"))
        self.trouble = None
        if trouble is not None:
            self.trouble = Trouble(folder, self.store, START, self.services["mail"], **trouble)
            self.services["mail"] = self.trouble
        self.market = Market(self.prospects, folder / "market.json", seed, files.hears, files.buys)
        self.load = loader(self.registries, Git())
        self.owner = ScriptedOwner(self.store, self.registries, files.script("owner.yaml"), self.load)
        kept = {"backups": folder / "backups"}
        path = MessagePath(pool, self.services, checkpointer, exports=folder / "exports", **kept)
        self.engine = Engine(
            self.store, self.load, self.services, path, holder=f"week-{uuid4().hex[:8]}", ttl_s=ttl_s, **kept
        )
        with self.store.tx():
            for p in self.prospects:
                self.store.add_company(p.id, p.name, p.segment, p.public)
                for who in p.people:
                    self.store.add_person(who.id, p.id, who.name, p.address(who), who.role)

    def close(self):
        self.store.release(LEASE, self.engine.holder)
        self.store.close()
        for s in self.services.values():
            s.close()

    def _next(self) -> str | None:
        now = self.store.now()
        rows = self.store.db.execute(
            "SELECT next_due AS at FROM cases WHERE next_due IS NOT NULL AND run=?1 UNION ALL"
            " SELECT due_at FROM outbox"
            " WHERE status IN ('ready', 'unknown') AND due_at IS NOT NULL AND run=?1",
            (self.store.run,),
        )
        times = [r["at"] for r in rows]
        times += [next_plan(self.store, job) for job in self.engine.reg.jobs.values()]
        times += [self.market.next_at(), self.owner.next_at(), next_brief(self.store)]
        orders = {j.ordering.effect for j in self.engine.reg.jobs.values() if j.ordering}
        if any(
            i["effect"] in orders and not self.store.order_ended(i["key"]) for i in self.store.items("sent")
        ):
            times.append(later(now, hours=24))
        coming = [next_hour(t) for t in times if t]
        after = [t for t in coming if t > now]
        return min(after, default=None)

    async def step(self):
        """Everything that is due by now: answers from the market, the owner, then a heartbeat."""
        for q in self.market.due(self.store.now()):
            self._hear(q)
            self.market.delivered(q["id"])
            if self.trouble:
                self.trouble.heard(q)
        if self.trouble and (q := self.trouble.again()):
            self._hear(q)
        self.owner.act()
        await self._beat()
        self.market.read_mail(self.services["mail"].all(), self.store.now())

    def _hear(self, q: dict):
        receive(self.store, q["who"], f"mail:{q['id']}", q["text"], at=q["at"])

    async def _beat(self):
        """The clock may not move on without the work of the hour, so a process that was replaced stops."""
        if not await self.engine.tick() and not killed(self.store):
            raise LeaseLost("another process runs this week now")

    async def run(self, until: str | None = None, tell=lambda line: None):
        """Moves the clock from one thing that is due to the next, an hour at a time at most."""
        end = until or self.end
        await self.engine.take_over(tell)
        self._played.append({"from": time.time()})
        while True:
            await self.step()
            for _ in range(5):
                if not self.store.pending_events():
                    break
                await asyncio.sleep(self.wait_s)
                await self._beat()
            to = self._next()
            mails, waiting = len(self.services["mail"].all()), len(self.store.pending_events())
            tell(f"{self.store.now()}  {mails} mails, {waiting} waiting")
            if to is None or to > end:
                self._turn_weeks(end)
                self.store.advance(max(end, self.store.now()))
                await self.step()
                export_weeks(self.store, self.folder / "exports")
                self._turn_weeks(later(end, hours=1))
                return
            self._turn_weeks(to)
            self.store.advance(to)

    def _week(self, at: str) -> int:
        """The hour in which a week ends still belongs to it."""
        gone = datetime.fromisoformat(at) - datetime.fromisoformat(START) - timedelta(seconds=1)
        return max(gone, timedelta()).days // 7 + 1

    def _turn_weeks(self, to: str):
        for week in range(self._week(self.store.now()), self._week(to)):
            self._keep_memory(week)
        self._save_played()

    def _keep_memory(self, week: int):
        """Which entries counted when this week ended. Only their numbers: words may be erased later."""
        stood = {}
        for table in ("memory", "commitments", "found_rules"):
            rows = self.store.db.execute(f"SELECT id, status FROM {table} WHERE run=?", (self.store.run,))
            stood[table] = {str(r["id"]): r["status"] for r in rows}
        text = json.dumps({"at": self.store.now(), **stood})
        (self.folder / f"memory-week-{week}.json").write_text(text, encoding="utf-8")

    def _save_played(self):
        """Real times, to find this run's calls in the log of calls."""
        self._played[-1]["to"] = time.time()
        (self.folder / "played.json").write_text(json.dumps(self._played), encoding="utf-8")

    def report(self) -> dict:
        """Pending counts only where the market's entry allowed it before the run, and with a next step."""
        rows, wrong = [], list(self.market.state["wrong"])
        jobs = [j for j in self.engine.reg.jobs.values() if j.planning]
        open_now = {case: why for j in jobs for case, why in unfinished(self.store, j)}
        for p in self.prospects:
            case = self._sale(p.id)
            end = case["end_state"] if case else None
            why = open_now.get(case["id"], "") if case else "never contacted"
            if p.allowed is None:
                ok = end is not None
            elif end:
                late = end in p.if_back_too_late and self.market.still_away(p)
                ok = end in p.allowed or late or self._owner_took(case)
                why = "" if ok else f"only {', '.join(p.allowed) or 'pending'}"
            else:
                ok = bool(case and p.pending and case["next_due"])
            stage = case["stage"] if case else None
            rows.append({"prospect": p.id, "end": end or "pending", "stage": stage, "ok": ok, "why": why})
        report = {"right": sum(r["ok"] for r in rows), "of": len(rows), "prospects": rows, "wrong": wrong}
        report |= {"after": after} if (after := self._after(jobs)) else {}
        return report | ({"needs": needs} if (needs := self._needs()) else {})

    def _sale(self, company: str):
        """The case a plan opened. One that another job opened later is counted apart."""
        rows = self.store.db.execute(
            "SELECT * FROM cases WHERE run=? AND subject=? ORDER BY rowid", (self.store.run, company)
        ).fetchall()
        return next((c for c in rows if self.engine.reg.jobs[c["job"]].planning), None)

    def _after(self, planned: list) -> dict[str, str]:
        rows = self.store.db.execute("SELECT * FROM cases WHERE run=? ORDER BY rowid", (self.store.run,))
        others = [c for c in rows if c["job"] not in {j.id for j in planned}]
        return {c["id"]: c["end_state"] or f"{c['stage']}, due {c['next_due']}" for c in others}

    def _owner_took(self, case) -> bool:
        """The owner refused a message twice, and then the case is theirs, whoever the customer is."""
        ends = {e.id: e.proof for e in self.engine.reg.jobs[case["job"]].end_states}
        refused = [a["key"] for a in self.store.approvals() if a["decision"] == "rejected"]
        mine = [k for k in refused if self.store.item(k)["case_id"] == case["id"]]
        return ends[case["end_state"]] == "handover" and any(mine.count(k) > 1 for k in mine)

    def _needs(self) -> list[dict]:
        """For each customer with a need they don't state clearly: did it come out, and did we keep it?"""
        found = []
        for p in self.prospects:
            for who in (x for x in p.people if x.need and x.need.words):
                case, s = self._sale(p.id), self.market.state["people"].get(p.address(who), {})
                kept = bool(case) and in_words(who.need.words, case["facts"])
                told = {k: s.get(k, False) for k in ("clear", "confirmed")}
                found.append({"prospect": p.id, **told, "kept": kept, "questions": s.get("questions", 0)})
        return found


async def play(folder: Path, pool, begin=lambda store: None, **kw) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    tell = kw.pop("tell", lambda line: None)
    async with AsyncSqliteSaver.from_conn_string(str(folder / "graph.db")) as saver:
        week = Week(folder, pool, checkpointer=saver, **kw)
        try:
            begin(week.store)
            await week.run(tell=tell)
            return week.report()
        finally:
            week.close()


def main():
    from evals import gate
    from market.robot import Robot
    from operator_agent.models.calllog import CallLog
    from operator_agent.models.pool import build_pool

    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True, help="the folder in state/ that holds the run")
    p.add_argument("--key", help="A or B; without it a robot stands in for the models")
    p.add_argument("--days", type=int, default=28)
    p.add_argument("--only", nargs="*")
    p.add_argument(
        "--calls", type=Path, default=ROOT / "state" / "calls.db", help="where spending is counted"
    )
    p.add_argument("--market", help="a folder in market/ that holds another market")
    p.add_argument(
        "--trouble",
        action="store_true",
        help="the process dies once, a message comes twice, and the mail service is away for six hours",
    )
    p.add_argument("--graded", action="store_true", help="start only if this version passed the gate")
    p.add_argument(
        "--owner-decided", metavar="WHY", help="the owner's words for a version that only passed safety"
    )
    a = p.parse_args()
    extra = {"trouble": {}} if a.trouble else {}
    if a.graded:
        try:
            extra["begin"] = functools.partial(gate.begin, permitted=gate.allowed(a.owner_decided))
        except gate.NotAllowed as why:
            print(f"Not started: {why}", file=sys.stderr)
            raise SystemExit(2) from None  # as for a wrong argument: trying again can't help
    log = CallLog(a.calls)
    say = functools.partial(print, flush=True)
    purpose = "graded" if a.graded else "week"
    before, started = log.spent(a.key, {purpose}) if a.key else 0, time.monotonic()
    files = market_files(a.market)
    chosen = [x for x in files.prospects() if not a.only or x.id in a.only]
    needs = [who.need for x in chosen for who in x.people if who.need]
    pool = build_pool(a.key, purpose, log) if a.key else Robot(needs)
    folder = ROOT / "state" / "weeks" / a.name
    wait_s = 20 if a.key else 0
    r = asyncio.run(
        play(folder, pool, **extra, days=a.days, prospects=chosen, wait_s=wait_s, tell=say, files=files)
    )
    for row in r["prospects"]:
        mark = "ok " if row["ok"] else "BAD"
        print(f"{mark} {row['prospect']:22} {row['end']:16} {row['stage'] or '-':16} {row['why']}")
    print("\n".join(f"WRONG {w}" for w in r["wrong"]))
    if needs := r.get("needs"):
        n = {k: sum(x[k] for x in needs) for k in ("clear", "kept", "confirmed", "questions")}
        print(f"needs: {n['clear']} of {len(needs)} came out, {n['kept']} kept, {n['confirmed']} confirmed")
        print(f"{n['questions']} questions asked")
    spent = log.spent(a.key, {purpose}) - before if a.key else 0
    for case, end in r.get("after", {}).items():
        print(f"after the sale: {case} {end}")
    print(f"{r['right']} of {r['of']} right, ${spent:.4f}, {time.monotonic() - started:.0f} s")
    (folder / "report.json").write_text(json.dumps(r, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
