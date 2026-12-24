"""The weekly goal report and the daily brief. Code counts everything from the records; no model writes."""

import json
from collections import Counter
from datetime import datetime, timedelta

from operator_agent.core.store import Store
from operator_agent.effects.gate import later
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Goal, Job

WEEK = 7


def _logged(store: Store, kind: str, since: str, until: str) -> list[dict]:
    rows = store.db.execute(
        "SELECT body FROM log WHERE run=? AND kind=? AND at>=? AND at<? ORDER BY id",
        (store.run, kind, since, until),
    )
    return [json.loads(r["body"]) for r in rows]


def started(store: Store) -> str | None:
    return store.db.execute(
        "SELECT MIN(at) FROM (SELECT at FROM log WHERE run=?1 UNION ALL SELECT at FROM events WHERE run=?1)",
        (store.run,),
    ).fetchone()[0]


# the goal
def standing(store: Store, goal: Goal, until: str) -> dict:
    """The measure against an even pace. Each case counts once."""
    start = started(store)
    reached = {
        m["case"]
        for m in _logged(store, "case.moved", start, until)
        if m["to"] == goal.measure and store.case(m["case"])["job"] == goal.job
    }
    days = (datetime.fromisoformat(until) - datetime.fromisoformat(start)).days
    pace = round(goal.target * min(days / goal.within_days, 1), 1)
    return {"count": len(reached), "target": goal.target, "days": days, "pace": pace}


def _why(store: Store, goal: Goal) -> str:
    rows = store.db.execute("SELECT * FROM cases WHERE run=? AND job=?", (store.run, goal.job)).fetchall()
    wrote = sum(bool(store.events_for(c["id"], "message.in")) for c in rows)
    unopened = store.db.execute(
        "SELECT COUNT(*) FROM companies c WHERE run=? AND NOT EXISTS"
        " (SELECT 1 FROM cases WHERE run=c.run AND job=? AND subject=c.id)",
        (store.run, goal.job),
    ).fetchone()[0]
    waits = len(store.approvals(open_only=True))
    ends = Counter(c["end_state"] or "still open" for c in rows)
    stands = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in ends.most_common())
    why = f"{len(rows)} companies started, {wrote} wrote back; now {stands or 'nothing'}."
    return f"{why} {unopened} not started yet, {waits} approvals waiting for you."


def goal_report(store: Store, goal: Goal, until: str) -> tuple[dict, str]:
    s = standing(store, goal, until)
    what = goal.measure.replace("_", " ")
    line = (
        f"{s['count']} of {s['target']} cases reached {what} after {s['days']} days (of {goal.within_days})."
    )
    if s["count"] >= s["target"]:
        return s | {"status": "reached"}, f"{line} The goal is reached."
    over = s["days"] >= goal.within_days
    if not over and s["count"] >= s["pace"]:
        return s | {"status": "on_track"}, f"{line} On track: an even pace would be {s['pace']} by now."
    status = "missed" if over else "at_risk"
    says = "The goal is missed." if over else f"At risk: an even pace would be {s['pace']} by now."
    return s | {"status": status}, f"{line} {says} Why: {_why(store, goal)}"


def weekly(store: Store, reg: Registry):
    """One report per finished week, also for a week that ended while nothing was running."""
    start = started(store)
    if start is None:
        return
    done = {(r["goal"], r["week"]) for r in store.logged("goal.report")}
    for goal in reg.owner.goals:
        for n in range(1, -(-goal.within_days // WEEK) + 1):
            end = later(start, days=WEEK * n)
            if end > store.now():
                break
            if (goal.id, n) in done:
                continue
            with store.tx():
                facts, text = goal_report(store, goal, end)
                store.log("goal.report", {"goal": goal.id, "week": n, **facts, "text": text})
                notify(store, reg, f"goal {goal.id} week {n}", f"Week {n}: {text}")


# the day
def unfinished(store: Store, job: Job) -> list[tuple[str, str]]:
    """Every case without an end, and what it is waiting for."""
    found = []
    rows = store.db.execute(
        "SELECT * FROM cases WHERE run=? AND job=? AND end_state IS NULL ORDER BY id", (store.run, job.id)
    )
    for c in rows.fetchall():
        if any(store.item(a["key"])["case_id"] == c["id"] for a in store.approvals(open_only=True)):
            why = "waits for your approval"
        elif open_sends := [i for i in store.items("sending", "unknown", case_id=c["id"]) if i["contact"]]:
            why = (
                "a message is being sent" if open_sends[0]["due_at"] else "waits for you to settle a message"
            )
        elif c["next_due"]:
            why = f"next step on {c['next_due'][:10]}"
        else:
            why = "has no next step"
        found.append((c["id"], why))
    return found


def _done(store: Store, reg: Registry, since: str, until: str) -> list[str]:
    rows = store.db.execute(
        "SELECT * FROM outbox WHERE run=? AND status='sent' AND updated_at>=? AND updated_at<? ORDER BY id",
        (store.run, since, until),
    ).fetchall()
    sent: dict[str, list[int]] = {}
    for i in rows:
        if i["effect"] != "notify-owner":
            sent.setdefault(i["effect"], []).append(i["id"])
    lines = [f"{len(ids)} {effect} ({', '.join(f'#{n}' for n in ids)})" for effect, ids in sent.items()]
    ends = {e.id for j in reg.jobs.values() for e in j.end_states}
    moved = [m for m in _logged(store, "case.moved", since, until) if m["to"] in ends]
    return lines + [f"{m['case']} is now {m['to'].replace('_', ' ')}" for m in moved]


def waiting_for_owner(store: Store) -> list[str]:
    now, found = datetime.fromisoformat(store.now()), []
    for a in store.approvals(open_only=True):
        item, hours = (
            store.item(a["key"]),
            (now - datetime.fromisoformat(a["asked_at"])).total_seconds() / 3600,
        )
        found.append(f"[{a['id']}] {item['effect']} for {item['case_id'] or 'the job'}, {hours:.0f} h")
    return found + [
        f"{i['effect']} for {i['case_id'] or 'the job'}: did it go out?"
        f" (operator-agent settle {i['key'][:12]})"
        for i in store.items("unknown")
        if not i["due_at"]
    ]


def _risks(store: Store, reg: Registry, since: str, until: str) -> list[str]:
    found = []
    for goal in reg.owner.goals:
        facts, text = goal_report(store, goal, until)
        if facts["status"] in ("at_risk", "missed") and facts["days"] >= WEEK:
            found.append(f"goal {goal.id}: {facts['count']} of {facts['target']}, pace {facts['pace']}")
    for i in store.items("sent"):
        if store.event_from(f"order:{i['key']}:late") and not store.order_ended(i["key"]):
            found.append(f"the order for {i['case_id']} is late")
    for p in store.db.execute(
        "SELECT * FROM commitments WHERE run=? AND status='broken' AND due>=? AND due<?",
        (store.run, later(since, days=-1), until),
    ):
        found.append(f"a promise in {p['case_id']} is late")
    stuck = store.db.execute(
        "SELECT COUNT(*) FROM events WHERE run=? AND (status='parked' AND at>=?"
        " OR status='received' AND note IS NOT NULL)",
        (store.run, since),
    ).fetchone()[0]
    if stuck:
        found.append(f"{stuck} events set aside or waiting for a service")
    if n := sum(bool(i["due_at"]) for i in store.items("unknown")):
        found.append(f"{n} sends without a clear answer are tried again")
    for job in reg.jobs.values():
        found += [f"{case} {why}" for case, why in unfinished(store, job) if why == "has no next step"]
    return found


def _next(store: Store, reg: Registry) -> list[str]:
    from operator_agent.planning import next_plan

    due = store.db.execute(
        "SELECT COUNT(*) AS n, MIN(next_due) AS first FROM cases WHERE run=? AND next_due IS NOT NULL",
        (store.run,),
    ).fetchone()
    found = [f"{due['n']} cases have a next step, the first on {due['first'][:10]}"] if due["n"] else []
    plans = [(j.id, at) for j in reg.jobs.values() if (at := next_plan(store, j))]
    return found + [f"the next {job} plan on {at[:10]}" for job, at in plans]


def _stages(store: Store, reg: Registry) -> list[str]:
    rows = store.db.execute(
        "SELECT job, COALESCE(end_state, stage) AS s, COUNT(*) AS n FROM cases WHERE run=?"
        " GROUP BY job, s ORDER BY job, n DESC",
        (store.run,),
    )
    return [f"{r['n']} {r['s'].replace('_', ' ')}" for r in rows]


def brief(store: Store, reg: Registry, since: str, until: str) -> str:
    """The parts a job's entry asks for, between what was done and what comes next."""
    asked = {p for j in reg.jobs.values() for p in j.brief}
    parts = {
        "Done": _done(store, reg, since, until),
        "Cases": _stages(store, reg) if "cases_by_stage" in asked else [],
        "Waiting for you": waiting_for_owner(store) if "waiting_for_owner" in asked else [],
        "At risk": _risks(store, reg, since, until) if "at_risk" in asked else [],
        "Next": _next(store, reg),
    }
    if "cases_by_stage" not in asked:
        del parts["Cases"]
    return "\n".join(f"{name}: {'; '.join(lines) or 'nothing'}." for name, lines in parts.items())


def next_brief(store: Store) -> str | None:
    """The end of the day the next brief is about."""
    last = store.logged("brief")
    at = last[-1]["until"] if last else started(store)
    return at and (datetime.fromisoformat(at[:10]) + timedelta(days=1)).isoformat()


def daily(store: Store, reg: Registry):
    """One brief when a day has ended. After a gap, one brief covers every day since the last."""
    end = next_brief(store)
    if end is None or end > store.now():
        return
    last = store.logged("brief")
    since, until = last[-1]["until"] if last else started(store), store.now()[:10] + "T00:00:00"
    with store.tx():
        text = brief(store, reg, since, until)
        day = (datetime.fromisoformat(until) - timedelta(days=1)).date().isoformat()
        store.log("brief", {"day": day, "since": since, "until": until, "text": text})
        notify(store, reg, f"brief {day}", f"Brief for {day}\n{text}")
