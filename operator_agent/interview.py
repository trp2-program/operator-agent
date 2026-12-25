"""Asks the owner's people about unwritten rules at the start of a run: a question per topic, then at most
one follow-up to whoever knows best."""

import re
from collections.abc import Callable
from typing import Protocol

from operator_agent.agents import formats
from operator_agent.agents.checks import quoted, to_tell, whole
from operator_agent.agents.run import run_agent
from operator_agent.connectors.base import CallFailed
from operator_agent.core.errors import each, unless_all_failed
from operator_agent.core.rules import keep_rule
from operator_agent.core.store import Store
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Job

QUESTIONS_MAX = 40
FOLLOW_UP_MAX = 300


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


def _who(people: list[dict]) -> str:
    return "; ".join(f"{p['id']}: {p['name']}, {p['role']}" for p in people)


async def interview(path, store: Store, reg: Registry, event: dict) -> Callable[[], None]:
    job, staff = reg.jobs[event["body"]["job"]], path.connectors["colleagues"]
    people = await staff.people()
    asks, names = reg.agent_at(job, "interview"), {p["id"]: p["name"] for p in people}
    topics = job.interview[: QUESTIONS_MAX // (len(people) + 1)]
    trigger = {"event": event["id"], "trigger": event["kind"], "job": job.id, "case": None}

    async def one(topic) -> list[tuple]:
        question = topic.ask.replace("{owner}", reg.owner.name)
        for person in people:
            await _ask(staff, store, job, person, topic.id, question)
        rows = [r for p in people if (r := _answer(store, job, p["id"], question))["answer"]]
        if not rows:
            return []
        said = [(r["who"], question, r["answer"]) for r in rows]
        answer = await find(said, more=True)
        again = answer.get("follow_up")
        if more := await follow_up(topic, question, again, said):
            said.append(more)
            answer = await find(said, more=False)
        found = []
        for r in answer["rules"]:
            words = "\n".join(a for who, _, a in said if who == r["who"])
            if quoted(r["quote"], words):
                # a quote cut short loses the day or the condition the rule depends on
                quote = whole(r["quote"].strip(), words)
                told = to_tell(r.get("customers_may_hear"), quote, list(names.values()))
                found.append((topic.id, topic.action, r["rule"], quote, names[r["who"]], told))
            else:
                store.log("rule.refused", {"why": "they didn't say that", **r})
        return found

    def unsorted(topic) -> list[tuple]:
        """What they said, whole. It only makes us stricter, and the owner drops what is no rule."""
        rows = store.db.execute(
            "SELECT name, answer FROM answers WHERE run=? AND job=? AND topic IN (?, ?)"
            " AND answer IS NOT NULL ORDER BY id",
            (store.run, job.id, topic.id, f"{topic.id}, asked again"),
        ).fetchall()
        return [(topic.id, topic.action, r["answer"], r["answer"], r["name"], None) for r in rows]

    async def find(said: list[tuple[str, str, str]], *, more: bool) -> dict:
        told, last = [], None
        for who, question, words in said:
            told += [f"Question: {question}"] if question != last else []
            told, last = [*told, f"{who}: {words}"], question
        parts = {
            "rules": "\n".join(r.text for r in reg.active_rules().values()),
            "answers": "\n".join([*told, f"\nThe people: {_who(people)}"]),
        }
        schema = formats.unwritten(list(names), follow_up=more)
        answer, _ = await run_agent(path.pool, store, reg, asks, "interview", parts, schema, trigger=trigger)
        return answer

    def named_by(who: str, said: list[tuple[str, str, str]]) -> dict | None:
        """Whoever hints at a rule and names a colleague has told us who knows it."""
        words = " ".join(a for w, _, a in said if w == who)
        named = [p for p in people if p["id"] != who and p["name"].split()[0] in re.findall(r"\w+", words)]
        return named[0] if len(named) == 1 else None

    async def follow_up(topic, question: str, wanted: dict | None, said: list):
        """At most one per topic. After a restart the one already asked counts, however it was worded."""
        kept = f"{topic.id}, asked again"
        row = store.db.execute(
            "SELECT * FROM answers WHERE run=? AND job=? AND topic=?", (store.run, job.id, kept)
        ).fetchone()
        if row is None:
            text = " ".join((wanted or {}).get("question", "").split())[:FOLLOW_UP_MAX]
            if not text.endswith("?") or text == question:
                return None
            person = named_by(wanted["who"], said) or next(p for p in people if p["id"] == wanted["who"])
            await _ask(staff, store, job, person, kept, text)
            row = _answer(store, job, person["id"], text)
        return (row["who"], row["question"], row["answer"]) if row["answer"] else None

    done, failed = await each(topics, one)
    unless_all_failed(event, done, failed)
    for topic, e in failed.items():
        step = {**trigger, "agent": f"code:{asks.id}", "topic": topic.id, "action": "failed"}
        store.log("step", {**step, "reason": f"{type(e).__name__}: {e}"})
    found = [f for t in topics for f in (done[t] if t in done else unsorted(t))]

    def write():
        new = [f for *f, told in found if keep_rule(store, job.id, *f, told=told)]
        again = store.db.execute(
            "SELECT COUNT(*) FROM answers WHERE run=? AND job=? AND topic LIKE '%, asked again'",
            (store.run, job.id),
        ).fetchone()[0]
        silent = store.db.execute(
            "SELECT DISTINCT name FROM answers WHERE run=? AND job=? AND answer IS NULL", (store.run, job.id)
        ).fetchall()
        lines = [f'{rule} ({who}: "{quote}")' for _, _, rule, quote, who in new]
        text = f"I asked {len(people)} of your people about rules nobody wrote down, and found {len(new)}."
        if again:
            text += f" {again} answer{'s were' if again > 1 else ' was'} unclear, so I asked once more."
        if lines:
            text += f" I follow them from now on; drop any that is wrong. {' '.join(lines)}"
        if failed:
            about = ", ".join(t.id for t in failed)
            text += f" I couldn't sort the answers about {about}, so I keep them word for word."
        if silent:
            text += f" No answer from {', '.join(r['name'] for r in silent)}, so a rule may be missing."
        notify(store, reg, f"interview {job.id}", text)

    return write
