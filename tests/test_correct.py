"""The owner corrects a fact: nothing that was written on the old one goes out."""

import json

import pytest

from operator_agent import cli
from operator_agent.core import memory
from operator_agent.effects import owner
from tests.test_discovery import TOLD, agrees
from tests.test_path import NEED, ScriptedPool, folder, read, says  # noqa: F401
from tests.test_pilots import OFFER, YES, buys, orders, pilot_world

OLD, NEW = "It is built with Django", "It is built with Rails"
PRICED = {"text": "It costs [[price]] and it works with Django."}


def asks_the_price(folder, *drafts, after=()):  # noqa: F811
    pool = ScriptedPool(reader=[read(topics=["price"], stack=OLD), *after], conversation=[PRICED, *drafts])
    return pilot_world(folder, pool)


@pytest.mark.req("MEM-09")
@pytest.mark.parametrize("approved", [False, True])
async def test_a_mail_written_on_a_corrected_fact_is_written_again(folder, approved):  # noqa: F811
    w = asks_the_price(folder, {"text": "It costs [[price]] and it works with Rails."})
    await w.hear(f"What does it cost? {OLD}.")
    if approved:
        owner.approve(w.store, w.engine.reg, w.store.approvals(open_only=True)[0]["id"])
    assert owner.correct(w.store, "northwind", "stack", NEW) == 1
    await w.engine.tick()
    prompt = [m[1]["content"] for r, m in w.pool.calls if r == "conversation"][-1]
    assert f'"stack": "{NEW}"' in prompt.replace("what it is built with", "stack") or NEW in prompt
    await w.approve_all()
    [mail] = w.mail()
    assert "works with Rails" in mail["text"] and "Django" not in mail["text"]
    assert json.loads(w.case["facts"])["stack"] == NEW


@pytest.mark.req("MEM-09")
async def test_a_correction_leaves_other_companies_and_sent_mail_alone(folder):  # noqa: F811
    w = asks_the_price(folder)
    await w.hear(f"What does it cost? {OLD}.")
    assert owner.correct(w.store, "other-company", "stack", NEW) == 0
    await w.approve_all()
    assert owner.correct(w.store, "northwind", "stack", NEW) == 0
    await w.engine.tick()
    assert len(w.mail()) == 1


@pytest.mark.req("MEM-09")
async def test_what_the_customer_says_after_the_correction_still_counts(folder):  # noqa: F811
    later = "We moved to Laravel"
    w = asks_the_price(folder, {"text": "Good to know."}, after=[read(stack=later)])
    await w.hear(f"What does it cost? {OLD}.")
    await w.approve_all()
    owner.correct(w.store, "northwind", "stack", NEW)
    w.store.advance("2027-01-06T10:00:00")
    await w.hear(f"{later}.")
    [said] = memory.entries(w.store, "prospect", "northwind", "disputed")
    assert said["text"] == later and json.loads(w.case["facts"])["stack"] == NEW


@pytest.mark.req("MEM-09", "DISC-03")
async def test_an_order_for_a_corrected_wish_waits_until_they_confirm_the_new_one(folder):  # noqa: F811
    new = "The booking button must open the calendar"
    back = "So the booking button must open the calendar?"
    again = {"text": back, "says_back": {"need": back}}
    pool = ScriptedPool(
        reader=[read(need=NEED), buys(), read("interested") | agrees("Exactly")],
        conversation=[OFFER, again],
        delivery=[{"brief": "One change."}] * 2,
    )
    w = pilot_world(folder, pool)
    await w.hear(f"What is the pilot? {NEED}.")
    await w.approve_all()
    await w.hear(f"{TOLD} {YES}.")
    assert w.waiting() == [["place_order"]]
    owner.correct(w.store, "northwind", "need", new)
    await w.engine.tick()
    assert ["place_order"] not in w.waiting() and orders(w) == []
    await w.approve_all()
    assert back in w.mail()[-1]["text"]
    await w.hear("Exactly.")
    await w.approve_all()
    [order] = orders(w)
    assert back in order["request_text"] and NEED not in order["request_text"]


@pytest.mark.req("MEM-09")
async def test_the_owner_hears_how_many_mails_are_written_again(folder, capsys):  # noqa: F811
    w = asks_the_price(folder)
    await w.hear(f"What does it cost? {OLD}.")
    cli.main(["--db", w.store.path, "correct", "northwind", "stack", NEW])
    assert "1 waiting message is written again" in capsys.readouterr().out
