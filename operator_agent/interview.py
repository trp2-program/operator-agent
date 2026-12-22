"""Asks the owner's people about unwritten rules at the start of a run, one topic per question."""

import asyncio
from collections.abc import Callable
from typing import Protocol

from operator_agent.agents import formats
from operator_agent.agents.checks import quoted
from operator_agent.agents.run import run_agent
from operator_agent.connectors.base import CallFailed
from operator_agent.core.rules import keep_rule
from operator_agent.core.store import Store
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Job

QUESTIONS_MAX = 40


class Colleagues(Protocol):
    """People who work with the owner. ask raises CallUnknown when there is no answer to go by."""

    async def people(self) -> list[dict]: ...

    async def ask(self, person: str, question: str) -> str: ...


def wake_interviews(store: Store, reg: Registry, connectors: dict):
    """Once per job and run, as soon as there is somebody to ask."""
    for job in reg.jobs.values():
        if job.status == "live" and job.interview and "colleagues" in connectors:
            store.record_event(f"interview:{job.id}", "interview.due", {"job": job.id})


def _answer(store: Store, job: Job, who: str, question: str):
    return store.db.execute(
        "SELECT * FROM answers WHERE run=? AND job=? AND who=? AND question=?",
        (store.run, job.id, who, question),
    ).fetchone()


async def _ask(staff: Colleagues, store: Store, job: Job, person: dict, topic: str, question: str):
    """An answer is kept at once, so an outage later in the interview asks nobody twice."""
    if _answer(store, job, person["id"], question):
        return
    try:
        said = await staff.ask(person["id"], question)
    except CallFailed:
        said = None
    store.db.execute(
        "INSERT INTO answers (run, job, who, name, topic, question, answer, at) VALUES (?,?,?,?,?,?,?,?)",
        (store.run, job.id, person["id"], person["name"], topic, question, said, store.now()),
    )


async def interview(path, store: Store, reg: Registry, event: dict) -> Callable[[], None]:
    job, staff = reg.jobs[event["body"]["job"]], path.connectors["colleagues"]
    people = await staff.people()
    asks = reg.agent_at(job, "interview")
    topics = job.interview[: QUESTIONS_MAX // max(len(people), 1)]
    trigger = {"event": event["id"], "trigger": event["kind"], "job": job.id, "case": None}
    found = []

    async def one(topic):
        question = topic.ask.replace("{owner}", reg.owner.name)
        for person in people:
            await _ask(staff, store, job, person, topic.id, question)
        rows = [r for p in people if (r := _answer(store, job, p["id"], question))["answer"]]
        if not rows:
            return
        said = {r["who"]: r["answer"] for r in rows}
        parts = {
            "rules": "\n".join(r.text for r in reg.active_rules().values()),
            "answers": f"Question: {question}\n" + "\n".join(f"{w}: {a}" for w, a in said.items()),
        }
        schema = formats.unwritten(list(said))
        answer, _ = await run_agent(path.pool, store, reg, asks, "interview", parts, schema, trigger=trigger)
        names = {r["who"]: r["name"] for r in rows}
        for r in answer["rules"]:
            if quoted(r["quote"], said[r["who"]]):
                found.append((topic.id, topic.action, r["rule"], r["quote"].strip(), names[r["who"]]))
            else:
                store.log("rule.refused", {"why": "they didn't say that", **r})

    await asyncio.gather(*(one(t) for t in topics))
    order = [t.id for t in topics]
    found.sort(key=lambda f: order.index(f[0]))

    def write():
        new = [f for f in found if keep_rule(store, job.id, *f)]
        silent = store.db.execute(
            "SELECT DISTINCT name FROM answers WHERE run=? AND job=? AND answer IS NULL", (store.run, job.id)
        ).fetchall()
        lines = [f'{rule} ({who}: "{quote}")' for _, _, rule, quote, who in new]
        text = f"I asked {len(people)} of your people about rules nobody wrote down, and found {len(new)}."
        if lines:
            text += f" I follow them from now on; drop any that is wrong. {' '.join(lines)}"
        if silent:
            text += f" No answer from {', '.join(r['name'] for r in silent)}, so a rule may be missing."
        notify(store, reg, f"interview {job.id}", text)

    return write
