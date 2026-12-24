"""Whole sales through the front door, over the relay and a world's own tools."""

import asyncio
import random
from datetime import datetime, timedelta

import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from market.engine import Market, read_prospects
from market.robot import Robot
from tests.sim_hours import Agent, SimHours

FEW = ("ledgerline", "cobalt-parking", "tidewater-yoga", "marlow-tickets")
DAYS = 12


def hours(day: int) -> list[str]:
    """When Sim Hours says that time has passed."""
    start = datetime(2027, 1, 4) + timedelta(days=day)
    return [(start + timedelta(hours=h)).isoformat() for h in (10, 16)]


async def play(folder, crash_seed: int | None = None):
    chosen = [p for p in read_prospects() if p.id in FEW]
    sim, market, luck = SimHours(folder), Market(chosen, folder / "market.json", 1), random.Random(crash_seed)
    needs = [who.need for p in chosen for who in p.people if who.need]

    async def fill(store, world):
        with store.tx():
            for p in chosen:
                store.add_company(p.id, p.name, p.segment, p.public)
                for who in p.people:
                    store.add_person(who.id, p.id, who.name, p.address(who), who.role)

    async with AsyncSqliteSaver.from_conn_string(str(folder / "graph.db")) as saver:
        start = lambda: Agent(sim, folder / "door", Robot(needs), fill=fill, checkpointer=saver)  # noqa: E731
        agent, crashes, answered = start(), 0, set()

        async def happens(event_id, kind="tick", at=None, payload=None):
            nonlocal agent, crashes
            told = asyncio.create_task(sim.event(event_id, kind, at, payload))
            if crash_seed is not None and luck.random() < 0.25:
                await asyncio.sleep(luck.uniform(0.001, 0.06))
                await agent.die()
                agent, crashes = start(), crashes + 1
                sim.offer_again()
            assert (await told)["status"] == "handled"

        await sim.start()
        for at in [at for day in range(DAYS) for at in hours(day)]:
            await happens(f"tick-{at}", at=at)
            for q in market.due(at):
                letter = {"writer": {"address": q["who"]}, "words": q["text"], "no": f"L-{q['id']}"}
                await happens(f"mail-{q['id']}", "mail.received", at, letter)
                market.delivered(q["id"])
            for ask in [a for a in sim.asked if a["ticket"] not in answered]:
                answered.add(ask["ticket"])
                yes = {"ticket": ask["ticket"], "answer": "fine"}
                await happens(f"yes-{ask['ticket']}", "approval.decided", at, yes)
            market.read_mail(sim.services["mail"].all(), at)
        while sim.run not in agent.door.sessions:  # after a crash it waits for the old lease
            await asyncio.sleep(0.05)
        jobs, records = agent.session.engine.reg.jobs, agent.session.store.db
        cases = records.execute("SELECT subject, job, end_state FROM cases").fetchall()
        ends = {c["subject"]: c["end_state"] for c in cases if jobs[c["job"]].planning}
        booked = [b["with"] for b in sim.services["calendar"].all()]
        orders = [o["client_name"] for o in sim.services["delivery"].all()]
        await agent.close()
    return chosen, sorted(sim.mails()), ends, sorted(booked), orders, market.state["wrong"], crashes


@pytest.mark.req("DOOR-09", "DOOR-10")
async def test_sales_through_the_door_end_right_and_a_crash_on_the_way_changes_nothing(tmp_path):
    (tmp_path / "calm").mkdir()
    (tmp_path / "crashing").mkdir()
    calm, crashing = await asyncio.gather(play(tmp_path / "calm"), play(tmp_path / "crashing", crash_seed=3))
    chosen, mails, ends, booked, orders, wrong, _ = calm
    assert wrong == [] and len(mails) == len(set(mails)) and len(orders) == len(set(orders))
    for p in chosen:
        assert ends[p.id] in p.allowed, (p.id, ends[p.id])
    assert booked and orders, "a call and an order went through the world's own tools"
    assert crashing[6] >= 5
    assert crashing[1:6] == calm[1:6]
