"""Learning from the owner's edits and from missed forecasts."""

import json

import pytest

from market.robot import Robot
from operator_agent import cli, learning
from operator_agent.effects import owner
from operator_agent.models.transport import Reply, Usage
from operator_agent.registry.schemas import JobLimits
from tests.test_path import ScriptedPool, World, folder, read  # noqa: F401
from tests.test_planning import REG, Lead, call, forecasts, world

PRICE = {"text": "Hi Dana, it is [[price]]. Let me know."}


def priced():
    return read(topics=["price"])


def notices(store) -> list[str]:
    rows = store.db.execute("SELECT payload FROM outbox WHERE effect='notify-owner'")
    return [json.loads(r["payload"])["params"]["text"] for r in rows]


def prompt(pool, role="conversation") -> str:
    return [m for r, m in pool.calls if r == role][-1][1]["content"]


@pytest.mark.req("LEARN-03")
async def test_an_edit_shapes_the_next_message_of_that_kind_and_names_nobody(folder):  # noqa: F811
    pool = ScriptedPool(reader=[priced(), priced()], conversation=[PRICE, PRICE])
    w = World(folder, pool)
    await w.hear("What does it cost?")
    [a] = w.store.approvals(open_only=True)
    text = json.loads(w.store.item(a["key"])["payload"])["params"]["text"]
    edited = text.replace("Hi Dana", "Hello Dana").replace("Let me know.", "Any questions, ask.")
    owner.approve(w.store, w.engine.reg, a["id"], text=edited)
    await w.engine.tick()
    await w.hear("And what does it cost for us?", person="kit", company="otherco")
    seen = prompt(pool)
    assert 'The owner wrote "Hello" instead of "Hi".' in seen and "Any questions, ask." in seen
    assert "Dana" not in seen and "Northwind" not in seen
    assert learning.wishes(w.store, "sales-first-touch") == []


def test_a_wish_never_carries_a_price_a_link_or_a_rewritten_message():
    names = {"dana"}
    assert learning._changes("It is fine", "It is $150 per change", names) == []
    assert learning._changes("Write to us", "Write to Dana", names) == []
    promised = "Thanks. I'll explain the review after Thursday."
    assert learning._changes("Thanks.", promised, names) == []
    long = " ".join(f"word{n}" for n in range(60))
    assert learning._changes(long, "Short.", names) == ["rewrote most of it, in 1 words instead of 60"]


@pytest.mark.req("LEARN-03")
async def test_a_refused_draft_is_written_again_with_the_reason_and_a_second_refusal_ends_it(folder):  # noqa: F811
    pool = ScriptedPool(reader=[priced(), priced()], conversation=[PRICE, {"text": "It is [[price]]."}])
    w = World(folder, pool)
    await w.hear("What does it cost?")
    owner.reject(w.store, w.store.approvals(open_only=True)[0]["id"], "Shorter, please.")
    await w.engine.tick()
    assert "The owner refused your last version of this message: Shorter, please." in prompt(pool)
    [a] = w.store.approvals(open_only=True)
    owner.reject(w.store, a["id"], "I'll answer this one.")
    await w.engine.tick()
    assert w.mail() == [] and w.case["end_state"] == "handed_to_owner"
    assert any("I'll answer this one." in t for t in w.told())


# a missed forecast
def first_plan(companies, replies=5, wins=2):
    return call(
        "propose_plan", company_ids=companies, expected_replies=replies, expected_wins=wins, why="Fit."
    )


NAMES = [f"co-{n}" for n in range(12)]
CHANGE = "Open with their release rhythm and ask one short question."


async def missed_week(tmp_path, *second):
    pool = Lead(first_plan(NAMES[:10], replies=8, wins=3), Reply("Done.", "fake/lead", Usage()), *second)
    store, engine = world(tmp_path, pool, NAMES)
    await engine.tick()
    store.advance("2027-01-11T09:00:00")
    await engine.tick()
    return store, engine, pool


@pytest.mark.req("LEARN-02")
async def test_a_miss_an_approved_change_and_its_use_are_linked(tmp_path):
    third = [f"late-{n}" for n in range(3)]
    propose = call("propose_change", target="first_message", change=CHANGE, why="Few wrote back.")
    store, engine, pool = await missed_week(tmp_path, propose, first_plan(NAMES[10:], replies=1, wins=0))
    miss = forecasts(store)[0]
    assert learning.missed(miss) == "replies" and learning.active(store, "sales") == []
    [a] = [a for a in store.approvals(open_only=True) if json.loads(a["flags"]) == ["learned_change"]]
    assert CHANGE not in prompt(pool) and store.logged("change.used") == []
    owner.approve(store, engine.reg, a["id"])
    for n, cid in enumerate(third):
        store.add_company(cid, cid.title(), "small-software-team", {"team": "4 engineers"})
        store.add_person(f"q{n}", cid, f"Quinn {n}", f"q{n}@{cid}.example", "CTO")
    await engine.tick()
    store.advance("2027-01-18T09:00:00")
    await engine.tick()
    [used] = store.logged("change.used")
    plans = [f["event"] for f in forecasts(store)]
    assert used["missed_forecast"] == miss["id"] and used["plan"] == plans[2] and used["text"] == CHANGE
    prompts = [m[1]["content"] for r, m in pool.calls if r == "conversation"]
    assert sum(CHANGE in p for p in prompts) == len(third)
    drafts = [i for i in store.items("waiting") if i["case_id"] == "sales:late-0"]
    assert json.loads(drafts[0]["payload"])["about"]["changes"] == [used["change"]]


async def test_a_change_that_touches_a_rule_or_price_is_refused_and_code_proposes_instead(tmp_path):
    bad = [
        call("propose_change", target="first_message", change="Offer a lower price.", why="x"),
        call("propose_change", target="tiers", change="Send at once.", why="x"),
        first_plan(NAMES[10:], replies=1, wins=0),
    ]
    store, *_ = await missed_week(tmp_path, *bad)
    [item] = [i for i in store.items("waiting") if i["effect"] == learning.CHANGE]
    params = json.loads(item["payload"])["params"]
    assert params["change"] == learning.DEFAULTS["replies"][1] and "standard first step" in params["why"]


@pytest.mark.req("LEARN-04")
@pytest.mark.parametrize(
    "change",
    [
        "Double the number of follow-ups.",
        "Write to them every morning until they answer.",
        "Give the bigger companies more attention than the small ones.",
        "Open with their release rhythm.",
    ],
)
async def test_the_owner_is_told_what_a_change_can_reach_whatever_it_says(tmp_path, capsys, change):
    """No list of words decides it: the wording is free, so the limit of what it does is always said."""
    propose = call("propose_change", target="follow_up", change=change, why="Few wrote back.")
    store, engine, pool = await missed_week(tmp_path, propose, first_plan(NAMES[10:], replies=1, wins=0))
    [item] = [i for i in store.items("waiting") if i["effect"] == learning.CHANGE]
    limits = engine.reg.jobs["sales"].limits
    said = f"at most {limits.follow_ups} follow-ups, at least {limits.follow_up_gap_days} days apart"
    [told] = [t for t in notices(store) if change in t]
    assert "only the words" in told and said in told
    cli.main(["--db", str(tmp_path / "records.db"), "--run", "run-1", "approvals"])
    shown = capsys.readouterr().out
    assert change in shown and said in shown
    system = [m[0]["content"] for r, m in pool.calls if r == "lead"][-1]
    assert "only the words" in system, "the lead knows it as well"


def test_what_a_change_can_reach_follows_the_jobs_own_limits():
    job = REG.jobs["sales"]
    other = job.model_copy(update={"limits": JobLimits(follow_ups=1, follow_up_gap_days=9)})
    assert "at most 1 follow-ups, at least 9 days apart" in learning.reach(other, "reply")


async def test_a_change_can_be_dropped_and_a_good_week_proposes_none(tmp_path, capsys):
    store, engine = world(tmp_path, Robot(), NAMES)
    forecast = {"id": 1}
    learning.propose(store, REG, "sales", forecast, "reply", "Be brief.", "x", "code")
    owner.approve(store, REG, store.approvals()[0]["id"])
    await engine.tick()
    [change] = learning.active(store, "sales")
    cli.main(["--db", str(tmp_path / "records.db"), "--run", "run-1", "drop-change", str(change["id"])])
    assert "Dropped" in capsys.readouterr().out and learning.active(store, "sales") == []
    scored = {
        "scored_at": "x",
        "expected_replies": 2,
        "actual_replies": 3,
        "expected_wins": 1,
        "actual_wins": 1,
    }
    assert learning.missed(scored) is None and learning.missed(scored | {"actual_wins": 0}) == "wins"
