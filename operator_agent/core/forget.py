"""Erases one person's content from every record. Only a do-not-contact marker stays."""

import json
import re

from operator_agent.core import memory
from operator_agent.core.store import Store, digest, hashed

SWEPT = {
    "events": ("source_id", "body", "note"),
    "outbox": ("payload", "reason", "result"),
    "approvals": ("note",),
    "evidence": ("ref",),
    "log": ("body",),
    "memory": ("text", "source"),
    "commitments": ("what", "source"),
    "notes": ("who", "text", "source"),
    "cases": ("facts", "proof"),
    "companies": ("facts",),
}
# Fields of a log entry that can hold someone's words.
WORDS = ("context", "reason", "questions", "before", "after", "why")
# The same for our notes on an outbox item.
NOTED = ("asked", "says_back", "work", "unread", "doubts")


def _set(store: Store, table: str, row_id: int, **fields):
    sets = ", ".join(f"{k}=?" for k in fields)
    store.db.execute(f"UPDATE {table} SET {sets} WHERE rowid=?", (*fields.values(), row_id))


def erase(store: Store, pid: str) -> str:
    """One transaction. Services, checkpoints and exported files are cleaned after it, from the log entry."""
    with store.tx():
        person = store.person(pid)
        if person["address"].startswith("sha256:"):
            return pid
        n = store.db.execute("SELECT COUNT(*) FROM people WHERE address LIKE 'sha256:%'").fetchone()[0] + 1
        marker, gone = f"forgotten-{n}", f"[erased on request, {store.now()[:10]}]"
        cases = [
            r["id"]
            for r in store.db.execute(
                "SELECT id FROM cases WHERE run=? AND subject=?", (store.run, person["company"])
            )
        ]
        keys = _erase_content(store, pid, cases, gone)
        _sweep(store, person, marker, cases)
        for table in ("outbox", "memory", "commitments", "notes"):
            store.db.execute(
                f"UPDATE {table} SET person=? WHERE run=? AND person=?", (marker, store.run, pid)
            )
        store.db.execute(
            "UPDATE people SET id=?, name='[forgotten]', address=?, role=NULL, contact='forgotten'"
            " WHERE run=? AND id=?",
            (marker, hashed(person["address"]), store.run, pid),
        )
        for case_id in cases:
            memory.rebuild(store, case_id)
        events = [e["id"] for c in cases for e in store.events_for_case(c)]
        store.log("person.erased", {"person": marker, "keys": keys, "events": events})
        return marker


def _erase_content(store: Store, pid: str, cases: list[str], gone: str) -> list[str]:
    run, keys = store.run, []
    for e in store.db.execute("SELECT * FROM events WHERE run=? AND kind='message.in'", (run,)).fetchall():
        body = json.loads(e["body"])
        if body["person"] == pid:
            _set(store, "events", e["id"], body=json.dumps({**body, "text": gone}), note=gone)
            if e["status"] == "received":
                store.finish_event(e["id"], "done", gone)
    for i in store.db.execute("SELECT * FROM outbox WHERE run=?", (run,)).fetchall():
        payload = json.loads(i["payload"])
        about = payload.get("about", {})
        if pid in (i["person"], about.get("person"), *about.get("people", [])):
            keys.append(i["key"])
            for part in ("params", "request"):
                payload[part] = {k: v if k == "slot" else gone for k, v in payload[part].items()}
            payload["about"] = {k: v for k, v in about.items() if k not in NOTED}
            _set(store, "outbox", i["id"], payload=json.dumps(payload), payload_hash=digest(payload))
    for r in store.db.execute("SELECT * FROM memory WHERE run=? AND person=?", (run, pid)).fetchall():
        _set(store, "memory", r["id"], text=gone, status="forgotten")
        if r["scope"] == "prospect":
            for c in cases:
                known = json.loads(store.case(c)["facts"])
                if known.get(r["key"]) == r["text"]:
                    del known[r["key"]]
                    store.update_case(c, facts=known)
    store.db.execute(
        "UPDATE commitments SET what=?, status='forgotten' WHERE run=? AND person=?", (gone, run, pid)
    )
    store.db.execute("UPDATE notes SET text=? WHERE run=? AND person=?", (gone, run, pid))
    for r in store.db.execute("SELECT * FROM log WHERE run=?", (run,)).fetchall():
        body = json.loads(r["body"])
        # A model's context holds the whole thread, so every step of the case goes, colleagues' included.
        if (
            body.get("case") in cases
            or pid in (body.get("person"), *body.get("people", []))
            or body.get("key") in keys
        ):
            if touched := {k: gone for k in WORDS if k in body}:
                _set(store, "log", r["id"], body=json.dumps(body | touched))
    return keys


def _sweep(store: Store, person, marker: str, cases: list[str]):
    """Replaces the name, address and id wherever they are still written."""
    name = person["name"]
    sure = re.compile(rf"{re.escape(person['address'])}|\b{re.escape(name)}\b", re.I)
    short = re.compile("|".join(rf"\b{re.escape(w)}\b" for w in {*name.split(), person["id"]} if len(w) > 1))
    exact, ours = json.dumps(person["id"]), {*cases, person["company"]}
    for table, columns in SWEPT.items():
        for row in store.db.execute(f"SELECT rowid AS row_id, * FROM {table}").fetchall():
            had, changed = dict(row), {}
            if had.get("run", store.run) != store.run:
                continue
            for c in columns:
                if not had[c]:
                    continue
                text = sure.sub(marker, had[c]).replace(exact, json.dumps(marker))
                near = text != had[c] or any(json.dumps(x) in str(had[c]) for x in ours)
                if near or had.get("case_id") in ours or had.get("effect") == "notify-owner":
                    text = short.sub(marker, text)
                if text != had[c]:
                    changed[c] = text
            if table == "outbox" and "payload" in changed:
                changed["payload_hash"] = digest(json.loads(changed["payload"]))
            if changed:
                _set(store, table, had["row_id"], **changed)
