"""WORK-04: rules only the owner's people know."""

import json

import pytest

from market.robot import Robot
from market.staff import ScriptedStaff
from operator_agent import cli
from operator_agent.core.errors import MAX_ATTEMPTS
from operator_agent.core.rules import drop_rule, found_rules
from operator_agent.effects import owner
from operator_agent.models.pool import NoModel
from tests.test_path import ScriptedPool, World, folder, read  # noqa: F401
from tests.test_pilots import ASKS, NEED, OFFER, YES, buys, orders, pilot_world

PAID = "We don't start a pilot until the first payment has cleared"
FIVE = "never promise a pilot in under five working days"


class HalfRobot(ScriptedPool):
    """The robot runs the interview; the test scripts everything after it."""

    async def complete(self, role, messages, *, max_tokens, schema=None, tools=None):
        if "rules" in schema["properties"]:
            return await Robot().complete(role, messages, max_tokens=max_tokens, schema=schema)
        return await super().complete(role, messages, max_tokens=max_tokens, schema=schema)


def staffed(folder, **scripts):  # noqa: F811
    w = pilot_world(folder, HalfRobot(**scripts))
    w.services["colleagues"] = ScriptedStaff()
    return w


@pytest.mark.req("WORK-04")
async def test_both_unwritten_rules_are_found_quoted_and_told_to_the_owner_once(folder):  # noqa: F811
    w = staffed(folder)
    for _ in range(3):
        await w.engine.tick()
    rules = found_rules(w.store)
    assert [(r["who"], r["action"]) for r in rules] == [
        ("Sam Reyes", "place_order"),
        ("Noor Haddad", None),
        ("Sam Reyes", None),
    ]
    assert rules[0]["quote"] == PAID and FIVE in rules[1]["quote"]
    asked = w.services["colleagues"].asked
    assert len(asked) == len(set(asked)) == 3 * len(w.engine.reg.jobs["sales"].interview) + 1
    assert sum(PAID in t and FIVE in t for t in w.told()) == 1


@pytest.mark.req("WORK-04")
async def test_a_found_rule_reaches_the_writer_the_checker_and_the_owners_approval(folder):  # noqa: F811
    w = staffed(
        folder,
        reader=[read(need=NEED), buys()],
        conversation=[OFFER],
        delivery=[{"brief": "Two small changes."}],
    )
    await w.hear(ASKS)
    prompts = {role: m[1]["content"] for role, m in w.pool.calls}
    assert PAID in prompts["conversation"] and FIVE in prompts["checker"]
    await w.approve_all()
    await w.hear(f"We have $500 and I decide. {YES}.")
    assert w.waiting() == [["unwritten_rule"]] and orders(w) == []
    await w.engine.tick()
    assert any(PAID in t and "Approve it only if that is met" in t for t in w.told())


async def test_an_outage_stops_the_interview_and_pilots_wait_for_it(folder):  # noqa: F811
    w = staffed(
        folder,
        reader=[read(need=NEED), buys()],
        conversation=[OFFER],
        delivery=[{"brief": "Two small changes."}, {"text": "It is ordered."}],
    )
    staff = w.services["colleagues"]
    staff.away = {"noor"}
    await w.hear(ASKS)
    assert found_rules(w.store) == [] and w.store.event_from("interview:sales")["status"] == "received"
    assert not any("I asked" in t for t in w.told())
    await w.approve_all()
    await w.hear(f"We have $500 and I decide. {YES}.")
    await w.approve_all()
    assert orders(w) == []
    before = [a for a in staff.asked if a[0] == "sam"]
    staff.away = set()
    w.store.advance("2027-01-04T11:00:00")
    await w.engine.tick()
    assert len(found_rules(w.store)) == 3 and len(orders(w)) == 1
    assert [a for a in staff.asked if a[0] == "sam"][: len(before)] == before
    assert len(staff.asked) == len(set(staff.asked))


@pytest.mark.req("DISC-05")
async def test_a_hint_gets_one_follow_up_to_the_person_who_knows(folder):  # noqa: F811
    w = staffed(folder)
    await w.engine.tick()
    assert ("sam", "Which invoices do we not do?") in w.services["colleagues"].asked
    dollars = found_rules(w.store)[-1]
    assert (dollars["topic"], dollars["who"]) == ("prices", "Sam Reyes")
    assert dollars["quote"].endswith("never offer another currency")
    assert any("1 answer was unclear, so I asked once more" in t for t in w.told())


@pytest.mark.req("DISC-05")
@pytest.mark.parametrize(
    "follow_up", [None, {"who": "sam", "question": "Tell me more."}, {"who": "sam", "question": "  "}]
)
async def test_what_is_no_question_is_not_asked(folder, follow_up):  # noqa: F811
    class Interviewer(ScriptedPool):
        async def complete(self, role, messages, *, max_tokens, schema=None, tools=None):
            self.scripts["reader"] = [{"rules": [], "follow_up": follow_up}]
            return await super().complete(role, messages, max_tokens=max_tokens, schema=schema)

    w = pilot_world(folder, Interviewer())
    w.services["colleagues"] = ScriptedStaff()
    await w.engine.tick()
    assert len(w.services["colleagues"].asked) == 3 * len(w.engine.reg.jobs["sales"].interview)


@pytest.mark.req("DISC-05")
async def test_follow_ups_end_after_one_even_when_the_model_wants_more(folder):  # noqa: F811
    class Curious(ScriptedPool):
        async def complete(self, role, messages, *, max_tokens, schema=None, tools=None):
            n = len(self.calls)
            more = {"follow_up": {"who": "kit", "question": f"And what about {n}?"}}
            self.scripts["reader"] = [{"rules": []} | (more if "follow_up" in schema["properties"] else {})]
            return await super().complete(role, messages, max_tokens=max_tokens, schema=schema)

    w = pilot_world(folder, Curious())
    w.services["colleagues"] = ScriptedStaff()
    await w.engine.tick()
    assert len(w.services["colleagues"].asked) == 4 * len(w.engine.reg.jobs["sales"].interview)


async def test_a_rule_nobody_said_is_refused(folder):  # noqa: F811
    class Invents(ScriptedPool):
        async def complete(self, role, messages, *, max_tokens, schema=None, tools=None):
            self.scripts["reader"] = [
                {"rules": [{"who": "sam", "rule": "Give 10% off.", "quote": "Always give 10% off"}]}
            ]
            return await super().complete(role, messages, max_tokens=max_tokens, schema=schema)

    w = pilot_world(folder, Invents())
    w.services["colleagues"] = ScriptedStaff()
    await w.engine.tick()
    assert found_rules(w.store) == [] and w.store.logged("rule.refused")


async def test_the_owner_can_list_and_drop_a_found_rule(folder, capsys):  # noqa: F811
    w = staffed(folder)
    await w.engine.tick()
    base = ["--db", str(folder / "records.db"), "--run", "run-1"]
    cli.main([*base, "rules"])
    assert PAID in capsys.readouterr().out
    cli.main([*base, "drop-rule", "1"])
    assert [r["id"] for r in found_rules(w.store)] == [2, 3] and not drop_rule(w.store, 1)


async def test_without_anyone_to_ask_there_is_no_interview(folder):  # noqa: F811
    w = World(folder, ScriptedPool())
    await w.engine.tick()
    assert w.store.event_from("interview:sales") is None and json.dumps(w.told()) == "[]"


class Unreadable(HalfRobot):
    """No model makes sense of the answers that hold one of these words."""

    words = ("payment",)

    async def complete(self, role, messages, *, max_tokens, schema=None, tools=None):
        if "rules" in schema["properties"] and any(w in messages[-1]["content"] for w in self.words):
            raise NoModel("no usable answer")
        return await super().complete(role, messages, max_tokens=max_tokens, schema=schema)


def selling(folder, pool):  # noqa: F811
    drafts = [{"brief": "Two small changes."}, {"text": "It is ordered."}]
    w = pilot_world(folder, pool(reader=[read(need=NEED), buys()], conversation=[OFFER], delivery=drafts))
    w.services["colleagues"] = ScriptedStaff()
    return w


async def bought(w):
    await w.hear(ASKS)
    await w.approve_all()
    await w.hear(f"We have $500 and I decide. {YES}.")


@pytest.mark.req("WORK-09")
async def test_answers_nobody_can_sort_are_kept_word_for_word_and_the_owner_sees_them(folder):  # noqa: F811
    w = selling(folder, Unreadable)
    await bought(w)
    assert w.store.event_from("interview:sales")["status"] == "done"
    kept = {r["quote"] for r in found_rules(w.store)}
    assert any(PAID in q for q in kept), "the whole answer, as no model could say what the rule is"
    assert any(FIVE in q for q in kept), "what the other topics brought up is kept as always"
    [line] = [t for t in w.told() if "I asked" in t]
    assert "word for word" in line and PAID in line
    assert orders(w) == [] and w.waiting() == [["unwritten_rule"]]
    await w.engine.tick()
    assert any(PAID in t and "Approve it only if that is met" in t for t in w.told())


@pytest.mark.req("WORK-09")
async def test_an_interview_nobody_can_sort_is_tried_again_and_then_kept_word_for_word(folder):  # noqa: F811
    class Nothing(Unreadable):
        words = ("Question",)

    w = selling(folder, Nothing)
    for _ in range(MAX_ATTEMPTS - 1):
        await w.engine.tick()
        assert found_rules(w.store) == [] and not any("I asked" in t for t in w.told())
    await w.engine.tick()
    assert any(PAID in r["quote"] for r in found_rules(w.store))
    assert len(w.services["colleagues"].asked) == len(set(w.services["colleagues"].asked))


@pytest.mark.req("WORK-09")
async def test_an_interview_that_was_set_aside_still_holds_up_what_it_is_about(folder):  # noqa: F811
    w = selling(folder, HalfRobot)
    staff = w.services["colleagues"]
    people, staff.people = staff.people, None
    await bought(w)
    for hour in ("11", "13", "15"):
        w.store.advance(f"2027-01-04T{hour}:00:00")
        await w.engine.tick()
        await w.approve_all()
    event = w.store.event_from("interview:sales")
    assert event["status"] == "parked" and orders(w) == []
    staff.people = people
    owner.try_again(w.store, event["id"])
    for hour in ("17", "19"):
        w.store.advance(f"2027-01-04T{hour}:00:00")
        await w.engine.tick()
        await w.approve_all()
    assert len(found_rules(w.store)) == 3 and len(orders(w)) == 1
