"""Sends ready items through their connector and publishes each result as an event."""

import json

from operator_agent.connectors.base import CallFailed, Connector
from operator_agent.core.store import Store
from operator_agent.effects.gate import Verdict, gate
from operator_agent.effects.owner import KILL, ask_owner, notify, void
from operator_agent.registry.loader import Registry

CLAIMABLE = ("ready", "sending", "unknown")
MAX_ATTEMPTS = 3


def killed(store: Store) -> bool:
    return store.switch(KILL) == "on"


def _apply(store: Store, reg: Registry, item, verdict: Verdict):
    if verdict.to == "hold":
        store.db.execute(
            "UPDATE outbox SET due_at=?, reason=? WHERE key=?", (verdict.until, verdict.reason, item["key"])
        )
    elif verdict.to == "draft":
        void(store, item, verdict.reason)
    else:
        store.move(item["key"], verdict.to, reason=verdict.reason)
        if verdict.to == "waiting":
            store.db.execute("UPDATE outbox SET tier='wait' WHERE key=?", (item["key"],))
            ask_owner(store, reg, item, [verdict.flag])
    store.log(
        "item.stopped", {"key": item["key"], "case": item["case_id"], "to": verdict.to, "why": verdict.reason}
    )


def _claim(store: Store, reg: Registry, key: str, reason: str | None = None) -> bool:
    """Reads the switch, rechecks and claims in one transaction, so nothing can change in between."""
    with store.tx():
        item = store.item(key)
        if killed(store) or item["status"] not in CLAIMABLE:
            return False
        if verdict := gate(store, reg, item):
            if item["status"] == "ready":
                _apply(store, reg, item, verdict)
            return False
        if item["status"] == "unknown":
            store.move(key, "ready")
        store.move(key, "sending", reason=reason)
        return True


def _connector(connectors: dict[str, Connector], entry) -> Connector:
    conn = connectors[entry.connector]
    return conn.at(entry.host) if entry.host else conn


def _dry_run(store: Store, reg: Registry, entry, item):
    """Everything but the call, for an effect whose eval cases haven't passed yet."""
    with store.tx():
        if killed(store) or store.item(item["key"])["status"] != "ready":
            return
        if verdict := gate(store, reg, item):
            _apply(store, reg, item, verdict)
            return
        store.move(item["key"], "cancelled", reason="a dry run: its eval cases haven't passed")
        request = json.loads(item["payload"])["request"]
        store.log("effect.dry_run", {"key": item["key"], "case": item["case_id"], "request": request})
        text = f"Dry run, nothing was sent: {entry.summary.lower()}. {entry.id} hasn't passed its cases yet."
        notify(store, reg, f"dry run {item['key'][:12]}", text)


async def _call(entry, conn: Connector, item) -> tuple[str, dict | None, str | None]:
    try:
        request = json.loads(item["payload"])["request"]
        return "ok", await conn.call(entry.operation, request, item["key"]), None
    except CallFailed as e:
        return "failed", None, f"refused: {e}"
    except Exception as e:  # an answer we can't read may still mean that it was done
        return "unknown", None, f"no clear answer: {type(e).__name__}: {e}"


async def _read_back(entry, conn: Connector, item) -> dict | None:
    if not entry.confirm:
        return None
    try:
        return await conn.read(entry.confirm, item["key"])
    except Exception:  # one service that breaks must not stop the work of the others
        return None


def _record(store: Store, entry, item, outcome: str, result: dict | None, reason: str | None) -> str:
    status = {"ok": "sent", "failed": "failed", "unknown": "unknown"}[outcome]
    body = {"effect": entry.id, "key": item["key"], "case": item["case_id"], "outcome": outcome}
    with store.tx():
        store.move(item["key"], status, reason=reason, result=result)
        attempt = store.item(item["key"])["attempts"]
        store.record_event(
            f"effect:{item['key']}:{outcome}:{attempt}",
            "effect.result",
            {**body, "event": getattr(entry.emits, outcome), "result": result},
        )
        store.log("effect.done", {**body, "reason": reason})
    return status


async def _send(store: Store, entry, conn: Connector, item) -> str:
    outcome, result, reason = await _call(entry, conn, item)
    if outcome == "unknown" and (found := await _read_back(entry, conn, item)):
        outcome, result, reason = "ok", found, "found by reading back"
    return _record(store, entry, item, outcome, result, reason)


async def recover(store: Store, reg: Registry, connectors: dict[str, Connector]) -> list[tuple[str, str]]:
    """Settles items a crash left in 'sending', and retries unknown ones where a key makes that safe."""
    done = []
    for item in store.items("sending", "unknown"):
        entry = reg.effects[item["effect"]]
        conn = _connector(connectors, entry)
        found = await _read_back(entry, conn, item)
        if found:
            done.append((item["key"], _record(store, entry, item, "ok", found, "found by reading back")))
            continue
        safe = conn.operations[entry.operation].takes_key and item["attempts"] < MAX_ATTEMPTS
        if safe and _claim(store, reg, item["key"], "resent with the same key"):
            done.append((item["key"], await _send(store, entry, conn, item)))
        elif not killed(store):
            if item["status"] == "sending":
                why = "left in sending, and not found by reading back"
                done.append((item["key"], _record(store, entry, item, "unknown", None, why)))
            text = f"I can't tell whether {entry.id} went out. It won't be sent again until you decide."
            notify(store, reg, f"unknown {item['key'][:12]}", text)
    return done


async def dispatch(
    store: Store, reg: Registry, connectors: dict[str, Connector], rehearsal: bool = False
) -> list[tuple[str, str]]:
    """rehearsal: an eval plays an effect for real in the sandbox before it has passed."""
    done = []
    for item in store.items("ready"):
        entry = reg.effects[item["effect"]]
        if item["due_at"] and item["due_at"] > store.now():
            continue
        if not (entry.passed or rehearsal):
            _dry_run(store, reg, entry, item)
            continue
        if not _claim(store, reg, item["key"]):
            continue
        done.append((item["key"], await _send(store, entry, _connector(connectors, entry), item)))
    return done
