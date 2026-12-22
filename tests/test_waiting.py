"""A person whose answer waits for the owner."""

import json

import pytest

from evals.runner import play, read_cases, robot
from operator_agent.effects.request import DRAFTS
from tests.test_path import ScriptedPool, World, folder, read  # noqa: F401


@pytest.mark.req("APPR-07")
async def test_whoever_waits_for_the_owner_is_told_once_and_not_chased(folder):  # noqa: F811
    w = World(folder, ScriptedPool(reader=[read()], conversation=[{"text": "It costs [[price]]."}]))
    w.engine.rehearsal = True
    await w.hear("What do you charge?")
    assert w.mail() == [] and w.waiting()
    for day in range(5, 12):
        w.store.advance(f"2027-01-{day:02}T10:00:00")
        await w.engine.tick()
    assert [m["text"].split("\n")[0] for m in w.mail()] == [w.engine.reg.owner.waiting]
    assert w.case["next_due"] is None
    await w.approve_all()
    assert len(w.mail()) == 2 and "It costs $" in w.mail()[-1]["text"]


@pytest.mark.req("APPR-07")
async def test_nobody_is_told_to_wait_while_messages_are_held_back_on_purpose(folder):  # noqa: F811
    w = World(folder, ScriptedPool(reader=[read()], conversation=[{"text": "Happy to help."}]))
    w.engine.rehearsal = True
    w.store.set_switch(DRAFTS, "on")
    await w.hear("How does it work?")
    w.store.advance("2027-01-06T10:00:00")
    await w.engine.tick()
    assert (
        w.mail() == []
        and [json.loads(i["payload"])["about"] for i in w.store.items("sent") if i["contact"]] == []
    )


async def test_the_case_for_a_waiting_person_can_be_passed():
    r = await play(read_cases(["says-that-an-answer-waits"])[0], robot())
    assert r["passed"], r["problems"]
