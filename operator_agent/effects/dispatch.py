"""Sends ready items through their connector and publishes each result as an event."""

import json

from operator_agent.connectors.base import CallFailed, CallUnknown, Connector
from operator_agent.core.store import Store
from operator_agent.registry.loader import Registry

KILL = "kill"
MAX_ATTEMPTS = 3
NO_ANSWER = (CallUnknown, TimeoutError, OSError)


def killed(store: Store) -> bool:
    return store.switch(KILL) == "on"


def _claim(store: Store, item, reason: str | None = None) -> bool:
    """Reading the switch and claiming the item in one transaction leaves no gap for the kill command."""
    with store.tx():
        if killed(store):
            return False
        if item["status"] == "unknown":
            store.move(item["key"], "ready")
        store.move(item["key"], "sending", reason=reason)
        return True


async def _call(entry, conn: Connector, item) -> tuple[str, dict | None, str | None]:
    try:
        request = json.loads(item["payload"])["request"]
        return "ok", await conn.call(entry.operation, request, item["key"]), None
    except CallFailed as e:
        return "failed", None, f"refused: {e}"
    except NO_ANSWER as e:
        return "unknown", None, f"no clear answer: {e}"


async def _read_back(entry, conn: Connector, item) -> dict | None:
    if not entry.confirm:
        return None
    try:
        return await conn.read(entry.confirm, item["key"])
    except NO_ANSWER:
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
        conn = connectors[entry.connector]
        found = await _read_back(entry, conn, item)
        if found:
            done.append((item["key"], _record(store, entry, item, "ok", found, "found by reading back")))
            continue
        safe = conn.operations[entry.operation].takes_key and item["attempts"] < MAX_ATTEMPTS
        if safe and _claim(store, item, "resent with the same key"):
            done.append((item["key"], await _send(store, entry, conn, item)))
        elif item["status"] == "sending" and not killed(store):
            why = "left in sending, and not found by reading back"
            done.append((item["key"], _record(store, entry, item, "unknown", None, why)))
    return done


async def dispatch(store: Store, reg: Registry, connectors: dict[str, Connector]) -> list[tuple[str, str]]:
    done = []
    for item in store.items("ready"):
        entry = reg.effects[item["effect"]]
        if not _claim(store, item):
            break
        done.append((item["key"], await _send(store, entry, connectors[entry.connector], item)))
    return done
