"""Every model call and what it cost, kept in SQLite so a restart can't forget spending."""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS model_calls (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    key_name TEXT NOT NULL,
    purpose TEXT NOT NULL,
    role TEXT NOT NULL,
    model TEXT NOT NULL,
    outcome TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    usd REAL NOT NULL,
    listed_usd REAL NOT NULL DEFAULT 0,
    ms INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT ''
)
"""


@dataclass(frozen=True)
class KeyBudget:
    name: str
    cap_usd: float
    reserve_usd: float = 0.0
    reserved_for: frozenset[str] = frozenset()


class CallLog:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def spent(self, key_name: str, purposes: frozenset[str] | None = None) -> float:
        sql, args = "SELECT COALESCE(SUM(usd), 0) FROM model_calls WHERE key_name = ?", [key_name]
        if purposes is not None:
            sql += f" AND purpose IN ({','.join('?' * len(purposes))})"
            args += sorted(purposes)
        return float(self._db.execute(sql, args).fetchone()[0])

    def begin(self, budget: KeyBudget, purpose: str, role: str, model: str, worst_usd: float) -> int | None:
        """Book the worst case before calling; None if it doesn't fit. A crash leaves it booked."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            held = 0.0
            if budget.reserve_usd and purpose not in budget.reserved_for:
                held = max(0.0, budget.reserve_usd - self.spent(budget.name, budget.reserved_for))
            if self.spent(budget.name) + held + worst_usd > budget.cap_usd:
                self._db.execute("ROLLBACK")
                return None
            row = self._db.execute(
                "INSERT INTO model_calls (at, key_name, purpose, role, model, outcome, usd)"
                " VALUES (?, ?, ?, ?, ?, 'started', ?)",
                (time.time(), budget.name, purpose, role, model, worst_usd),
            )
            self._db.execute("COMMIT")
            return row.lastrowid
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def finish(self, call_id: int, outcome: str, usd: float | None, **fields) -> None:
        """usd=None keeps the booked worst case, for a call whose charge we never learned."""
        values = {
            "provider": "",
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "listed_usd": 0.0,
            "ms": 0,
            "detail": "",
        }
        if unknown := fields.keys() - values.keys():
            raise TypeError(f"unknown fields: {sorted(unknown)}")
        values |= fields
        values["detail"] = values["detail"][:300]
        columns = ", ".join(f"{name} = :{name}" for name in values)
        self._db.execute(
            f"UPDATE model_calls SET outcome = :outcome, usd = COALESCE(:usd, usd), {columns} WHERE id = :id",
            values | {"outcome": outcome, "usd": usd, "id": call_id},
        )

    def rows(self) -> list[dict]:
        return [dict(r) for r in self._db.execute("SELECT * FROM model_calls ORDER BY id")]
