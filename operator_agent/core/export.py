"""Weekly files of memory and traces, always written again from the records, so an erased word leaves both."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from operator_agent.core.store import Store

WEEK = timedelta(days=7)


def _write(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".new")
    fresh.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    os.replace(fresh, path)


def export_weeks(store: Store, folder: Path) -> int:
    first = store.db.execute("SELECT MIN(at) FROM log WHERE run=?", (store.run,)).fetchone()[0]
    if first is None:
        return 0
    start, now, n = datetime.fromisoformat(first), datetime.fromisoformat(store.now()), 0
    while start <= now:
        n += 1
        a, b = start.isoformat(), (start + WEEK).isoformat()

        def rows(table: str, since: str = a, until: str = b) -> list[dict]:
            sql = f"SELECT * FROM {table} WHERE run=? AND at >= ? AND at < ? ORDER BY id"
            return [dict(r) for r in store.db.execute(sql, (store.run, since, until))]

        _write(folder / f"week-{n}" / "memory.jsonl", rows("memory") + rows("commitments") + rows("notes"))
        _write(folder / f"week-{n}" / "trace.jsonl", rows("events") + rows("log"))
        start += WEEK
    return n
