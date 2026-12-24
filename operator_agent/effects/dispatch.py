"""Sends ready items through their connector and publishes each result as an event."""

import json
import sqlite3

from operator_agent.connectors.base import CallFailed, Connector
from operator_agent.core import vocab
from operator_agent.core.store import LeaseLost, Store
from operator_agent.effects.gate import Verdict, gate, later
from operator_agent.effects.owner import KILL, ask_owner, notify, void
from operator_agent.effects.request import record_result
from operator_agent.registry.loader import Registry

CLAIMABLE = ("ready", "sending", "unknown")
RETRY_MINUTES = (0, 1, 5, 15, 30, 60)
TELL_AFTER = 3
# Services forget keys after a while, so without a way to look a send up we trust one for a day.
KEY_HOURS = 24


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


def _claim(store: Store, reg: Registry, key: str, reason: str | None = None, absent: bool = False) -> bool:
    """Reads the switch, rechecks and claims in one transaction, so nothing can change in between.

    absent: the service says it never got this send, so it is judged like one that was never tried.
    """
    with store.tx():
        item = store.item(key)
        if killed(store) or item["status"] not in CLAIMABLE:
            return False
        if verdict := gate(store, reg, item):
            if absent:
                if item["status"] == "sending":
                    store.move(key, "unknown")
                store.move(key, "ready", due_at=None)
                item = store.item(key)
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


async def _read_back(entry, conn: Connector, item) -> tuple[bool, dict | None]:
    """Whether the service answered at all, and what it holds under this key."""
    if not entry.confirm:
        return False, None
    try:
        return True, await conn.read(entry.confirm, item["key"])
    except Exception:  # one service that breaks must not stop the work of the others
        return False, None


def _next_try(store: Store, attempts: int) -> str:
    return later(store.now(), minutes=RETRY_MINUTES[min(max(attempts, 1), len(RETRY_MINUTES)) - 1])


async def _send(store: Store, entry, conn: Connector, item) -> str:
    outcome, result, reason = await _call(entry, conn, item)
    if outcome == "unknown" and (found := (await _read_back(entry, conn, item))[1]):
        outcome, result, reason = "ok", found, "found by reading back"
    due = {"due_at": _next_try(store, item["attempts"] + 1)} if outcome == "unknown" else {}
    return record_result(store, entry, item, outcome, result, reason, **due)


def _keep_trying(store: Store, reg: Registry, entry, item):
    """An outage is waited out, however long it takes, and the owner hears of it once a day."""
    due = _next_try(store, item["attempts"])
    store.db.execute("UPDATE outbox SET due_at=? WHERE key=?", (due, item["key"]))
    if item["attempts"] >= TELL_AFTER and entry.action not in vocab.GRANTS:
        text = (
            f"I get no clear answer from the {entry.connector} service, so what I send there waits. I keep"
            f" trying, and nothing goes out twice. One of them is {entry.id} for {item['case_id']}."
        )
        notify(store, reg, f"no answer {entry.connector} {store.now()[:10]}", text)


def _owner_decides(store: Store, reg: Registry, entry, item):
    store.db.execute("UPDATE outbox SET due_at=NULL WHERE key=?", (item["key"],))
    if entry.action not in vocab.GRANTS:
        short = item["key"][:12]
        text = (
            f"I can't tell whether {entry.id} went out for {item['case_id']}. It won't be sent again until"
            f" you decide: operator-agent settle {short} sent, or the same with not-sent."
        )
        notify(store, reg, f"unknown {short}", text)


async def _each(store: Store, reg: Registry, items: list, work) -> list[tuple[str, str]]:
    """An item that breaks stays where it is, the owner hears of it once, and the others go on."""
    done = []
    for item in items:
        try:
            if status := await work(item):
                done.append((item["key"], status))
        except (LeaseLost, sqlite3.Error):
            raise
        except Exception as e:
            why = f"{type(e).__name__}: {e}"
            store.log("item.broken", {"key": item["key"], "case": item["case_id"], "why": why})
            if reg.effects[item["effect"]].action not in vocab.GRANTS:
                text = f"I can't handle {item['effect']} for {item['case_id']} and keep trying: {why}"
                notify(store, reg, f"broken {item['key'][:12]}", text)
    return done


async def recover(store: Store, reg: Registry, connectors: dict[str, Connector]) -> list[tuple[str, str]]:
    """Finds out what became of every open send, and repeats one only where that can't make two."""

    async def one(item) -> str | None:
        if item["due_at"] and item["due_at"] > store.now():
            return None
        entry, key = reg.effects[item["effect"]], item["key"]
        conn = _connector(connectors, entry)
        answered, found = await _read_back(entry, conn, item)
        if found:
            return record_result(store, entry, item, "ok", found, "found by reading back")
        if killed(store):
            return None
        takes_key = conn.operations[entry.operation].takes_key
        trusted = answered or store.now() < later(item["tried_at"], hours=KEY_HOURS)
        if takes_key and trusted and _claim(store, reg, key, "resent with the same key", absent=answered):
            await _send(store, entry, conn, item)
        item = store.item(key)
        if item["status"] == "sending":
            why = "left in sending, and not found by reading back"
            record_result(store, entry, item, "unknown", None, why)
        elif item["status"] != "unknown":
            return item["status"]
        if takes_key and (trusted or entry.confirm):
            _keep_trying(store, reg, entry, store.item(key))
        else:
            _owner_decides(store, reg, entry, item)
        return "unknown"

    return await _each(store, reg, store.items("sending", "unknown"), one)


async def dispatch(
    store: Store, reg: Registry, connectors: dict[str, Connector], rehearsal: bool = False
) -> list[tuple[str, str]]:
    """rehearsal: an eval plays an effect for real in the sandbox before it has passed."""

    async def one(item) -> str | None:
        entry = reg.effects[item["effect"]]
        if item["due_at"] and item["due_at"] > store.now():
            return None
        if not (entry.passed or rehearsal):
            return _dry_run(store, reg, entry, item)
        conn = _connector(connectors, entry)
        return await _send(store, entry, conn, item) if _claim(store, reg, item["key"]) else None

    return await _each(store, reg, store.items("ready"), one)
