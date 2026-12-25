"""Turns an agent's request for an effect into an outbox item, or refuses it. Nothing here calls out."""

import json
import re
import sqlite3

from operator_agent.core import memory, vocab
from operator_agent.core.plain import plain
from operator_agent.core.policy import tier_for
from operator_agent.core.rules import found_rules
from operator_agent.core.store import Store, business_key
from operator_agent.effects.gate import later
from operator_agent.effects.guard import doubts, remarks, show
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Effect

DRAFTS = "drafts_only"
SLOT = re.compile(r"\{([^{}]+)\}")
COUNTED = ("draft", "waiting", "ready", "sending", "sent", "unknown")
STATUS = {"act": "ready", "act_and_tell": "ready", "wait": "waiting", "never": "cancelled"}


class EffectRefused(Exception):
    pass


def lookup(path: str, records: dict[str, dict]):
    """Walks a fixed path such as product.offer.price_cents through our own records."""
    value = records
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    if value is None or isinstance(value, dict | list):
        raise EffectRefused(f"{path} is unknown")
    return value


def _check_params(entry: Effect, params: dict):
    if extra := params.keys() - entry.params.keys():
        if derived := sorted(extra & entry.derived.keys()):
            raise EffectRefused(f"only code fills {', '.join(derived)}")
        raise EffectRefused(f"unknown parameter {', '.join(sorted(extra))}")
    for name, spec in entry.params.items():
        value = params.get(name)
        kind = int if spec.type == "integer" else str
        if type(value) is not kind or value == "":
            raise EffectRefused(f"parameter {name} must be a {spec.type}")


def _records(store: Store, reg: Registry, case, person) -> dict[str, dict]:
    product = reg.products.get(case["product"]) if case else None
    return {
        "case": {**dict(case), "facts": json.loads(case["facts"])} if case else {},
        "product": product.model_dump() if product else {},
        "deal": (memory.agreed(store, case["id"]) if case else None) or (product.deal() if product else {}),
        "person": dict(person) if person else {},
        "company": dict(store.company(case["subject"]) or {}) if case else {},
        "owner": reg.owner.model_dump(),
    }


def _build(store: Store, reg: Registry, effect_id: str, params: dict, case_id: str | None):
    entry = reg.effects.get(effect_id)
    if entry is None:
        raise EffectRefused(f"no effect {effect_id}")
    _check_params(entry, params)
    case = store.case(case_id) if case_id else None
    if case_id and case is None:
        raise EffectRefused(f"unknown case {case_id}")
    person = None
    if "person" in params:
        person = store.person(params["person"])
        if person is None or (case and person["company"] != case["subject"]):
            raise EffectRefused(f"{params['person']} is not a person in this case")
    records = _records(store, reg, case, person)
    derived = {name: lookup(path, records) for name, path in entry.derived.items()}
    job = reg.jobs.get(case["job"]) if case else None
    values = {"run": store.run, "job": job.id if job else "", "case": case_id or "", **derived, **params}
    key = business_key(store.run, entry.id, *(str(values[k]) for k in entry.key))
    values["key"] = key
    request = {k: SLOT.sub(lambda m: str(values[m.group(1)]), v) for k, v in entry.request.items()}
    if entry.limits.per_case and case_id and store.item(key) is None:
        used = [i for i in store.items(*COUNTED, case_id=case_id) if i["effect"] == entry.id]
        if len(used) >= entry.limits.per_case:
            raise EffectRefused(f"{entry.id} is limited to {entry.limits.per_case} per case")
    return entry, job, key, {"request": request, "params": params, "derived": derived}


def _flags(store: Store, entry: Effect, params: dict, flags: frozenset[str]) -> frozenset[str]:
    if entry.contact == "none":
        return flags
    if store.switch(DRAFTS) == "on":
        flags |= {DRAFTS}
    if store.opted_out_colleague(store.person(params["person"])):
        flags |= {"colleague_opted_out"}
    if store.set_aside(params["person"]):
        flags |= {"message_set_aside"}
    since = later(store.now(), days=-1)
    if sum(i["updated_at"] > since for i in store.sent_to(params["person"])) >= vocab.MESSAGES_A_DAY:
        flags |= {"many_messages_today"}
    return flags


def _asks_first(store: Store, reg: Registry, entry: Effect, case_id: str | None) -> list[str]:
    """The owner's rules that want to be asked before this action for a company like this one."""
    case = store.case(case_id) if case_id else None
    company = store.company(case["subject"]) if case else None
    if company is None:
        return []
    facts, rules = json.loads(company["facts"]), reg.active_rules().values()
    return [r.text for r in rules if r.asks_first and r.asks_first.holds_for(entry.action, facts)]


def request_effect(
    store: Store,
    reg: Registry,
    effect_id: str,
    params: dict,
    *,
    case_id: str | None,
    actor: str,
    flags: frozenset[str] = frozenset(),
    about: dict | None = None,
) -> sqlite3.Row:
    """Writes one outbox item, inside the caller's transaction. about: our own notes, never sent."""
    seen, params = {"effect": effect_id, "case": case_id, "actor": actor}, plain(params)
    try:
        with store.tx():
            entry, job, key, payload = _build(store, reg, effect_id, params, case_id)
            flags = _flags(store, entry, params, flags)
            payload["about"] = plain(dict(about or {}))
            if rules := found_rules(store, entry.action):
                flags |= {"unwritten_rule"}
                payload["about"]["rules"] = [f'{r["who"]} says: "{r["quote"]}"' for r in rules]
            if ours := _asks_first(store, reg, entry, case_id):
                flags |= {"rule_asks_first"}
                payload["about"]["asks_first"] = ours
            if entry.approves and case_id:
                flags |= {d.flag for d in doubts(store, case_id, payload["about"])}
            tier = tier_for(entry.action, entry.tier, job, flags)
            before = store.item(key)
            item = store.enqueue(
                key,
                entry.id,
                payload,
                tier=tier,
                versions=reg.versions,
                case_id=case_id,
                status=STATUS[tier],
                person=params.get("person"),
                contact=None if entry.contact == "none" else entry.contact,
                renew=bool(entry.approves),  # an order needs a new yes each time, so it may come up again
            )
            store.log("effect.requested", {**seen, "key": key, "tier": tier, "flags": sorted(flags)})
            fresh = (
                before is None
                or before["payload_hash"] != item["payload_hash"]
                or before["status"] in ("draft", "cancelled")
            )
            if item["status"] == "waiting" and fresh:
                ask_owner(store, reg, item, sorted(flags) or [entry.action])
            return item
    except EffectRefused as why:
        store.log("effect.refused", {**seen, "why": str(why)})
        raise


def notify(store: Store, reg: Registry, subject: str, text: str, person: str | None = None, people=()):
    """The same subject reaches the owner once. person, people: whose words it holds, so it can be erased."""
    params, about = {"subject": subject, "text": text}, {"person": person} if person else {}
    about |= {"people": sorted(people)} if people else {}
    request_effect(store, reg, "notify-owner", params, case_id=None, actor="engine", about=about)


def record_result(
    store: Store, entry: Effect, item, outcome: str, result: dict | None, reason: str | None, **fields
) -> str:
    """Moves an item to what became of it and publishes that, in one transaction."""
    status = {"ok": "sent", "failed": "failed", "unknown": "unknown"}[outcome]
    body = {"effect": entry.id, "key": item["key"], "case": item["case_id"], "outcome": outcome}
    with store.tx():
        store.move(item["key"], status, reason=reason, result=result, **fields)
        attempt = store.item(item["key"])["attempts"]
        source = f"effect:{item['key']}:{outcome}" + ("" if outcome == "unknown" else f":{attempt}")
        event = {**body, "event": getattr(entry.emits, outcome), "result": result}
        store.record_event(source, "effect.result", event)
        store.log("effect.done", {**body, "reason": reason})
    return status


def ask_owner(store: Store, reg: Registry, item, flags: list[str]) -> int:
    n = store.ask_approval(item, flags)
    why = ", ".join(f.replace("_", " ") for f in flags)
    text = f"{item['effect']} is waiting for your approval ({why})."
    params = json.loads(item["payload"])["params"]
    if "change" in params:
        text += f" {params['target'].replace('_', ' ')}: {params['change']} {params['why']}"
    about = json.loads(item["payload"]).get("about", {})
    text += f" {reach}" if (reach := about.get("reach")) else ""
    if unbacked := about.get("doubts"):
        text += f" Not backed by anything I know: {' '.join(unbacked)}"
    on_their_yes = reg.effects[item["effect"]].approves
    if look := doubts(store, item["case_id"], about) if on_their_yes else []:
        show(store, n, look)
        text += f" Look at this first. {' '.join(f'{d}.' for d in look)}"
    text += f" {also}" if (also := remarks(about) if on_their_yes else "") else ""
    if rules := about.get("rules"):
        text += f" {' '.join(rules)} Approve it only if that is met."
    if ours := about.get("asks_first"):
        text += f" Your rule asks for it: {' '.join(ours)}"
    whose = {d.who for d in look} | {about.get("person")} if on_their_yes else set()
    notify(store, reg, f"approval {n}", text, people=whose - {None})
    return n
