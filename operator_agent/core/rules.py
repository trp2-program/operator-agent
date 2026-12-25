"""Rules the owner's people told us. They add to the owner's written rules and only make us stricter."""

import sqlite3

from operator_agent.core.store import Store


def found_rules(store: Store, action: str | None = None) -> list[sqlite3.Row]:
    """They hold for the whole business, whichever job's interview brought them up."""
    rows = store.db.execute(
        "SELECT * FROM found_rules WHERE run=? AND status='active' ORDER BY id", (store.run,)
    ).fetchall()
    return [r for r in rows if action is None or r["action"] == action]


def keep_rule(
    store: Store,
    job: str,
    topic: str,
    action: str | None,
    rule: str,
    quote: str,
    who: str,
    *,
    told: str | None = None,
) -> bool:
    """False when the same words were already kept, whatever topic they came up under.

    told: what customers may hear of the quote. When two answers differ, never all of it."""
    known = next((r for r in found_rules(store) if r["quote"] == quote), None)
    if known:
        if known["told"] != told:
            told = next((t for t in (known["told"], told) if t and t != quote), None)
        both = (known["action"] or action, told, known["id"])
        store.db.execute("UPDATE found_rules SET action=?, told=? WHERE id=?", both)
        return False
    store.db.execute(
        "INSERT INTO found_rules (run, job, topic, action, rule, quote, who, told, at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (store.run, job, topic, action, rule, quote, who, told, store.now()),
    )
    store.log(
        "rule.found", {"job": job, "topic": topic, "rule": rule, "quote": quote, "who": who, "told": told}
    )
    return True


def drop_rule(store: Store, rule_id: int) -> bool:
    with store.tx():
        done = store.db.execute(
            "UPDATE found_rules SET status='dropped' WHERE run=? AND id=? AND status='active'",
            (store.run, rule_id),
        ).rowcount
        if done:
            store.log("rule.dropped", {"rule": rule_id, "by": "owner"})
    return bool(done)
