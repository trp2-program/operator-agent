"""What keeps a run alive: starting again after a crash, and copies of the records."""

import sqlite3
import sys

import pytest

from market.engine import read_prospects
from market.robot import Robot
from market.week import START, Week
from operator_agent.core import forget
from operator_agent.effects.gate import later
from scripts.keep_running import QUICK_DEATHS, keep_running

DIES = "import pathlib, sys; p = pathlib.Path(sys.argv[1]); p.write_text(p.read_text() + 'x');"


def running(tmp_path, then: str, **kw):
    lives, said = tmp_path / "lives", []
    lives.write_text("")
    command = [sys.executable, "-c", f"{DIES} n = len(p.read_text()); {then}", str(lives)]
    code = keep_running(command, waits=(0,), tell=said.append, **kw)
    return code, len(lives.read_text()), said


@pytest.mark.req("ONCE-11")
def test_a_process_that_dies_is_started_again_until_it_finishes(tmp_path):
    code, lives, said = running(tmp_path, "sys.exit(0 if n == 4 else 7)")
    assert (code, lives) == (0, 4) and sum("starting again" in s for s in said) == 3


@pytest.mark.req("ONCE-11")
def test_starting_again_ends_when_it_can_not_help(tmp_path):
    assert running(tmp_path, "sys.exit(2)")[:2] == (2, 1)
    code, lives, said = running(tmp_path, "sys.exit(7)")
    assert (code, lives) == (7, QUICK_DEATHS) and "giving up" in said[-1]
    code, lives, _ = running(tmp_path, "sys.exit(0 if n == 15 else 7)", quick_s=0)
    assert (code, lives) == (0, 15), "one that ran for a while before it died counts from one again"


def small(folder) -> Week:
    chosen = [p for p in read_prospects() if p.id in ("ledgerline", "cobalt-parking")]
    return Week(folder, Robot(), days=10, prospects=chosen, ttl_s=1)


@pytest.mark.req("ONCE-11")
async def test_a_run_goes_on_from_yesterdays_copy_and_sends_nothing_twice(tmp_path):
    w = small(tmp_path / "week")
    await w.run(until=later(START, days=2))
    copies = sorted(p.name for p in (tmp_path / "week/backups").iterdir())
    assert copies == ["records-2027-01-05.db", "records-2027-01-06.db"], "the last two days"
    await w.run(until=later(START, days=2, hours=2))
    sent = {m["text"] for m in w.services["mail"].all()}
    w.close()
    for name in ("records.db", "records.db-wal", "records.db-shm"):
        (tmp_path / "week" / name).unlink(missing_ok=True)
    (tmp_path / "week/backups/records-2027-01-05.db").rename(tmp_path / "week/records.db")
    again = small(tmp_path / "week")
    await again.run()
    mails = [(m["to"], m["text"]) for m in again.services["mail"].all()]
    assert sent <= {text for _, text in mails} and len(mails) == len(set(mails))
    again.close()


@pytest.mark.req("MEM-06")
async def test_erasing_someone_removes_the_copies_that_held_them(tmp_path):
    w = small(tmp_path / "week")
    await w.step()
    [copy] = (tmp_path / "week/backups").iterdir()
    person = w.store.db.execute("SELECT * FROM people").fetchone()
    assert person["address"].encode() in copy.read_bytes()
    w.store.set_contact(person["id"], "forgotten")
    forget.erase(w.store, person["id"])
    await w.step()
    [copy] = (tmp_path / "week/backups").iterdir()
    assert person["address"].encode() not in copy.read_bytes()
    kept = sqlite3.connect(copy)
    assert kept.execute("SELECT COUNT(*) FROM people WHERE address LIKE 'sha256:%'").fetchone()[0] == 1
    kept.close()
    w.close()
