"""What the owner's edits and missed forecasts change later on. Every change is advice the owner approved."""

import json
import re
from difflib import SequenceMatcher

from operator_agent.agents import checks
from operator_agent.core import memory
from operator_agent.core.store import Store
from operator_agent.effects.request import request_effect
from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Job

CHANGE = "adjust-playbook"
TARGETS = ("first_message", "follow_up", "reply")
WISHES = 5
WORDS_MAX = 20
OFF_LIMITS = re.compile(r"\b(?:rules?|prices?|approv\w*|permission\w*|opt\w*.?outs?)\b", re.I)
# Used when the lead proposes nothing. By what fell short: the messages it is about, and the advice.
DEFAULTS = {
    "replies": ("first_message", "Open with the fact closest to what we offer, and ask one short question."),
    "wins": ("reply", "Answer first, then ask for everything that is still missing in one short question."),
}


# the owner's edits and rejections
def _names(store: Store) -> set[str]:
    """Words that would tell one company about another."""
    rows = store.db.execute(
        "SELECT name FROM people WHERE run=?1 UNION SELECT name FROM companies WHERE run=?1", (store.run,)
    )
    return {w.lower() for r in rows for w in re.findall(r"\w+", r["name"]) if len(w) > 2}


def _tellable(text: str, names: set[str], price_words=()) -> bool:
    words = {w.lower() for w in re.findall(r"\w+", text)}
    money = checks.MONEY.search(text) or (price_words and checks.price_talk(text, price_words))
    return not (words & names or money or checks.ADDRESS.search(text) or "[erased" in text)


def _changes(before: str, after: str, names: set[str], price_words=()) -> list[str]:
    a, b, found = before.split(), after.split(), []
    for op, i, j, k, n in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        old, new = " ".join(a[i:j]), " ".join(b[k:n])
        # a promise is made once, to one person, and is tracked as one
        if op == "equal" or not _tellable(f"{old} {new}", names, price_words) or memory.promises(new):
            continue
        if max(j - i, n - k) > WORDS_MAX:
            found.append(f"rewrote most of it, in {len(b)} words instead of {len(a)}")
        elif op == "replace":
            found.append(f'wrote "{new}" instead of "{old}"')
        else:
            found.append(f'left out "{old}"' if op == "delete" else f'added "{new}"')
    return found


def kind_of(item) -> str:
    """Messages of one kind: one template, or one effect."""
    template = json.loads(item["payload"]).get("about", {}).get("template")
    return template.split("@")[0] if template else item["effect"]


def wishes(store: Store, kind: str, price_words=()) -> list[str]:
    """What the owner changed or refused in earlier messages of this kind, without whom it was about."""
    names, found = _names(store), []
    for e in store.logged("owner.edited"):
        if kind_of(store.item(e["key"])) == kind:
            found += [f"The owner {c}." for c in _changes(e["before"], e["after"], names, price_words)]
    for d in store.logged("approval.decided"):
        if d["decision"] == "rejected" and d["note"] and kind_of(store.item(d["key"])) == kind:
            if _tellable(d["note"], names, price_words):
                found.append(f"The owner refused one: {d['note']}")
    return list(dict.fromkeys(found))[-WISHES:]


# changes after a missed forecast
def missed(forecast) -> str | None:
    """What fell short, or None. A better week than expected needs no change."""
    if forecast is None or forecast["scored_at"] is None:
        return None
    if forecast["actual_replies"] < forecast["expected_replies"]:
        return "replies"
    return "wins" if forecast["actual_wins"] < forecast["expected_wins"] else None


def proposed(store: Store, forecast_id: int) -> bool:
    rows = store.db.execute("SELECT payload FROM outbox WHERE run=? AND effect=?", (store.run, CHANGE))
    return any(json.loads(r["payload"])["params"]["missed"] == str(forecast_id) for r in rows)


def refuse(target: str, change: str, price_words: list[str]) -> str | None:
    if target not in TARGETS:
        return f"target is one of {', '.join(TARGETS)}"
    m = OFF_LIMITS.search(change)
    if said := m.group(0) if m else checks.price_talk(change, price_words):
        return f"a change can't touch rules, prices or approvals, and it says '{said}'"
    if len(change.split()) > 40:
        return "a change is one short instruction, at most 40 words"
    return "; ".join(checks.problems(change, {})) or None


def reach(job: Job, target: str) -> str:
    """What approving a change does. Its wording is free, so this is said every time and not judged."""
    limits = job.limits
    return (
        f"It reaches only the words of a {target.replace('_', ' ')}. How many go out, when and to whom stays"
        f" as it is: at most {limits.follow_ups} follow-ups, at least {limits.follow_up_gap_days} days apart."
    )


def propose(store: Store, reg: Registry, job: str, forecast, target: str, change: str, why: str, by: str):
    params = {"job": job, "target": target, "change": change, "why": why, "missed": str(forecast["id"])}
    about = {"reach": reach(reg.jobs[job], target)}
    request_effect(store, reg, CHANGE, params, case_id=None, actor=by, about=about)


def active(store: Store, job: str) -> list[dict]:
    """Changes the owner approved and hasn't dropped, oldest first."""
    dropped = {d["change"] for d in store.logged("change.dropped")}
    made = [i for i in store.items("sent") if i["effect"] == CHANGE and i["id"] not in dropped]
    changes = [{"id": i["id"], **json.loads(i["payload"])["params"]} for i in made]
    return [c for c in changes if c["job"] == job]


def use(store: Store, job: str, plan: int):
    """Ties a plan to the changes its campaign works with, and each change to the miss behind it."""
    for c in active(store, job):
        body = {"plan": plan, "change": c["id"], "missed_forecast": int(c["missed"])}
        store.log("change.used", {**body, "target": c["target"], "text": c["change"]})


def advice(store: Store, case, target: str) -> list[dict]:
    """A case follows the changes its campaign started with. One that no plan opened follows all of them."""
    opened = store.event_from(f"new:{case['id']}")
    plan = json.loads(opened["body"]).get("plan") if opened else None
    changes = [c for c in active(store, case["job"]) if c["target"] == target]
    if plan is None:
        return changes
    used = {u["change"] for u in store.logged("change.used") if u["plan"] == plan}
    return [c for c in changes if c["id"] in used]


def drop(store: Store, change_id: int) -> bool:
    if not any(i["id"] == change_id and i["effect"] == CHANGE for i in store.items("sent")):
        return False
    store.log("change.dropped", {"change": change_id, "by": "owner"})
    return True
