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
from operator_agent.core.errors import ABOUT_ALL, each, most_tries, unless_all_failed
from operator_agent.core.store import Store
from operator_agent.effects.gate import later
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Agent, Job


# when
def candidates(store: Store, job: Job) -> list:
    """Companies of the job's kind that nobody has written to yet, whichever job it would be."""
    marks = ",".join("?" * len(job.planning.segments))
    return store.db.execute(
        f"SELECT * FROM companies c WHERE run=? AND segment IN ({marks}) AND NOT EXISTS"
        " (SELECT 1 FROM cases WHERE run=c.run AND subject=c.id) ORDER BY rowid",
        (store.run, *job.planning.segments),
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
    _left_over(store, reg)


def _left_over(store: Store, reg: Registry):
    """A company that no job is for would wait for ever, so the owner hears of each kind once."""
    served = {s for j in reg.jobs.values() if j.status == "live" and j.planning for s in j.planning.segments}
    rows = store.db.execute(
        "SELECT segment, COUNT(*) AS n FROM companies c WHERE run=? AND NOT EXISTS"
        " (SELECT 1 FROM cases WHERE run=c.run AND subject=c.id) GROUP BY segment",
        (store.run,),
    ).fetchall()
    for r in rows if served else []:
        if r["segment"] not in served:
            text = f"No job is for companies of kind {r['segment']!r}, so I write to none ({r['n']})."
            with store.tx():
                notify(store, reg, f"no job for {r['segment']}", text)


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


# what the specialists find out
def findings_of(store: Store, reg: Registry, job: Job, company: str) -> list[str]:
    """What the lead sees of a company: results in fixed words, never what somebody wrote."""
    shown = [n for a in reg.specialists(job).values() for n, f in a.returns.items() if f.lead_sees]
    return [f"{n}: {memory.entry(store, 'work', company, n) or 'not known'}" for n in shown]


def _proven(finding, answer, signs: int, facts: str) -> str | None:
    """A verdict without a quote from the facts counts as the last option, which means nobody knows."""

    def verdict(one: dict) -> str:
        return one["verdict"] if one["quote"] and checks.quoted(one["quote"], facts) else finding.options[-1]

    if finding.kind == "quote":
        return answer if answer and checks.quoted(answer, facts) else None
    if finding.kind == "choice":
        return verdict(answer)
    marks = {n: finding.options[-1] for n in range(1, signs + 1)}
    marks |= {n: verdict(one) for n, one in formats.marks(answer).items() if n in marks}
    count = Counter(marks.values())
    return ", ".join(f"{count[v]} {v}" for v in finding.options)


async def look(pool, store: Store, reg: Registry, job: Job, agent: Agent, company: str, trigger: dict) -> str:
    """Sends one specialist to one company, once. Only what the company's public facts prove is kept."""

    def said() -> str:
        found = {n: memory.entry(store, "work", company, n) for n, f in agent.returns.items() if f.lead_sees}
        return ", ".join(v if len(found) == 1 else f"{n}: {v}" for n, v in found.items() if v) or "done"

    done = f"seen by {agent.id}"
    if memory.entry(store, "work", company, done):
        return said()
    product = reg.products[job.planning.product]
    facts = "\n".join(f"{k}: {v}" for k, v in json.loads(store.company(company)["facts"]).items())
    parts = {
        "public_facts": facts,
        "fit_signs": "\n".join(f"{n}. {s}" for n, s in enumerate(product.fit_signs, 1)),
        "product": f"{product.name}: {product.summary}",
        "rules": "\n".join(r.text for r in reg.active_rules().values()),
    }
    signs = len(product.fit_signs)
    schema, about = formats.findings(agent.returns, signs), {**trigger, "company": company}
    answer, _ = await run_agent(pool, store, reg, agent, "company", parts, schema, trigger=about)
    with store.tx():
        for name, finding in agent.returns.items():
            if value := _proven(finding, answer[name], signs, facts):
                trust = "public" if finding.kind == "quote" else "own_record"
                memory.add(store, "work", company, name, value, source=trigger["source"], trust=trust)
        memory.add(store, "work", company, done, "yes", source=trigger["source"], trust="own_record")
    return said()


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
        self.outage: Exception | None = None
        self.failed: dict[tuple[str, str], Exception] = {}

    async def ask_specialist(self, specialist: str, company_ids: list[str]) -> str:
        """Have a specialist look at these companies, by id. Returns one line per company."""
        agent = self.reg.specialists(self.job).get(specialist)
        if agent is None:
            return f"refused: the specialists are {', '.join(self.reg.specialists(self.job))}"
        gate = asyncio.Semaphore(self.reg.owner.at_once.research)

        async def one(cid: str) -> str:
            if cid not in self.open:
                return "not a company waiting to be planned"
            before = self.failed.pop((specialist, cid), None)
            if before and most_tries(before) == 1:
                raise before
            async with gate:
                return await look(self.path.pool, self.store, self.reg, self.job, agent, cid, self.trigger)

        try:
            found, failed = await each(company_ids, one)
        except ABOUT_ALL as e:
            self.outage = e
            raise
        for cid, e in failed.items():
            self.failed[specialist, cid] = e
            step = {**self.trigger, "agent": f"code:{specialist}", "company": cid, "action": "failed"}
            self.store.log("step", {**step, "reason": f"{type(e).__name__}: {e}"})
        said = found | dict.fromkeys(failed, "nothing found, the specialist gave no usable answer")
        return "\n".join(f"{c}: {said[c]}" for c in dict.fromkeys(company_ids))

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
        change: one short instruction for whoever writes those messages. It reaches only the words of one
        message, not how many go out, when or to whom. The owner decides on it."""
        if refused := learning.refuse(target, change, self.reg.owner.price_words):
            return f"refused: {refused}"
        self.change = (target, change, why)
        return "recorded for the owner"

    def tools(self) -> list:
        """What the lead's entry gives it, of what makes sense this week."""
        now = [self.ask_specialist, self.propose_plan, *([self.propose_change] if self.missed else [])]
        return [t for t in now if t.__name__ in self.reg.agent_at(self.job, "plan").tools]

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
        " | ".join([c, store.company(c)["segment"], *findings_of(store, reg, job, c)]) for c in desk.open
    ]
    goals = f"{goal.target} cases at {goal.measure} within {goal.within_days} days." if goal else "None."
    if goal:
        goals += f" So far: {len([1 for m in store.logged('case.moved') if m['to'] == goal.measure])}."
    f = last_forecast(store, job.id)
    said = "None yet."
    if f:
        said = (
            f"Last batch: expected {f['expected_replies']} replies and {f['expected_wins']} wins,"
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
        "goals": f"{job.goal}. {goals}\nThis week's batch: {desk.size} companies.\nSpecialists: "
        + "; ".join(f"{i} ({a.does})" for i, a in reg.specialists(job).items()),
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
    desk, lead = _Desk(path, store, reg, job, trigger), reg.agent_at(job, "plan")
    if not desk.size:
        return lambda: None
    parts = _parts(store, reg, job, desk)
    try:
        await run_deep(path.pool, store, reg, lead.id, parts, desk.tools(), trigger=trigger)
    except ABOUT_ALL:
        raise
    except Exception as e:
        if desk.outage:
            raise desk.outage from e
        store.log(
            "step",
            {**trigger, "agent": f"code:{lead.id}", "action": "failed", "reason": f"{type(e).__name__}: {e}"},
        )
    chosen = desk.plan or desk.by_code()
    for specialist in reg.specialists(job):
        await desk.ask_specialist(specialist, chosen["companies"])
        failed = {c: e for (s, c), e in desk.failed.items() if s == specialist and c in chosen["companies"]}
        unless_all_failed(event, set(chosen["companies"]) - failed.keys(), failed)
    without = {(s, c) for s, c in desk.failed if c in chosen["companies"]}

    def write():
        for specialist in sorted({s for s, _ in without}):
            names = ", ".join(store.company(c)["name"] for s, c in sorted(without) if s == specialist)
            text = f"The {specialist} agent gave no usable answer about {names}, so I go on without it."
            notify(store, reg, f"no {specialist} for plan {event['id']}", f"{text} The trace says why.")
        if desk.missed:
            _propose(store, reg, job, desk)
        _write(store, reg, job, event, chosen, "lead" if desk.plan else "code", {c for _, c in without})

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


def _write(store: Store, reg: Registry, job: Job, event: dict, chosen: dict, author: str, without: set):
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
            if company not in without:
                move_case(store, reg, case_id, job.planning.researched, actor="engine")
        except MoveRefused:
            pass
        store.record_event(f"new:{case_id}", "case.new", {"case": case_id, "plan": event["id"]})
