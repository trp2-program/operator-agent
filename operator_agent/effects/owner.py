"""What the owner decides: approvals, opt-outs, unknown sends and the kill switch. No model is involved."""

import json

from operator_agent.agents.checks import offered, same_offer
from operator_agent.core import memory, vocab
from operator_agent.core.store import OPEN, Store, digest
from operator_agent.effects.gate import later, stale
from operator_agent.effects.request import EffectRefused, ask_owner, notify, record_result, request_effect
from operator_agent.registry.loader import Registry

KILL = "kill"


class NotOpen(Exception):
    pass


def kill(store: Store):
    store.set_switch(KILL, "on")


def resume(store: Store):
    store.set_switch(KILL, "off")


def void(store: Store, item, reason: str):
    """Sends an item back to be redrafted, and wakes its case."""
    with store.tx():
        store.move(item["key"], "draft", reason=reason)
        for a in store.approvals(item["key"]):
            if a["decision"] in (None, "approved"):
                store.mark_approval(a["id"], decision="void", decided_at=store.now(), note=reason)
        store.log("item.void", {"key": item["key"], "case": item["case_id"], "reason": reason})
        n = len(store.logged("item.void"))
        body = {"decision": "void", "key": item["key"], "case": item["case_id"], "note": reason}
        store.record_event(f"void:{item['key']}:{n}", "owner.decision", body)


def correct(store: Store, company: str, fact: str, text: str) -> int:
    """Files the owner's word on a fact, and sends back what was written on the old one and isn't out yet."""
    with store.tx():
        memory.correct(store, company, fact, text)
        rows = store.db.execute(
            "SELECT id FROM cases WHERE run=? AND subject=? AND end_state IS NULL", (store.run, company)
        )
        n = 0
        for case in [r["id"] for r in rows.fetchall()]:
            memory.unsay(store, case, fact)
            for item in store.items("waiting", "ready", case_id=case):
                payload = json.loads(item["payload"])
                if payload["params"].keys() & {"text", "brief"} and payload.get("about", {}).get("event"):
                    void(store, item, f"the owner corrected a fact: {fact}")
                    n += 1
    return n


def _open(store: Store, approval_id: int):
    a = store.approval(approval_id)
    item = store.item(a["key"]) if a else None
    if a is None or a["decision"] is not None or item["status"] != "waiting":
        raise NotOpen(f"approval {approval_id} is not waiting for an answer")
    return a, item


def _decided(store: Store, a, item, decision: str, note: str | None):
    body = {"decision": decision, "key": item["key"], "case": item["case_id"], "note": note}
    store.record_event(f"approval:{a['id']}", "owner.decision", body)
    store.log("approval.decided", {**body, "approval": a["id"]})


def approve(store: Store, reg: Registry, approval_id: int, *, text: str | None = None) -> str:
    """Returns 'approved', or 'void' when a price, rule or claim changed after the item was written."""
    with store.tx():
        a, item = _open(store, approval_id)
        if stale(item["versions"], reg):
            void(store, item, "a price, rule or claim changed while it waited")
            return "void"
        hashed = item["payload_hash"]
        if text is not None:
            payload = json.loads(item["payload"])
            before = payload["params"]["text"]
            offer = payload.get("about", {}).get("offers")
            if offer and not same_offer(offer, before, text):
                raise NotOpen(
                    f"the offer has to stay '{offered(offer)}', and no other price may stand beside it;"
                    " to change it, change the product entry"
                )
            payload["request"]["text"] = payload["request"]["text"].replace(before, text, 1)
            payload["params"]["text"] = text
            hashed = digest(payload)
            store.db.execute(
                "UPDATE outbox SET payload=?, payload_hash=? WHERE key=?",
                (json.dumps(payload), hashed, item["key"]),
            )
            store.log("owner.edited", {"key": item["key"], "before": before, "after": text})
        store.mark_approval(a["id"], decision="approved", decided_at=store.now(), payload_hash=hashed)
        store.move(item["key"], "ready")
        if stage := reg.effects[item["effect"]].approves:
            store.add_evidence(item["case_id"], f"yes:{stage}:owner", f"approval:{a['id']}")
        _decided(store, a, item, "edited" if text is not None else "approved", None)
    return "approved"


def reject(store: Store, approval_id: int, note: str):
    """The first refusal of a message sends it back to be written again with the note; the second ends it."""
    with store.tx():
        a, item = _open(store, approval_id)
        before = any(x["decision"] == "rejected" for x in store.approvals(item["key"]))
        again = item["contact"] and json.loads(item["payload"]).get("about", {}).get("event") and not before
        store.mark_approval(a["id"], decision="rejected", decided_at=store.now(), note=note)
        store.move(item["key"], "draft" if again else "cancelled", reason=f"rejected by the owner: {note}")
        _decided(store, a, item, "rejected", note)


def remind(store: Store, reg: Registry):
    """One reminder per approval. Silence never becomes a yes."""
    for a in store.approvals(open_only=True):
        if a["reminded_at"] is None and store.now() >= later(a["asked_at"], hours=vocab.REMIND_AFTER_HOURS):
            with store.tx():
                store.mark_approval(a["id"], reminded_at=store.now())
                notify(
                    store,
                    reg,
                    f"approval {a['id']} reminder",
                    f"Approval {a['id']} is still waiting for you.",
                )
                _say_it_waits(store, reg, a)


def _say_it_waits(store: Store, reg: Registry, approval):
    """Tells whoever wrote to us that we are checking, in the owner's fixed words."""
    item = store.item(approval["key"])
    event = json.loads(item["payload"]).get("about", {}).get("event")
    asked = store.event(event) if event else None
    if not reg.owner.waiting or not asked or asked["kind"] != "message.in":
        return
    if vocab.SILENT & set(json.loads(approval["flags"])):
        return
    person = json.loads(asked["body"])["person"]
    params = {"person": person, "answered": asked["source_id"], "text": reg.owner.waiting}
    try:
        request_effect(
            store,
            reg,
            "say-it-waits",
            params,
            case_id=item["case_id"],
            actor="engine",
            about={"waits": True},
        )
    except EffectRefused as why:
        store.log("wait.not_told", {"approval": approval["id"], "why": str(why)})


def settle(store: Store, reg: Registry, key: str, was_sent: bool):
    """The owner says what became of a send nobody could confirm, and its case goes on from there."""
    item = store.find(key)
    if item is None or item["status"] != "unknown":
        raise NotOpen(f"nothing with the key {key} waits for your answer")
    if was_sent:
        said = {"id": f"owner:{item['key'][:12]}"}
        record_result(store, reg.effects[item["effect"]], item, "ok", said, "the owner says it went out")
    else:
        store.move(item["key"], "ready", reason="the owner says it never went out", due_at=None)


def try_again(store: Store, event_id: int):
    """Once its cause is gone, what was set aside gets its tries again."""
    event = store.event(event_id)
    if event is None or event["run"] != store.run or event["status"] != "parked":
        raise NotOpen(f"no event {event_id} was set aside")
    store.reopen_event(event_id)


def stop_contact(store: Store, person: str, status: str, source: str, also: tuple[str, ...] = ()):
    """An opt-out, and anyone they asked us to leave out. Whatever was waiting for them is cancelled."""
    with store.tx():
        for pid, contact in [(person, status), *((p, "excluded") for p in also)]:
            store.set_contact(pid, contact)
            store.log("contact.stopped", {"person": pid, "status": contact, "source": source})
            for item in store.items(*(s for s in OPEN if s != "unknown")):
                if item["person"] == pid and item["contact"]:
                    store.move(item["key"], "cancelled", reason=f"{pid} is {contact.replace('_', ' ')}")
                    for a in store.approvals(item["key"], open_only=True):
                        store.mark_approval(a["id"], decision="void", decided_at=store.now())


__all__ = [
    "ask_owner",
    "approve",
    "kill",
    "notify",
    "reject",
    "remind",
    "resume",
    "settle",
    "stop_contact",
    "void",
]
