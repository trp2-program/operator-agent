"""A whole sale that crashes on the way has to end like one that nobody disturbed."""

import asyncio
import json
import math
import random
import re
import sqlite3
from collections import Counter

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

import operator_agent.connectors.ours as ours
import operator_agent.core.store as records
from market.engine import Market, read_prospects
from market.robot import Robot
from market.week import Week
from operator_agent.connectors.base import CallUnknown

DAYS = 10
WRITE = re.compile(r"\s*(INSERT|UPDATE|DELETE|COMMIT)", re.I)


class Crash(BaseException):
    pass


class Power:
    """Goes out before some writes, picked by the seed, and nothing can be written until the next start."""

    def __init__(self, seed: int | None):
        self.pick, self.out, self.crashes = seed is not None and random.Random(seed), False, 0
        self.left = self._lasts()

    def _lasts(self) -> float:
        return self.pick.randint(20, 160) if self.pick else math.inf

    def check(self):
        if self.out:
            raise Crash

    def write(self):
        self.check()
        self.left -= 1
        if self.left < 0:
            self.out, self.crashes, self.left = True, self.crashes + 1, self._lasts()
            raise Crash


def plug_in(monkeypatch, power: Power):
    class Connection(sqlite3.Connection):
        def execute(self, sql, *args):
            if not sql.startswith("ROLLBACK"):
                power.check()
            if WRITE.match(sql) and "leases" not in sql:  # a lease is renewed by the clock, not by the work
                power.write()
            return super().execute(sql, *args)

    def connect(path):
        db = sqlite3.connect(str(path), isolation_level=None, factory=Connection)
        db.row_factory = sqlite3.Row
        for pragma in ("journal_mode=WAL", "synchronous=OFF", "secure_delete=ON"):
            db.execute(f"PRAGMA {pragma}")
        return db

    def before(owner, name, check):
        real = getattr(owner, name)

        def guarded(*args, **kw):
            check()
            return real(*args, **kw)

        monkeypatch.setattr(owner, name, guarded)

    monkeypatch.setattr(records, "connect", connect)
    monkeypatch.setattr(ours, "connect", connect)
    before(Market, "save", power.check)
    before(Robot, "complete", power.check)
    before(AsyncSqliteSaver, "aput", power.write)
    before(AsyncSqliteSaver, "aput_writes", power.write)


def outcome(w: Week) -> dict:
    rows = w.store.db.execute("SELECT id, stage, end_state FROM cases ORDER BY id")
    boxes = {n: s.all() for n, s in w.services.items() if n not in ("colleagues", "owner")}
    return {
        "cases": [tuple(r) for r in rows],
        "sent": {n: Counter(json.dumps(x, sort_keys=True) for x in box) for n, box in boxes.items()},
        "open": [e["source_id"] for e in w.store.pending_events()],
        "stuck": [i["effect"] for i in w.store.items("sending", "unknown", "ready")],
        "parked": w.store.db.execute("SELECT COUNT(*) FROM events WHERE status='parked'").fetchone()[0],
    }


async def _live(folder, prospects):
    async with AsyncSqliteSaver.from_conn_string(str(folder / "graph.db")) as saver:
        needs = [x.need for p in prospects for x in p.people if x.need]
        w = Week(folder, Robot(needs), days=DAYS, prospects=prospects, checkpointer=saver, ttl_s=0.05)
        try:
            await w.run()
            return outcome(w)
        finally:
            w.close()


def play(folder, who: str, power: Power) -> dict:
    prospects = [p for p in read_prospects() if p.id == who]
    folder.mkdir(parents=True)
    while True:
        try:
            return asyncio.run(_live(folder, prospects))
        except BaseException:
            if not power.out:
                raise
            assert power.crashes < 100, "it never gets past one point"
            power.out = False


@pytest.mark.req("ONCE-12")
@pytest.mark.parametrize(
    ("who", "end"), [("marlow-tickets", "pilot_ordered"), ("millrace-brewing", "opted_out")]
)
def test_a_sale_that_keeps_crashing_ends_like_one_nobody_disturbed(tmp_path, monkeypatch, who, end):
    """One orders a pilot, the other asks to be forgotten."""
    ends = {}
    for seed in (None, 1, 2):
        power = Power(seed)
        with monkeypatch.context() as m:
            plug_in(m, power)
            ends[seed] = play(tmp_path / f"{seed}" / "run", who, power)
        assert seed is None or power.crashes >= 3
    calm = ends[None]
    assert (f"sales:{who}", end) in [(c[0], c[2]) for c in calm["cases"]] and not (
        calm["open"] or calm["stuck"] or calm["parked"]
    )
    assert ends[1] == calm
    assert ends[2] == calm
    if end == "opted_out":
        files = [p for p in tmp_path.rglob("*") if p.is_file() and p.name != "market.json"]
        assert [p for p in files if b"agnes@" in p.read_bytes()] == []


class Down:
    """A service that answers nothing for a while."""

    def __init__(self, real, beats: int):
        self.real, self.beats, self.refused = real, beats, 0

    def __getattr__(self, name):
        return getattr(self.real, name)

    def _busy(self):
        if self.beats > 0:
            self.refused += 1
            raise CallUnknown("connection refused")

    async def call(self, *args):
        self._busy()
        return await self.real.call(*args)

    async def read(self, *args):
        self._busy()
        return await self.real.read(*args)


@pytest.mark.req("ONCE-09")
@pytest.mark.parametrize("service", ["mail", "delivery"])
async def test_a_service_that_was_down_for_hours_costs_no_customer(tmp_path, service):
    sold = {}
    for beats in (0, 6):
        prospects = [p for p in read_prospects() if p.id == "marlow-tickets"]
        needs = [x.need for p in prospects for x in p.people if x.need]
        w = Week(tmp_path / f"{beats}" / "run", Robot(needs), days=DAYS + 4, prospects=prospects)
        down = w.services[service] = Down(w.services[service], beats)
        tick = w.engine.tick

        async def beat(tick=tick, down=down):
            down.beats -= down.refused > 0  # it comes back some heartbeats after the first refusal
            return await tick()

        w.engine.tick = beat
        await w.run()
        assert bool(down.refused) == bool(beats)
        sold[beats] = outcome(w)
        w.close()
    assert sold[6]["cases"] == sold[0]["cases"] and not (sold[6]["stuck"] or sold[6]["parked"])
    texts = [[json.loads(m)["text"] for m in s["sent"]["mail"].elements()] for s in sold.values()]
    assert len(texts[1]) == len(set(texts[1])) and len(texts[1]) >= len(texts[0]) - 1


@pytest.mark.req("ONCE-12")
def test_a_change_the_owner_made_just_before_a_crash_is_made_once(tmp_path, monkeypatch):
    w = Week(tmp_path / "run", Robot(), days=28)
    w.store.advance("2027-01-30T09:00:00")
    with monkeypatch.context() as m:
        m.setattr(w.store, "log", lambda *a: (_ for _ in ()).throw(Crash()))
        for again in (w.owner.act, *(lambda c=c: w.owner._change(c) for c in w.owner.script["changes"])):
            with pytest.raises(Crash):
                again()
    files = {p: p.read_bytes() for p in w.registries.rglob("*.yaml")}
    w.owner.act()
    assert w.owner.next_at() is None and w.load().rules
    assert files == {p: p.read_bytes() for p in w.registries.rglob("*.yaml")}
    w.close()
