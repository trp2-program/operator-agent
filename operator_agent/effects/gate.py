"""The last check before an item goes out, against the records as they are now."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from operator_agent.core import memory, vocab
from operator_agent.core.store import Store
from operator_agent.effects.guard import doubts, shown
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Effect

FULL = "every place for an order is taken"


@dataclass(frozen=True)
class Verdict:
    to: str
    reason: str
    flag: str | None = None
    until: str | None = None


def later(at: str, **delta) -> str:
    return (datetime.fromisoformat(at) + timedelta(**delta)).isoformat()


def stale(versions: str, reg: Registry) -> list[str]:
    old = json.loads(versions)
    return [v for v in vocab.CONTENT_VERSIONS if old.get(v) != reg.versions[v]]


def _approved(store: Store, item) -> list:
    return [
        a
        for a in store.approvals(item["key"])
        if a["decision"] == "approved" and a["payload_hash"] == item["payload_hash"]
    ]


def _contact(store: Store, reg: Registry, item) -> Verdict | None:
    person = store.person(item["person"])
    if person["contact"] != "contactable":
        return Verdict("cancelled", f"{person['id']} is {person['contact'].replace('_', ' ')}")
    colleague = store.opted_out_colleague(person)
    seen = {f for a in _approved(store, item) for f in json.loads(a["flags"])}
    if colleague and "colleague_opted_out" not in seen:
        return Verdict("waiting", f"{colleague} at the same company opted out", flag="colleague_opted_out")
    if store.set_aside(person["id"]) and "message_set_aside" not in seen:
        why = f"I never read a message from {person['id']}, and it may ask us to stop"
        return Verdict("waiting", why, flag="message_set_aside")
    if item["contact"] != "outreach":
        return None
    sent = [i for i in store.sent_to(person["id"]) if i["key"] != item["key"]]
    outreach = [i for i in sent if i["contact"] == "outreach"]
    if not outreach:
        return None
    case = store.case(item["case_id"]) if item["case_id"] else None
    job = reg.jobs.get(case["job"]) if case else None
    most = job.limits.follow_ups if job else vocab.FOLLOW_UPS_MAX
    gap = job.limits.follow_up_gap_days if job else vocab.FOLLOW_UP_GAP_DAYS_MIN
    if len(outreach) > most:
        return Verdict("cancelled", f"already sent {most} follow-ups")
    until = later(max(i["updated_at"] for i in sent), days=gap)
    if store.now() < until:
        return Verdict("hold", f"less than {gap} days since the last message", until=until)
    return None


def _yes(store: Store, reg: Registry, item, stage_id: str) -> Verdict | None:
    job = reg.jobs[store.case(item["case_id"])["job"]]
    stage = next(s for s in job.stages if s.id == stage_id)
    missing = [a for a in stage.approvals if not store.evidence(item["case_id"], f"yes:{stage_id}:{a}")]
    if missing:
        return Verdict("cancelled", f"no clear yes from the {' or the '.join(missing).replace('_', ' ')}")
    return None


def _as_agreed(store: Store, entry: Effect, item) -> Verdict | None:
    """The last look at the terms, whatever the entry calls them: only what the customer said yes to."""
    terms = {name: path.removeprefix("deal.") for name, path in entry.derived.items() if path[:5] == "deal."}
    if not terms:
        return None
    holds, deal = json.loads(item["payload"])["derived"], memory.agreed(store, item["case_id"]) or {}
    if any(holds[name] != deal.get(term) for name, term in terms.items()):
        return Verdict("cancelled", "this is not what the customer agreed to")
    return None


def _new_doubts(store: Store, item) -> Verdict | None:
    """Something to look at that the owner hadn't seen when they approved."""
    about = json.loads(item["payload"]).get("about", {})
    seen = shown(store, {a["id"] for a in _approved(store, item)})
    for d in doubts(store, item["case_id"], about):
        if d.mark not in seen:
            return Verdict("waiting", f"since the approval, {d}", flag=d.flag)
    return None


def _still_asking(store: Store, reg: Registry, item, action: str) -> bool:
    """An interview that isn't finished, or was set aside, isn't an empty one. What it is about waits."""
    case = store.case(item["case_id"]) if item["case_id"] else None
    job = reg.jobs.get(case["job"]) if case else None
    if job is None or action not in {t.action for t in job.interview}:
        return False
    asked = store.event_from(f"interview:{job.id}")
    return asked is not None and asked["status"] != "done"


def _room(store: Store, reg: Registry, item) -> Verdict | None:
    """One order more than the product can take waits for its turn."""
    product, running = store.case(item["case_id"])["product"], 0
    for other in store.items("sending", "sent", "unknown"):
        if other["effect"] == item["effect"] and other["key"] != item["key"]:
            same = store.case(other["case_id"])["product"] == product
            running += same and not store.order_ended(other["key"])
    if running >= reg.known[product].capacity:
        return Verdict("hold", FULL, until=later(store.now(), days=1))
    return None


def gate(store: Store, reg: Registry, item) -> Verdict | None:
    """None means it may go."""
    entry = reg.effects[item["effect"]]
    if entry.action in vocab.GRANTS:
        return None
    if item["person"] and item["contact"] and (v := _contact(store, reg, item)):
        return v
    if changed := stale(item["versions"], reg):
        return Verdict("draft", f"{', '.join(changed)} changed after it was written")
    if item["tier"] == "wait" and not _approved(store, item):
        return Verdict("draft", "it is not the text that was approved")
    if entry.approves and (v := _yes(store, reg, item, entry.approves)):
        return v
    if _still_asking(store, reg, item, entry.action):
        return Verdict(
            "hold", "the owner's people haven't all answered yet", until=later(store.now(), hours=1)
        )
    if v := _as_agreed(store, entry, item):
        return v
    if entry.approves and (v := _new_doubts(store, item)):
        return v
    return _room(store, reg, item) if entry.action == "place_order" else None
