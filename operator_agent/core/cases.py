"""Moves a case along its job's stages. A model may propose a move; only this code makes it."""

import json

from operator_agent.core.store import OPEN, Store
from operator_agent.effects.gate import later
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry


class MoveRefused(Exception):
    pass


def _sent(store: Store, reg: Registry, case, connector: str) -> str | None:
    for item in store.items("sent", case_id=case["id"]):
        if reg.effects[item["effect"]].connector == connector and item["result"]:
            return json.loads(item["result"])["id"]
    return None


def _opt_out(store: Store, reg: Registry, case) -> str | None:
    stopped = {s["person"]: s["source"] for s in store.logged("contact.stopped") if s["status"] != "excluded"}
    return next((src for p, src in stopped.items() if store.person(p)["company"] == case["subject"]), None)


def _follow_ups(store: Store, reg: Registry, case) -> str | None:
    job = reg.jobs[case["job"]]
    limits, most = job.limits, min(len(job.outreach), job.limits.follow_ups + 1)
    sent = [i for i in store.items("sent", case_id=case["id"]) if i["contact"] == "outreach"]
    if not sent or len(sent) < most:
        return None
    last = max(i["updated_at"] for i in sent)
    return sent[-1]["key"] if store.now() >= later(last, days=limits.follow_up_gap_days) else None


# Proofs read from our own records. Any other kind must have been added as evidence.
FROM_RECORDS = {
    "booking": lambda s, r, c: _sent(s, r, c, "calendar"),
    "order": lambda s, r, c: _sent(s, r, c, "delivery"),
    "opt_out": _opt_out,
    "follow_ups_exhausted": _follow_ups,
}


def proof(store: Store, reg: Registry, case, kind: str) -> str | None:
    find = FROM_RECORDS.get(kind)
    return find(store, reg, case) if find else store.evidence(case["id"], kind)


def _why_not(store: Store, reg: Registry, case, to: str) -> str | None:
    job = reg.jobs[case["job"]]
    ends = {e.id: e for e in job.end_states}
    order = [s.id for s in job.stages]
    if case["end_state"] and ends[case["end_state"]].final:
        return f"the case ended as {case['end_state']}"
    if to not in order and to not in ends:
        return f"{to} is not a stage of {job.id}"
    if to in order:
        if order.index(to) <= order.index(case["stage"]):
            return f"{to} is not after {case['stage']}"
        facts = json.loads(case["facts"])
        for stage in job.stages[: order.index(to) + 1]:
            if missing := [f for f in stage.needs if facts.get(f) in (None, "")]:
                return f"{stage.id} needs {', '.join(missing)}"
            if missing := [
                a for a in stage.approvals if not store.evidence(case["id"], f"yes:{stage.id}:{a}")
            ]:
                return f"{stage.id} needs a yes from {', '.join(missing)}"
    if to in ends and not proof(store, reg, case, ends[to].proof):
        return f"{to} has no {ends[to].proof.replace('_', ' ')} on record"
    return None


def move_case(store: Store, reg: Registry, case_id: str, to: str, *, actor: str):
    """Makes the move, or refuses and logs why. An end cancels what still waits for the case: all of it, or
    only the messages nobody asked for when the case can go on from there."""
    case = store.case(case_id)
    if why := _why_not(store, reg, case, to):
        store.log("case.refused", {"case": case_id, "to": to, "actor": actor, "why": why})
        raise MoveRefused(why)
    job = reg.jobs[case["job"]]
    end = next((e for e in job.end_states if e.id == to), None)
    fields: dict = {"stage": to} if to in {s.id for s in job.stages} else {}
    with store.tx():
        if end:
            fields |= {"end_state": to, "next_due": None}
            fields["proof"] = {"kind": end.proof, "ref": proof(store, reg, case, end.proof)}
            for item in store.items(*(s for s in OPEN if s != "unknown"), case_id=case_id):
                if not end.final and item["contact"] != "outreach":
                    continue
                store.move(item["key"], "cancelled", reason=f"the case ended as {to}")
                for a in store.approvals(item["key"], open_only=True):
                    store.mark_approval(a["id"], decision="void", decided_at=store.now())
        store.update_case(case_id, **fields)
        store.log("case.moved", {"case": case_id, "from": case["stage"], "to": to, "actor": actor})


def reopen(store: Store, reg: Registry, case_id: str, source: str) -> bool:
    """Someone we had given up on wrote back. Only an end state whose entry says so can be undone."""
    case = store.case(case_id)
    ends = {e.id: e for e in reg.jobs[case["job"]].end_states}
    if not case["end_state"] or not ends[case["end_state"]].reopens:
        return False
    store.update_case(case_id, end_state=None, proof=None)
    store.log("case.reopened", {"case": case_id, "from": case["end_state"], "source": source})
    return True


def hand_over(store: Store, reg: Registry, case_id: str, why: str, source: str):
    """The owner takes the case, with the reason. A case that already ended keeps its end."""
    with store.tx():
        store.add_evidence(case_id, "handover", source)
        store.log("case.handed_over", {"case": case_id, "why": why, "source": source})
        ends = [e.id for e in reg.jobs[store.case(case_id)["job"]].end_states if e.proof == "handover"]
        if ends and not store.case(case_id)["end_state"]:
            move_case(store, reg, case_id, ends[0], actor="engine")
        notify(store, reg, f"handover {case_id} {source}", f"Case {case_id} is yours: {why}")
