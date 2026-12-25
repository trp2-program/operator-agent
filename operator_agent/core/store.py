"""Our records in one SQLite file: events, cases, the outbox, the virtual clock, leases and switches."""

import hashlib
import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from operator_agent.core.errors import LeaseLost
from operator_agent.core.plain import plain

# One more whenever a table changes, so a file of another version is never written to.
VERSION = 3
SCHEMA = """
CREATE TABLE IF NOT EXISTS clock (run TEXT PRIMARY KEY, now TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, source_id TEXT NOT NULL, kind TEXT NOT NULL,
  body TEXT NOT NULL, at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'received', note TEXT,
  attempts INTEGER NOT NULL DEFAULT 0, begun INTEGER NOT NULL DEFAULT 0,
  UNIQUE (run, source_id));
CREATE TABLE IF NOT EXISTS cases (
  id TEXT NOT NULL, run TEXT NOT NULL, job TEXT NOT NULL, subject TEXT NOT NULL, product TEXT,
  stage TEXT NOT NULL, facts TEXT NOT NULL DEFAULT '{}', next_due TEXT, end_state TEXT, proof TEXT,
  version INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (run, id));
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, run TEXT NOT NULL, effect TEXT NOT NULL,
  case_id TEXT, payload TEXT NOT NULL, payload_hash TEXT NOT NULL, versions TEXT NOT NULL,
  tier TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, due_at TEXT, result TEXT,
  person TEXT, contact TEXT, attempts INTEGER NOT NULL DEFAULT 0, tried_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leases (
  run TEXT NOT NULL, name TEXT NOT NULL, holder TEXT NOT NULL, expires REAL NOT NULL,
  turn INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (run, name));
CREATE TABLE IF NOT EXISTS switches (
  run TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY (run, name));
CREATE TABLE IF NOT EXISTS people (
  id TEXT NOT NULL, run TEXT NOT NULL, company TEXT NOT NULL, name TEXT NOT NULL, address TEXT NOT NULL,
  role TEXT, segment TEXT, contact TEXT NOT NULL DEFAULT 'contactable', PRIMARY KEY (run, id));
CREATE TABLE IF NOT EXISTS companies (
  id TEXT NOT NULL, run TEXT NOT NULL, name TEXT NOT NULL, segment TEXT, facts TEXT NOT NULL,
  PRIMARY KEY (run, id));
CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, key TEXT NOT NULL, payload_hash TEXT NOT NULL,
  versions TEXT NOT NULL, flags TEXT NOT NULL, asked_at TEXT NOT NULL, reminded_at TEXT,
  decision TEXT, decided_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS evidence (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, case_id TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
  at TEXT NOT NULL, UNIQUE (run, case_id, kind, ref));
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, scope TEXT NOT NULL, subject TEXT NOT NULL, key TEXT NOT NULL,
  text TEXT NOT NULL, source TEXT NOT NULL, trust TEXT NOT NULL, person TEXT, at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'current', replaced_by INTEGER);
CREATE TABLE IF NOT EXISTS commitments (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, case_id TEXT NOT NULL, person TEXT NOT NULL, who TEXT NOT NULL,
  what TEXT NOT NULL, due TEXT NOT NULL, source TEXT NOT NULL, at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open', closed_by TEXT, UNIQUE (run, case_id, source, what));
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, case_id TEXT NOT NULL, person TEXT, who TEXT NOT NULL,
  text TEXT NOT NULL, source TEXT NOT NULL, at TEXT NOT NULL, merged INTEGER, UNIQUE (run, case_id, source));
CREATE TABLE IF NOT EXISTS forecasts (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, job TEXT NOT NULL, event INTEGER NOT NULL, author TEXT NOT NULL,
  companies TEXT NOT NULL, expected_replies INTEGER NOT NULL, expected_wins INTEGER NOT NULL, why TEXT,
  at TEXT NOT NULL, actual_replies INTEGER, actual_wins INTEGER, scored_at TEXT, UNIQUE (run, event));
CREATE TRIGGER IF NOT EXISTS forecast_is_fixed
  BEFORE UPDATE OF companies, expected_replies, expected_wins, why, at ON forecasts
  BEGIN SELECT RAISE(ABORT, 'a forecast can not be changed'); END;
CREATE TABLE IF NOT EXISTS answers (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, job TEXT NOT NULL, who TEXT NOT NULL, name TEXT NOT NULL,
  topic TEXT NOT NULL, question TEXT NOT NULL, answer TEXT, at TEXT NOT NULL,
  UNIQUE (run, job, who, question));
CREATE TABLE IF NOT EXISTS found_rules (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, job TEXT NOT NULL, topic TEXT NOT NULL, action TEXT,
  rule TEXT NOT NULL, quote TEXT NOT NULL, who TEXT NOT NULL, at TEXT NOT NULL,
  inside INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'active');
CREATE TABLE IF NOT EXISTS log (
  id INTEGER PRIMARY KEY, run TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS log_of_event ON log (run, kind, json_extract(body, '$.event'));
CREATE INDEX IF NOT EXISTS event_of_order ON events (run, kind, json_extract(body, '$.order'));
"""

TRANSITIONS = {
    "draft": {"waiting", "ready", "cancelled"},
    "waiting": {"ready", "draft", "cancelled"},
    "ready": {"sending", "waiting", "draft", "cancelled"},
    "sending": {"sent", "failed", "unknown", "sending"},
    "unknown": {"sent", "ready", "cancelled"},
    "failed": {"ready", "cancelled"},
    "sent": set(),
    "cancelled": set(),
}
OPEN = ("draft", "waiting", "ready", "unknown", "failed")


class Disk:
    """FULL survives a power cut. Tests turn it off; killing a process loses nothing either way."""

    sync = "FULL"


def connect(path: Path | str) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(f"PRAGMA synchronous={Disk.sync}")
    db.execute("PRAGMA secure_delete=ON")
    return db


class BadTransition(Exception):
    pass


class OldRecords(Exception):
    """Made by a version that kept them differently. It isn't changed, and that version still reads it."""


class ClockBackwards(Exception):
    pass


def business_key(run: str, *parts: str) -> str:
    return hashlib.sha256("\x1f".join([run, *parts]).encode()).hexdigest()


def hashed(address: str) -> str:
    """How someone who asked to be forgotten is still recognised, without keeping the address."""
    return "sha256:" + hashlib.sha256(address.strip().lower().encode()).hexdigest()


def digest(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class Store:
    def __init__(self, path: Path | str, run: str):
        self.path, self.run = str(path), run
        self.db = connect(path)
        self._depth, self._fence = 0, None
        made = self.db.execute("PRAGMA user_version").fetchone()[0]
        if made != VERSION and self.db.execute("SELECT 1 FROM sqlite_master WHERE name='cases'").fetchone():
            self.db.close()
            raise OldRecords(f"{path} was made by another version of the agent")
        self.db.executescript(f"BEGIN IMMEDIATE;{SCHEMA}PRAGMA user_version={VERSION};COMMIT;")

    def close(self):
        self.db.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One transaction; nested calls join the outer one."""
        if self._depth:
            self._depth += 1
            try:
                yield self.db
            finally:
                self._depth -= 1
            return
        self.db.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            self._check_turn()
            yield self.db
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:  # a full disk has already ended it
                self.db.execute("ROLLBACK")
            raise
        finally:
            self._depth = 0

    # clock
    def now(self) -> str:
        row = self.db.execute("SELECT now FROM clock WHERE run=?", (self.run,)).fetchone()
        if row is None:
            raise LookupError(f"run {self.run} has no clock; call start_clock first")
        return row["now"]

    def start_clock(self, at: str):
        self.db.execute("INSERT OR IGNORE INTO clock (run, now) VALUES (?, ?)", (self.run, at))

    def advance(self, to: str):
        with self.tx():
            if to < self.now():
                raise ClockBackwards(f"{to} is before {self.now()}")
            self.db.execute("UPDATE clock SET now=? WHERE run=?", (to, self.run))

    # events
    def record_event(self, source_id: str, kind: str, body: dict, at: str | None = None) -> int | None:
        """Returns the new event's id, or None if this run has already seen that source id."""
        cur = self.db.execute(
            "INSERT OR IGNORE INTO events (run, source_id, kind, body, at) VALUES (?, ?, ?, ?, ?)",
            (self.run, source_id, kind, json.dumps(plain(body)), at or self.now()),
        )
        return cur.lastrowid if cur.rowcount else None

    def pending_events(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM events WHERE run=? AND status='received' ORDER BY at, id", (self.run,)
        ).fetchall()

    def reopen_event(self, event_id: int):
        self.db.execute("UPDATE events SET status='received', attempts=0, begun=0 WHERE id=?", (event_id,))

    def finish_event(self, event_id: int, status: str = "done", note: str | None = None):
        self.db.execute("UPDATE events SET status=?, note=? WHERE id=?", (status, note, event_id))

    def begin_event(self, event_id: int) -> int:
        """How often this event was begun without coming to any end, this time included."""
        with self.tx():
            self.db.execute("UPDATE events SET begun=begun+1 WHERE id=?", (event_id,))
            return self.event(event_id)["begun"]

    def note_event(self, event_id: int, note: str):
        self.db.execute("UPDATE events SET note=?, begun=0 WHERE id=?", (note, event_id))

    def fail_event(self, event_id: int, note: str) -> int:
        self.db.execute("UPDATE events SET attempts=attempts+1, note=?, begun=0 WHERE id=?", (note, event_id))
        return self.db.execute("SELECT attempts FROM events WHERE id=?", (event_id,)).fetchone()["attempts"]

    # cases
    def open_case(self, case_id: str, job: str, subject: str, stage: str, product: str | None = None):
        self.db.execute(
            "INSERT OR IGNORE INTO cases (id, run, job, subject, product, stage) VALUES (?, ?, ?, ?, ?, ?)",
            (case_id, self.run, job, subject, product, stage),
        )

    def case(self, case_id: str) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM cases WHERE run=? AND id=?", (self.run, case_id)).fetchone()

    def update_case(self, case_id: str, **fields):
        for k in ("facts", "proof"):
            if k in fields and not isinstance(fields[k], str | None):
                fields[k] = json.dumps(fields[k])
        sets = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(
            f"UPDATE cases SET {sets}, version=version+1 WHERE run=? AND id=?",
            (*fields.values(), self.run, case_id),
        )

    def due_cases(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM cases WHERE run=? AND next_due <= ? ORDER BY next_due, id", (self.run, self.now())
        ).fetchall()

    def add_evidence(self, case_id: str, kind: str, ref: str):
        self.db.execute(
            "INSERT OR IGNORE INTO evidence (run, case_id, kind, ref, at) VALUES (?, ?, ?, ?, ?)",
            (self.run, case_id, kind, ref, self.now()),
        )

    def evidence(self, case_id: str, kind: str) -> str | None:
        """The latest record of that kind, by its reference, unless it was withdrawn since."""
        row = self.db.execute(
            "SELECT kind, ref FROM evidence WHERE run=? AND case_id=? AND kind IN (?, ?) ORDER BY id DESC",
            (self.run, case_id, kind, f"withdrawn {kind}"),
        ).fetchone()
        return row["ref"] if row and row["kind"] == kind else None

    def withdraw(self, case_id: str, kind: str, ref: str):
        """Both records stay, so it shows what was said and when it was taken back."""
        self.add_evidence(case_id, f"withdrawn {kind}", ref)

    # outbox
    def enqueue(
        self,
        key: str,
        effect: str,
        payload: dict,
        *,
        tier: str,
        versions: dict,
        case_id: str | None = None,
        status: str = "draft",
        person: str | None = None,
        contact: str | None = None,
        renew: bool = False,
    ) -> sqlite3.Row:
        """Adds an item once per business key. Only an item not yet cleared to go can be redrafted.

        renew: one that was cancelled before it went out counts as such, too.
        """
        now, hashed = self.now(), digest(payload)
        with self.tx():
            old = self.item(key)
            if old is None:
                self.db.execute(
                    "INSERT INTO outbox (key, run, effect, case_id, payload, payload_hash, versions, tier,"
                    " status, person, contact, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (key, self.run, effect, case_id, json.dumps(payload), hashed, json.dumps(versions), tier)
                    + (status, person, contact, now, now),
                )
            elif old["status"] in ("draft", "failed", *(["cancelled"] if renew else [])) or (
                old["status"] == "waiting" and old["payload_hash"] != hashed
            ):
                self.db.execute(
                    "UPDATE outbox SET payload=?, payload_hash=?, versions=?, tier=?, status=?, reason=NULL,"
                    " due_at=NULL, tried_at=NULL, updated_at=? WHERE key=?",
                    (json.dumps(payload), hashed, json.dumps(versions), tier, status, now, key),
                )
                self.db.execute(
                    "UPDATE approvals SET decision='void', decided_at=? WHERE key=? AND decision IS NULL",
                    (now, key),
                )
            return self.item(key)

    def item(self, key: str) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM outbox WHERE key=?", (key,)).fetchone()

    def find(self, key: str) -> sqlite3.Row | None:
        """By its key, or by the start of it that notices show."""
        rows = self.db.execute(
            "SELECT * FROM outbox WHERE run=? AND substr(key, 1, ?)=?", (self.run, len(key), key)
        ).fetchall()
        return rows[0] if len(rows) == 1 else None

    def move(self, key: str, to: str, *, reason: str | None = None, result: dict | None = None, **fields):
        with self.tx():
            row = self.item(key)
            if to not in TRANSITIONS[row["status"]]:
                raise BadTransition(f"{row['effect']} {row['status']} -> {to}")
            if to == "sending" and not row["tried_at"]:
                fields["tried_at"] = self.now()
            extra = "".join(f", {k}=?" for k in fields)
            self.db.execute(
                f"UPDATE outbox SET status=?, reason=COALESCE(?, reason), result=COALESCE(?, result),"
                f" attempts=attempts+?, updated_at=?{extra} WHERE key=?",
                (
                    to,
                    reason,
                    json.dumps(result) if result is not None else None,
                    int(to == "sending"),
                    self.now(),
                    *fields.values(),
                    key,
                ),
            )

    def items(self, *statuses: str, case_id: str | None = None) -> list[sqlite3.Row]:
        sql = f"SELECT * FROM outbox WHERE run=? AND status IN ({','.join('?' * len(statuses))})"
        args: list = [self.run, *statuses]
        if case_id:
            sql += " AND case_id=?"
            args.append(case_id)
        return self.db.execute(sql + " ORDER BY id", args).fetchall()

    def order_ended(self, key: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM events WHERE run=? AND kind='order.status' AND json_extract(body, '$.order')=?"
            " AND json_extract(body, '$.ended')",
            (self.run, key),
        ).fetchone()
        return row is not None

    def event_from(self, source_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM events WHERE run=? AND source_id=?", (self.run, source_id)
        ).fetchone()

    # leases and switches, on wall time because they are about live processes
    def acquire(self, name: str, holder: str, ttl_s: float, now: float | None = None) -> bool:
        """Every change of holder is a new turn, so an old holder can tell that it was replaced."""
        now = time.time() if now is None else now
        with self._unfenced(), self.tx():
            self.db.execute(
                "INSERT INTO leases (run, name, holder, expires) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(run, name) DO UPDATE SET turn=turn+(leases.holder<>excluded.holder),"
                " holder=excluded.holder, expires=excluded.expires"
                " WHERE leases.holder=excluded.holder OR leases.expires < ?",
                (self.run, name, holder, now + ttl_s, now),
            )
            return self._lease(name)["holder"] == holder

    def _lease(self, name: str) -> sqlite3.Row:
        return self.db.execute(
            "SELECT holder, turn FROM leases WHERE run=? AND name=?", (self.run, name)
        ).fetchone()

    def release(self, name: str, holder: str):
        self.db.execute(
            "UPDATE leases SET expires=0 WHERE run=? AND name=? AND holder=?", (self.run, name, holder)
        )

    def fence(self, name: str | None):
        """From now on every transaction fails once somebody else has had this lease. None lifts it."""
        self._fence = name and (name, self._lease(name)["turn"])

    @contextmanager
    def _unfenced(self):
        fence, self._fence = self._fence, None
        try:
            yield
        finally:
            self._fence = fence

    def _check_turn(self):
        if self._fence and self._lease(self._fence[0])["turn"] != self._fence[1]:
            raise LeaseLost(f"another process has the {self._fence[0]} of {self.run} now")

    def runs(self) -> list[str]:
        return [r["run"] for r in self.db.execute("SELECT run FROM clock ORDER BY run")]

    def set_switch(self, name: str, value: str):
        self.db.execute(
            "INSERT INTO switches (run, name, value, at) VALUES (?, ?, ?, ?) ON CONFLICT(run, name)"
            " DO UPDATE SET value=excluded.value, at=excluded.at",
            (self.run, name, value, time.time()),
        )

    def switch(self, name: str) -> str | None:
        row = self.db.execute(
            "SELECT value FROM switches WHERE run=? AND name=?", (self.run, name)
        ).fetchone()
        return row["value"] if row else None

    # companies and people
    def add_company(self, cid: str, name: str, segment: str, facts: dict):
        self.db.execute(
            "INSERT OR IGNORE INTO companies (id, run, name, segment, facts) VALUES (?, ?, ?, ?, ?)",
            (cid, self.run, plain(name), segment, json.dumps(plain(facts))),
        )

    def company(self, cid: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM companies WHERE run=? AND id=?", (self.run, cid)).fetchone()

    def person_at(self, address: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM people WHERE run=? AND (lower(address)=lower(?) OR address=?)",
            (self.run, address, hashed(address)),
        ).fetchone()

    def case_for(self, company: str) -> sqlite3.Row | None:
        """The company's open case, else its latest."""
        return self.db.execute(
            "SELECT * FROM cases WHERE run=? AND subject=? ORDER BY end_state IS NOT NULL, id DESC",
            (self.run, company),
        ).fetchone()

    def event(self, event_id: int) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()

    def events_for(self, case_id: str, kind: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM events WHERE run=? AND kind=? AND json_extract(body, '$.case')=? ORDER BY at, id",
            (self.run, kind, case_id),
        ).fetchall()

    def events_for_case(self, case_id: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM events WHERE run=? AND json_extract(body, '$.case')=? ORDER BY id",
            (self.run, case_id),
        ).fetchall()

    def add_person(self, pid: str, company: str, name: str, address: str, role=None, segment=None):
        if self.person_at(address):
            return
        self.db.execute(
            "INSERT OR IGNORE INTO people (id, run, company, name, address, role, segment)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (pid, self.run, company, plain(name), address, plain(role), segment),
        )

    def person(self, pid: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM people WHERE run=? AND id=?", (self.run, pid)).fetchone()

    def opted_out_colleague(self, person: sqlite3.Row) -> str | None:
        row = self.db.execute(
            "SELECT id FROM people WHERE run=? AND company=? AND id<>?"
            " AND contact IN ('opted_out', 'forgotten')",
            (self.run, person["company"], person["id"]),
        ).fetchone()
        return row["id"] if row else None

    def set_aside(self, pid: str) -> bool:
        """Whether something they wrote was never read, so it could say anything."""
        row = self.db.execute(
            "SELECT 1 FROM events WHERE run=? AND kind='message.in' AND status='parked'"
            " AND json_extract(body, '$.person')=?",
            (self.run, pid),
        ).fetchone()
        return row is not None

    def sent_to(self, pid: str) -> list[sqlite3.Row]:
        """Messages that went, or may have gone, to this person, from any job."""
        return self.db.execute(
            "SELECT * FROM outbox WHERE run=? AND person=? AND contact IS NOT NULL"
            " AND status IN ('sent', 'sending', 'unknown') ORDER BY id",
            (self.run, pid),
        ).fetchall()

    def set_contact(self, pid: str, contact: str):
        self.db.execute("UPDATE people SET contact=? WHERE run=? AND id=?", (contact, self.run, pid))

    # trace
    def log(self, kind: str, body: dict):
        self.db.execute(
            "INSERT INTO log (run, at, kind, body) VALUES (?, ?, ?, ?)",
            (self.run, self.now(), kind, json.dumps(body)),
        )

    def logged(self, kind: str, event: int | None = None) -> list[dict]:
        """All records of a kind, or only those about one event."""
        only, args = (" AND json_extract(body, '$.event')=?", (event,)) if event else ("", ())
        sql = f"SELECT body FROM log WHERE run=? AND kind=?{only} ORDER BY id"
        rows = self.db.execute(sql, (self.run, kind, *args))
        return [json.loads(r["body"]) for r in rows]

    # approvals
    def ask_approval(self, item: sqlite3.Row, flags: list[str]) -> int:
        cur = self.db.execute(
            "INSERT INTO approvals (run, key, payload_hash, versions, flags, asked_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (self.run, item["key"], item["payload_hash"], item["versions"], json.dumps(flags), self.now()),
        )
        return cur.lastrowid

    def approval(self, approval_id: int) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM approvals WHERE run=? AND id=?", (self.run, approval_id)
        ).fetchone()

    def approvals(self, key: str | None = None, open_only: bool = False) -> list[sqlite3.Row]:
        sql, args = "SELECT * FROM approvals WHERE run=?", [self.run]
        if key:
            sql, args = sql + " AND key=?", [*args, key]
        if open_only:
            sql += " AND decision IS NULL"
        return self.db.execute(sql + " ORDER BY id", args).fetchall()

    def mark_approval(self, approval_id: int, **fields):
        sets = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE approvals SET {sets} WHERE id=?", (*fields.values(), approval_id))
