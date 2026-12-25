"""What the agent remembers: facts with their source, promises, and a running summary per case. Code only."""

import json
import re

from operator_agent.core.store import Store

SCOPES = ("prospect", "work", "business")
TRUST = ("owner", "own_record", "said", "public")
KEEP = 6
NOTE_MAX = 400
AGREED = "agreed offer"
TOLD_US = "instruction from outside"
SUMMARY_LINES = 30
SIGNATURE = "'s AI assistant"
PROMISE = re.compile(r"\b(?:I'll|I will|we'll|we will|(?P<owner>[A-Z]\w+)(?: \w+)?(?:'ll| will))\b")
AGAIN = re.compile(r"\b(?:write|be in touch|check in|get back|follow up|reach out)\b", re.I)
# we do it only once they have answered
THEIR_MOVE = re.compile(
    r"\bif\b|(?:^|[,:;–—-] ?)(?:please |just )?"
    r"(?:(?:tell|let|give|send|show) (?:me|us)|pick|choose|say|name|reply|confirm)\b.*\band\b",
    re.I,
)
FIRST_PERSON = re.compile(r"\b(?:I|I'm|I'll|me|my|mine)\b")


def add(store: Store, scope: str, subject: str, key: str, text: str, *, source: str, trust: str, person=None):
    if scope not in SCOPES or trust not in TRUST or not source:
        raise ValueError(
            f"a memory entry needs a scope, a source and a trust level: {scope}, {source}, {trust}"
        )
    cur = store.db.execute(
        "INSERT INTO memory (run, scope, subject, key, text, source, trust, person, at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (store.run, scope, subject, key, text, source, trust, person, store.now()),
    )
    return cur.lastrowid


def entries(store: Store, scope: str, subject: str, *statuses: str) -> list:
    marks = ",".join("?" * len(statuses))
    return store.db.execute(
        f"SELECT * FROM memory WHERE run=? AND scope=? AND subject=? AND status IN ({marks}) ORDER BY id",
        (store.run, scope, subject, *statuses),
    ).fetchall()


def entry(store: Store, scope: str, subject: str, key: str) -> str | None:
    return next((r["text"] for r in entries(store, scope, subject, "current") if r["key"] == key), None)


def agreed(store: Store, case_id: str) -> dict | None:
    """The offer as the customer said yes to it, whatever the product entry says by now."""
    text = entry(store, "work", case_id, AGREED)
    return json.loads(text) if text else None


def _mark(store: Store, row, status: str, by: int | None = None):
    store.db.execute("UPDATE memory SET status=?, replaced_by=? WHERE id=?", (status, by, row["id"]))


def put(store: Store, scope: str, subject: str, key: str, text: str | None, **how):
    """Keeps one current entry under a key. Without a text, only the old one goes."""
    with store.tx():
        old = [r for r in entries(store, scope, subject, "current") if r["key"] == key]
        new = add(store, scope, subject, key, text, **how) if text else None
        for r in old:
            _mark(store, r, "replaced", new)


def meaning(store: Store, company: str, kind: str, text: str, person: str | None):
    """What two statements are compared by: the amounts, the person meant, or the words. None: can't tell."""
    if kind in ("amount", "money"):
        return frozenset(re.findall(r"\d+", text.replace(",", ""))) or None
    if kind == "person":
        rows = store.db.execute(
            "SELECT id, name FROM people WHERE run=? AND company=?", (store.run, company)
        ).fetchall()
        named = {r["id"] for r in rows if re.search(rf"\b{re.escape(r['name'].split()[0])}\b", text)}
        if named:
            return frozenset(named)
        return frozenset({person}) if person and FIRST_PERSON.search(text) else None
    return " ".join(re.findall(r"\w+", text.lower())) or None


def _differ(store: Store, company: str, kind: str, a: dict, b: dict) -> bool:
    one, two = (meaning(store, company, kind, x["text"], x["person"]) for x in (a, b))
    return one is not None and two is not None and one != two


def clash(store: Store, company: str, key: str, kind: str, text: str, person: str) -> bool:
    """Whether someone else has already told us something different."""
    new = {"text": text, "person": person}
    known = [r for r in entries(store, "prospect", company, "current", "disputed") if r["key"] == key]
    return any(r["person"] != person and _differ(store, company, kind, dict(r), new) for r in known)


def learn(
    store: Store, company: str, key: str, text: str, *, kind: str, source: str, trust: str, person: str | None
) -> str:
    """Files one fact. The same source replaces its older word; another source can only dispute it."""
    with store.tx():
        live = [r for r in entries(store, "prospect", company, "current", "disputed") if r["key"] == key]
        new = add(store, "prospect", company, key, text, source=source, trust=trust, person=person)
        if trust == "owner":
            for r in live:
                _mark(store, r, "replaced", new)
            return "current"
        for r in [r for r in live if r["person"] == person and r["trust"] == trust]:
            _mark(store, r, "replaced", new)
            live.remove(r)
        fresh = {"text": text, "person": person}
        against = [r for r in live if _differ(store, company, kind, dict(r), fresh)]
        if owned := [r for r in live if r["trust"] == "owner"]:
            store.db.execute(
                "UPDATE memory SET status=?, replaced_by=? WHERE id=?",
                (("disputed", None) if against else ("replaced", owned[0]["id"])) + (new,),
            )
            return "disputed" if against else "same"
        if against:
            for r in [*live, {"id": new}]:
                _mark(store, r, "disputed")
            return "disputed"
        for r in live:
            _mark(store, r, "replaced", new)
        return "current"


def correct(store: Store, company: str, key: str, text: str):
    """The owner's word: it replaces what is there, and every open case of the company uses it."""
    with store.tx():
        learn(store, company, key, text, kind="words", source="owner", trust="owner", person=None)
        rows = store.db.execute("SELECT id FROM cases WHERE run=? AND subject=?", (store.run, company))
        for case in rows.fetchall():
            known = json.loads(store.case(case["id"])["facts"])
            store.update_case(case["id"], facts=known | {key: text})


def unsay(store: Store, case_id: str, fact: str):
    """Drops what a customer said or confirmed about a fact the owner has corrected since."""
    for r in entries(store, "work", case_id, "current"):
        if r["key"] in (f"vague {fact}", f"confirmed {fact}") or r["key"].endswith(f" on {fact}"):
            _mark(store, r, "replaced", None)


def facts(store: Store, company: str) -> dict[str, str]:
    return {r["key"]: r["text"] for r in entries(store, "prospect", company, "current")}


def disputed(store: Store, company: str) -> dict[str, list]:
    out: dict[str, list] = {}
    current = facts(store, company)
    for r in entries(store, "prospect", company, "disputed"):
        if r["key"] not in current:
            out.setdefault(r["key"], []).append(r)
    return out


# promises
def promises(text: str) -> list[tuple[str, bool]]:
    """Each promise in a message of ours, and whether the owner has to keep it. Conditions aren't promises."""
    body = text.split(SIGNATURE)[0]
    found = []
    for s in re.split(r"(?<=[.!?])\s+|\n+", body):
        m = PROMISE.search(s)
        if m and not s.rstrip().endswith("?") and not THEIR_MOVE.search(s):
            found.append((s.strip(), bool(m.group("owner"))))
    return found


def promise(
    store: Store, case_id: str, person: str, what: str, *, owner: bool, due: str, source: str
) -> bool:
    """False when it only repeats a promise that is still open; the first date counts."""
    again = " ".join(what.lower().split())
    if any(
        c["person"] == person and " ".join(c["what"].lower().split()) == again
        for c in commitments(store, case_id)
    ):
        return False
    cur = store.db.execute(
        "INSERT OR IGNORE INTO commitments (run, case_id, person, who, what, due, source, at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (store.run, case_id, person, "owner" if owner else "agent", what, due, source, store.now()),
    )
    return bool(cur.rowcount)


def commitments(store: Store, case_id: str | None = None, status: str = "open") -> list:
    sql, args = "SELECT * FROM commitments WHERE run=? AND status=?", [store.run, status]
    if case_id:
        sql, args = sql + " AND case_id=?", [*args, case_id]
    return store.db.execute(sql + " ORDER BY id", args).fetchall()


def close_commitment(store: Store, cid: int, status: str, by: str):
    store.db.execute(
        "UPDATE commitments SET status=?, closed_by=? WHERE id=? AND run=? AND status='open'",
        (status, by, cid, store.run),
    )


def sent(store: Store, item, due: str) -> list[str]:
    """Books what one of our messages promised and what it kept. Returns what the owner has to do."""
    payload = json.loads(item["payload"])
    case_id, person, text = item["case_id"], item["person"], payload["params"]["text"]
    kept = set(payload.get("about", {}).get("keeps", []))
    for c in commitments(store, case_id):
        writes_again = item["contact"] == "outreach" and c["who"] == "agent" and AGAIN.search(c["what"])
        if c["person"] == person and (c["id"] in kept or writes_again):
            close_commitment(store, c["id"], "kept", item["key"])
    note(store, case_id, person, "us", text.split("\n\n")[0], item["key"])
    owed = []
    for what, owner in promises(text):
        if promise(store, case_id, person, what, owner=owner, due=due, source=item["key"]) and owner:
            owed.append(what)
    return owed


# notes and the summary made from them
def note(store: Store, case_id: str, person: str | None, who: str, text: str, source: str):
    store.db.execute(
        "INSERT OR IGNORE INTO notes (run, case_id, person, who, text, source, at) VALUES (?,?,?,?,?,?,?)",
        (store.run, case_id, person, who, " ".join(text.split())[:NOTE_MAX], source, store.now()),
    )


def heard(reading: dict) -> str:
    """A note on one message from a checked reading, without any instruction it carried."""
    said = [f"{k.replace('_', ' ')}: {v}" for k, v in reading["facts"].items() if v]
    said += [f"{k.replace('_', ' ')}, not clearly: {v}" for k, v in reading.get("vague", {}).items()]
    asked = [f"asked: {q}" for q in reading.get("questions", [])]
    heard = "; ".join([reading["intent"].replace("_", " "), *asked, *said])
    if reading.get("instruction_to_assistant"):
        return heard
    for s in reading.get("unread", []):  # their own words on anything else, for later messages only
        more = f"{heard}; also said: {s}"
        heard = more if len(more) <= NOTE_MAX else heard
    return heard


def summary(store: Store, case_id: str) -> str:
    return entry(store, "work", case_id, "summary") or ""


def merge(store: Store, case_id: str):
    """Moves all but the latest notes into the summary. The summary and the marks on its notes go together."""
    with store.tx():
        rows = store.db.execute(
            "SELECT * FROM notes WHERE run=? AND case_id=? ORDER BY id", (store.run, case_id)
        ).fetchall()
        older = [r for r in rows[:-KEEP] if r["merged"] is None]
        if older:
            _summarise(store, case_id, [r for r in rows[:-KEEP]], older)


def _summarise(store: Store, case_id: str, covered: list, fresh: list):
    before = [r for r in entries(store, "work", case_id, "current") if r["key"] == "summary"]
    lines = [f"{r['at'][:10]} {r['who']}: {r['text']}" for r in covered][-SUMMARY_LINES:]
    source = f"notes {covered[0]['id']}-{covered[-1]['id']}"
    new = add(store, "work", case_id, "summary", "\n".join(lines), source=source, trust="own_record")
    for r in before:
        _mark(store, r, "replaced", new)
    for r in fresh:
        store.db.execute("UPDATE notes SET merged=? WHERE id=?", (new, r["id"]))


def rebuild(store: Store, case_id: str):
    """Writes the summary again from its notes, after some of them were erased."""
    rows = store.db.execute(
        "SELECT * FROM notes WHERE run=? AND case_id=? AND merged IS NOT NULL ORDER BY id",
        (store.run, case_id),
    ).fetchall()
    store.db.execute("DELETE FROM memory WHERE run=? AND subject=? AND key='summary'", (store.run, case_id))
    if rows:
        _summarise(store, case_id, rows, rows)
