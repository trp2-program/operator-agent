"""The weekly plan of a job: research, a batch and a forecast. The lead proposes; code checks and writes."""

import asyncio
import json
from collections import Counter
from collections.abc import Callable

from operator_agent import learning
from operator_agent.agents import checks, formats
from operator_agent.agents.run import run_agent
from operator_agent.core import memory
from operator_agent.core.cases import MoveRefused, move_case
from operator_agent.core.errors import Outage
from operator_agent.core.store import Store
from operator_agent.effects.gate import later
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Job

AT_ONCE = 5


# when
def candidates(store: Store, job: Job) -> list:
    """Companies this job hasn't opened a case for."""
    return store.db.execute(
        "SELECT * FROM companies c WHERE run=? AND NOT EXISTS"
        " (SELECT 1 FROM cases WHERE run=c.run AND job=? AND subject=c.id) ORDER BY rowid",
        (store.run, job.id),
    ).fetchall()


def next_plan(store: Store, job: Job) -> str | None:
    """When the job plans again; None when it has nothing left to start or to score."""
    if not job.planning:
        return None
    last = store.db.execute(
        "SELECT at FROM events WHERE run=? AND kind='plan.due' AND json_extract(body, '$.job')=?"
        " ORDER BY id DESC",
        (store.run, job.id),
    ).fetchone()
    if not candidates(store, job) and not open_forecast(store, job.id):
        return None
    return later(last["at"], days=job.planning.every_days) if last else store.now()


def wake_plans(store: Store, reg: Registry):
    for job in reg.jobs.values():
        at = next_plan(store, job) if job.status == "live" else None
        if at and at <= store.now():
            store.record_event(f"plan:{job.id}:{at}", "plan.due", {"job": job.id}, at=at)


# forecasts
def open_forecast(store: Store, job_id: str):
    return store.db.execute(
        "SELECT * FROM forecasts WHERE run=? AND job=? AND scored_at IS NULL ORDER BY id DESC",
        (store.run, job_id),
    ).fetchone()


def actual(store: Store, job: Job, companies: list[str]) -> dict[str, int]:
    """Counted from the records: companies that wrote back, and cases that reached the job's goal."""
    marks = ",".join("?" * len(companies))
    cases = store.db.execute(
        f"SELECT * FROM cases WHERE run=? AND job=? AND subject IN ({marks})", (store.run, job.id, *companies)
    ).fetchall()
    replies = sum(bool(store.events_for(c["id"], "message.in")) for c in cases)
    return {"replies": replies, "wins": sum(reached(store, c["id"], job) for c in cases)}


def reached(store: Store, case_id: str, job: Job) -> bool:
    moves = [m for m in store.logged("case.moved") if m["case"] == case_id]
    return any(m["to"] in job.planning.wins for m in moves)


def score(store: Store, job: Job) -> None:
    f = open_forecast(store, job.id)
    if f and store.now() >= later(f["at"], days=job.planning.every_days):
        got = actual(store, job, json.loads(f["companies"]))
        store.db.execute(
            "UPDATE forecasts SET actual_replies=?, actual_wins=?, scored_at=? WHERE id=?",
            (got["replies"], got["wins"], store.now(), f["id"]),
        )


def last_forecast(store: Store, job_id: str):
    return store.db.execute(
        "SELECT * FROM forecasts WHERE run=? AND job=? ORDER BY id DESC", (store.run, job_id)
    ).fetchone()


# research
def fit_of(store: Store, company: str) -> str | None:
    return memory.entry(store, "work", company, "fit")


async def research(pool, store: Store, reg: Registry, job: Job, company: str, trigger: dict) -> str:
    """Judges one company from its public facts. A verdict without a quote from them is unknown."""
    if known := fit_of(store, company):
        return known
    signs = reg.products[job.planning.product].fit_signs
    public = json.loads(store.company(company)["facts"])
    shown = "\n".join(f"{k}: {v}" for k, v in public.items())
    parts = {"public_facts": shown, "fit_signs": "\n".join(f"{n}. {s}" for n, s in enumerate(signs, 1))}
    answer, _ = await run_agent(
        pool, store, reg, "research", parts, formats.fit(len(signs)), trigger={**trigger, "company": company}
    )
    verdicts = {n: "unknown" for n in range(1, len(signs) + 1)}
    for s in answer["signs"]:
        if s["n"] in verdicts and s["quote"] and checks.quoted(s["quote"], shown):
            verdicts[s["n"]] = s["verdict"]
    count = Counter(verdicts.values())
    fit = ", ".join(f"{count[v]} {v}" for v in ("yes", "no", "unknown"))
    with store.tx():
        memory.add(store, "work", company, "fit", fit, source=trigger["source"], trust="own_record")
        if answer["angle"] and checks.quoted(answer["angle"], shown):
            memory.add(
                store, "work", company, "angle", answer["angle"], source=trigger["source"], trust="public"
            )
    return fit


# the plan
class _Desk:
    """What the lead can do. It names companies by id and never sees what they wrote."""

    def __init__(self, path, store: Store, reg: Registry, job: Job, trigger: dict):
        self.path, self.store, self.reg, self.job, self.trigger = path, store, reg, job, trigger
        self.open = [c["id"] for c in candidates(store, job)]
        self.size = min(job.planning.batch, len(self.open))
        self.plan: dict | None = None
        last = last_forecast(store, job.id)
        short = learning.missed(last)
        self.missed = last if short and not learning.proposed(store, last["id"]) else None
        self.change: tuple[str, str, str] | None = None
        self.outage: Outage | None = None

    async def start_research(self, company_ids: list[str]) -> str:
        """Have the research agent judge these companies, by id. Returns one line per company."""
        gate = asyncio.Semaphore(AT_ONCE)

        async def one(cid: str) -> str:
            if cid not in self.open:
                return f"{cid}: not a company waiting to be planned"
            async with gate:
                fit = await research(self.path.pool, self.store, self.reg, self.job, cid, self.trigger)
            return f"{cid}: {fit}"

        try:
            return "\n".join(await asyncio.gather(*(one(c) for c in dict.fromkeys(company_ids))))
        except Outage as e:
            self.outage = e
            raise

    async def propose_plan(
        self, company_ids: list[str], expected_replies: int, expected_wins: int, why: str
    ) -> str:
        """Propose this week's batch, best fit first, with your forecast for it. Call it once, at the end."""
        wrong = [c for c in company_ids if c not in self.open]
        if wrong:
            return f"refused: {', '.join(wrong)} can't be planned"
        if len(set(company_ids)) != self.size or len(company_ids) != self.size:
            return f"refused: the batch needs {self.size} different companies"
        if not 0 <= expected_wins <= expected_replies <= self.size:
            return f"refused: a forecast lies between 0 and {self.size}, with no more wins than replies"
        self.plan = {
            "companies": company_ids,
            "replies": expected_replies,
            "wins": expected_wins,
            "why": why,
        }
        return "recorded, you are done"

    async def propose_change(self, target: str, change: str, why: str) -> str:
        """Propose one change after a forecast that was missed. target: first_message, follow_up or reply.
        change: one short instruction for whoever writes those messages. The owner decides on it."""
        if refused := learning.refuse(target, change, self.reg.owner.price_words):
            return f"refused: {refused}"
        self.change = (target, change, why)
        return "recorded for the owner"

    def tools(self) -> list:
        return [self.start_research, self.propose_plan, *([self.propose_change] if self.missed else [])]

    def by_code(self) -> dict:
        last = last_forecast(self.store, self.job.id)
        replies = last["actual_replies"] if last and last["actual_replies"] is not None else self.size // 2
        wins = last["actual_wins"] if last and last["actual_wins"] is not None else self.size // 5
        replies = min(replies, self.size)
        why = "The lead gave no usable plan, so the batch is the next companies on the list."
        return {
            "companies": self.open[: self.size],
            "replies": replies,
            "wins": min(wins, replies),
            "why": why,
        }


def _parts(store: Store, reg: Registry, job: Job, desk: _Desk) -> dict[str, str]:
    goal = next((g for g in reg.owner.goals if g.job == job.id), None)
    rows = store.db.execute("SELECT * FROM cases WHERE run=? AND job=? ORDER BY id", (store.run, job.id))
    lines = [
        f"{c['subject']} | {c['stage']} | {c['end_state'] or 'open'} | next step {c['next_due'] or 'none'}"
        for c in rows
    ]
    waiting = [
        f"{c} | {store.company(c)['segment']} | fit: {fit_of(store, c) or 'not researched'}"
        for c in desk.open
    ]
    goals = f"{goal.target} cases at {goal.measure} within {goal.within_days} days." if goal else "None."
    if goal:
        goals += f" So far: {len([1 for m in store.logged('case.moved') if m['to'] == goal.measure])}."
    f = last_forecast(store, job.id)
    said = "None yet."
    if f:
        said = (
            f"Last batch: expected {f['expected_replies']} replies and {f['expected_wins']} calls,"
            f" got {f['actual_replies']} and {f['actual_wins']}."
        )
    if desk.missed:
        batch = [f"{job.id}:{c}" for c in json.loads(f["companies"])]
        ends = Counter((c["end_state"] or c["stage"]) for c in rows if c["id"] in batch)
        said += f" That is a miss. The batch now: {', '.join(f'{n} {k}' for k, n in ends.most_common())}."
        said += " Before the plan, call propose_change once."
    if made := learning.active(store, job.id):
        said += " Changes in use: " + " ".join(f"{c['target']}: {c['change']}" for c in made)
    return {
        "case_lines": "Started:\n"
        + ("\n".join(lines) or "none")
        + "\n\nWaiting to be planned:\n"
        + "\n".join(waiting),
        "goals": f"{job.goal}. {goals}\nThis week's batch: {desk.size} companies.",
        "forecast": said,
    }


async def plan(path, store: Store, reg: Registry, event: dict) -> Callable[[], None]:
    from operator_agent.agents.deep import run_deep  # slow to import, and only planning needs it

    job = reg.jobs[event["body"]["job"]]
    trigger = {
        "event": event["id"],
        "trigger": event["kind"],
        "job": job.id,
        "case": None,
        "source": event["source_id"],
    }
    with store.tx():
        score(store, job)
    desk = _Desk(path, store, reg, job, trigger)
    if not desk.size:
        return lambda: None
    parts = _parts(store, reg, job, desk)
    try:
        await run_deep(path.pool, store, reg, "lead", parts, desk.tools(), trigger=trigger)
    except Outage:
        raise
    except Exception as e:
        if desk.outage:
            raise desk.outage from e
        store.log(
            "step",
            {**trigger, "agent": "code:lead", "action": "failed", "reason": f"{type(e).__name__}: {e}"},
        )
    chosen = desk.plan or desk.by_code()
    await desk.start_research(chosen["companies"])

    def write():
        if desk.missed:
            _propose(store, reg, job, desk)
        _write(store, reg, job, event, chosen, "lead" if desk.plan else "code")

    return write


def _propose(store: Store, reg: Registry, job: Job, desk: _Desk):
    """Every miss brings one proposal to the owner, the lead's or a standard one."""
    f = desk.missed
    target, change = learning.DEFAULTS[learning.missed(f)]
    why = "The lead proposed nothing, so this is the standard first step."
    if desk.change:
        target, change, why = desk.change
    result = (
        f"Expected {f['expected_replies']} replies and {f['expected_wins']} wins,"
        f" got {f['actual_replies']} and {f['actual_wins']}. {why}"
    )
    by = "lead" if desk.change else "code"
    learning.propose(store, reg, job.id, f, target, change, result, by)


def _write(store: Store, reg: Registry, job: Job, event: dict, chosen: dict, author: str):
    store.db.execute(
        "INSERT INTO forecasts (run, job, event, author, companies, expected_replies, expected_wins, why, at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (store.run, job.id, event["id"], author, json.dumps(chosen["companies"]))
        + (chosen["replies"], chosen["wins"], chosen["why"], store.now()),
    )
    learning.use(store, job.id, event["id"])
    if author == "code":
        notify(store, reg, f"plan {event['id']}", f"{chosen['why']} The trace says why the lead stopped.")
    for company in chosen["companies"]:
        case_id = f"{job.id}:{company}"
        store.open_case(case_id, job.id, company, job.stages[0].id, job.planning.product)
        try:
            move_case(store, reg, case_id, job.planning.researched, actor="engine")
        except MoveRefused:
            pass
        store.record_event(f"new:{case_id}", "case.new", {"case": case_id, "plan": event["id"]})
