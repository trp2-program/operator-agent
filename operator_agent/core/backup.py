"""A copy of the records per simulated day. Erasing someone removes the copies that still hold them."""

import os
import sqlite3
from pathlib import Path

from operator_agent.core.store import Store

KEPT = 2


def back_up(store: Store, folder: Path):
    """The copy is whole or not there: it gets its name only once it is complete."""
    made = folder / f"records-{store.now()[:10]}.db"
    if made.exists():
        return
    folder.mkdir(parents=True, exist_ok=True)
    fresh = made.with_suffix(".new")
    fresh.unlink(missing_ok=True)
    copy = sqlite3.connect(fresh)
    try:
        store.db.backup(copy)
    finally:
        copy.close()
    os.replace(fresh, made)
    for old in sorted(folder.glob("records-*.db"))[:-KEPT]:
        old.unlink()


def drop(folder: Path):
    for copy in folder.glob("records-*"):
        copy.unlink()
