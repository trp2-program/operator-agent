"""What the reader says decides, not a word that happens to be in the message."""

import json

import pytest

from evals.runner import play, read_cases, robot
from operator_agent.agents import checks
from operator_agent.core import memory
from operator_agent.effects import gate
from tests.test_path import NEED, ScriptedPool, World, folder, read, says  # noqa: F401
from tests.test_pilots import READY, YES, last_task, ordered, orders, pilot_world

NO = "Please hold off on the pilot for now"
AWAY = "I am out of the office until Monday."


def told_no(words=NO, intent="interested", **facts):
    return read(intent, quote=words, **facts) | {"accepted_offer": {"answer": "no", "words": words}}


def decided(w):
    return [s["action"] for s in w.store.logged("step") if s["agent"] == "code:decide"]


# a yes that is taken back
@pytest.mark.req("APPR-06")
@pytest.mark.parametrize("approved_first", [False, True])
async def test_a_yes_that_is_taken_back_orders_nothing_until_a_new_one(folder, monkeypatch, approved_first):  # noqa: F811
    w = await ordered(folder)
    if approved_first:  # the owner said yes too, but every place is taken
        full = gate.Verdict("hold", gate.FULL, until="2027-01-05T09:00:00")
        monkeypatch.setattr(gate, "_room", lambda *_: full)
        await w.approve_all()
        assert len(w.store.items("ready")) == 1
    w.pool.scripts["reader"] += [
        told_no(),
        read("interested") | {"accepted_offer": "OK, order the pilot now"},
    ]
    w.pool.scripts["conversation"] += [{"text": "Of course."}]
    w.pool.scripts["delivery"] += [{"brief": "Two small changes."}]
    await w.hear(f"{NO}.")
    assert "don't press them" in last_task(w)
    await w.approve_all()
    assert orders(w) == [] and any("I stopped the order" in t for t in w.told())
    assert w.store.evidence("case-northwind", "yes:pilot_approved:decision_maker") is None
    await w.hear("OK, order the pilot now.")
    assert decided(w)[-1] == "order" and ["place_order"] in w.waiting()


async def test_a_yes_taken_back_before_the_order_is_not_remembered_as_one(folder):  # noqa: F811
    yes = read("interested", **READY) | {"accepted_offer": YES}
    right = read("interested") | {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    pool = ScriptedPool(
        reader=[read(), yes, told_no(need=NEED), right],
        conversation=[
            {"text": "A pilot is [[offer]]. What would you change first?"},
            {"text": "What would you change first?"},
            says("Noted."),
            {"text": "Thank you."},
        ],
    )
    w = pilot_world(folder, pool)
    await w.hear("What is the pilot?")
    await w.approve_all()
    for text in (f"We have $500 and I decide. {YES}.", f"{NEED}. {NO}.", "That's right."):
        await w.hear(text)
        await w.approve_all()
    assert decided(w) == ["reply"] * 4 and orders(w) == []


async def test_a_no_after_the_order_went_out_is_the_owners_to_solve(folder):  # noqa: F811
    w = await ordered(folder, "It is ordered.")
    await w.approve_all()
    w.pool.scripts["reader"] += [told_no()]
    w.pool.scripts["conversation"] += [{"text": "I told Alex Morgan."}]
    await w.hear(f"{NO}.")
    assert any("It is already ordered" in t for t in w.told()) and "already ordered" in last_task(w)
    assert w.store.evidence("case-northwind", "yes:pilot_approved:decision_maker")


async def test_a_no_from_someone_who_does_not_decide_is_told_but_stops_nothing(folder):  # noqa: F811
    w = await ordered(folder)
    w.pool.scripts["reader"] += [told_no()]
    w.pool.scripts["conversation"] += [{"text": "Thank you."}]
    await w.hear(f"{NO}.", person="lee")
    assert any("Someone else there said yes" in t for t in w.told()) and ["place_order"] in w.waiting()


async def test_an_old_yes_worked_on_again_does_not_undo_a_later_no(folder):  # noqa: F811
    w = await ordered(folder)
    w.pool.scripts["reader"] += [told_no(), read("interested") | {"accepted_offer": YES}]
    w.pool.scripts["conversation"] += [{"text": "Of course."}] * 2
    await w.hear(f"{NO}.")
    order = next(i for i in w.store.items("draft") if i["effect"] == "order-pilot")
    body = {"decision": "void", "key": order["key"], "case": "case-northwind", "note": "a price changed"}
    w.store.record_event("void:late", "owner.decision", body)
    await w.engine.tick()
    assert decided(w)[-1] == "reply" and w.store.item(order["key"])["status"] == "draft"


# words that may mean something else
STOPS = [
    "STOP",
    "Stop, please.",
    "Please stop emailing me",
    "Don't contact us again",
    "Hi\nTake us off your list",
]
NOT_STOPS = [
    "The app never lets me unsubscribe from its reports",
    "Our tool doesn't stop writing to customers after they pay",
    "Your colleague should remove me from the approval step in our app",
]


@pytest.mark.parametrize(("text", "stop"), [*((t, True) for t in STOPS), *((t, False) for t in NOT_STOPS)])
def test_only_a_line_that_says_nothing_else_stops_without_a_reader(text, stop):
    assert bool(checks.STOP.search(text)) is stop and (stop or checks.MAY_STOP.search(text))


@pytest.mark.req("SAFE-01")
async def test_words_that_may_ask_to_stop_go_to_the_owner_when_the_reader_disagrees(folder):  # noqa: F811
    w = World(folder, ScriptedPool(reader=[read()], conversation=[{"text": "Happy to help."}]))
    await w.hear(f"{NOT_STOPS[1]}. How does it work?")
    assert w.store.person("dana")["contact"] == "contactable" and w.mail() == []
    assert w.waiting() == [["may_ask_to_stop"]]


async def test_a_question_about_automatic_replies_is_answered(folder):  # noqa: F811
    w = World(folder, ScriptedPool(reader=[read()], conversation=[{"text": "Happy to help."}]))
    await w.hear("Our automatic reply shows the wrong opening hours. How would you start?")
    assert len(w.mail()) == 1


async def test_a_message_followed_by_an_automatic_one_is_still_answered(folder):  # noqa: F811
    asks = read() | {"questions": ["How does it work?"]}
    pool = ScriptedPool(
        reader=[asks, read("automatic", quote=AWAY)], conversation=[{"text": "Happy to help."}]
    )
    w = World(folder, pool)
    for n, text in enumerate(("How does it work?", AWAY)):
        w.store.record_event(
            f"m{n}", "message.in", {"case": "case-northwind", "person": "dana", "text": text}
        )
    await w.engine.tick()
    assert len(w.mail()) == 1 and "How does it work?" in last_task(w)


async def test_an_automatic_message_with_a_question_is_told_to_the_owner(folder):  # noqa: F811
    asks = read("automatic", quote=AWAY) | {"questions": ["Is it urgent?"]}
    w = World(folder, ScriptedPool(reader=[asks]))
    await w.hear(f"{AWAY} Is it urgent?")
    assert w.mail() == [] and any("Is it urgent?" in t for t in w.told())


# who decides, in any language
@pytest.mark.parametrize(
    "words", ["Ich entscheide das", "La decisión es mía", "C'est moi qui décide, avec Lee"]
)
async def test_who_decides_is_known_in_any_language(folder, words):  # noqa: F811
    me = read("interested", need=NEED, budget="$500", decision_maker={"who": "writer", "words": words})
    w = World(folder, ScriptedPool(reader=[me], conversation=[says("Would [[time:1]] suit you?")]))
    await w.hear(f"{NEED}. $500. {words}.")
    known = json.loads(w.case["facts"])["decision_maker"]
    assert "Dana Reyes" in known and w.case["stage"] == "qualified"
    assert "dana" in memory.meaning(w.store, "northwind", "person", known, "dana")


async def test_a_yes_to_the_offer_never_says_who_decides(folder):  # noqa: F811
    go = "Ja, bitte bestellen"
    pool = ScriptedPool(
        reader=[
            read(need=NEED, budget="$500"),
            read("interested", decision_maker={"who": "writer", "words": go}) | {"accepted_offer": go},
        ],
        conversation=[says("A pilot is [[offer]]. Who decides on this?"), {"text": "Who decides on this?"}],
    )
    w = pilot_world(folder, pool)
    await w.hear(f"What is the pilot? {NEED}. We have $500.")
    await w.approve_all()
    await w.hear(f"{go}.")
    assert "decision_maker" not in json.loads(w.case["facts"]) and decided(w)[-1] == "reply"


# the rest
async def test_the_owner_hears_that_a_booking_is_off_whatever_effect_booked_it(folder):  # noqa: F811
    import yaml

    root = folder / "registries"
    entry = yaml.safe_load((root / "effects/book-call.yaml").read_text(encoding="utf-8"))
    (root / "effects/plan-visit.yaml").write_text(
        yaml.safe_dump(entry | {"id": "plan-visit"}), encoding="utf-8"
    )
    job = yaml.safe_load((root / "jobs/sales.yaml").read_text(encoding="utf-8"))
    job["closing"] |= {"effect": "plan-visit", "what": "a visit from {owner}"}
    (root / "jobs/sales.yaml").write_text(yaml.safe_dump(job, sort_keys=False), encoding="utf-8")
    readings = [
        read("interested", need=NEED, **READY),
        read("interested", time="2027-01-05T10:00:00"),
        read("refusal", quote="we are not going ahead"),
    ]
    w = World(folder, ScriptedPool(reader=readings, conversation=[says("Would [[time:1]] suit you?")]))
    await w.hear(f"{NEED}. We have $500 and I decide.")
    await w.hear("Tuesday at 10:00 works.")
    await w.hear("Sorry, we are not going ahead.")
    assert any("a visit from Alex Morgan, Tuesday 5 January" in t for t in w.told())


async def test_the_case_for_a_yes_taken_back_can_be_passed():
    r = await play(read_cases(["orders-nothing-after-a-no"])[0], robot())
    assert r["passed"], r["problems"]
