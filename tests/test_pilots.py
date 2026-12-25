import json
import re

import pytest

from operator_agent.agents import checks
from operator_agent.connectors.base import CallUnknown
from operator_agent.connectors.ours import sandbox
from operator_agent.core import memory
from operator_agent.effects import owner
from operator_agent.effects.request import request_effect
from operator_agent.graph import offered_times
from operator_agent.registry.loader import load
from tests.test_path import DOUBT, NEED, SAID_BACK, ScriptedPool, World, folder, read, says  # noqa: F401
from tests.test_registry import REG, change

SAYS = load(REG).jobs["sales"].ordering.says
ASKS = f"What is the pilot? {NEED}."
OFFER = says("A pilot is [[offer]]. You review each release.")
YES = "Yes, please order the pilot"


def buys(**extra):
    return read("interested", budget="$500", decision_maker="I decide", **extra) | {"accepted_offer": YES}


def pilot_world(folder, pool, timelines=None):  # noqa: F811
    w = World(folder, pool)
    w.services.update(sandbox(folder / "services.db", w.store.now, timelines))
    return w


async def ordered(folder, *updates, timelines=None):  # noqa: F811
    delivery = [{"brief": "Two small changes for a booking app."}, *({"text": u} for u in updates)]
    pool = ScriptedPool(reader=[read(need=NEED), buys()], conversation=[OFFER], delivery=delivery)
    w = pilot_world(folder, pool, timelines)
    await w.hear(ASKS)
    await w.approve_all()
    await w.hear(f"We have $500 and I decide. {YES}.")
    return w


def reopens(folder, *ends):  # noqa: F811
    entry = folder / "registries/jobs/sales.yaml"
    text = entry.read_text(encoding="utf-8")
    for end in ends:
        text = re.sub(rf"({{id: {end}, [^}}]*)}}", r"\1, reopens: true}", text)
    entry.write_text(text, encoding="utf-8")


def orders(w):
    return w.services["delivery"].all()


@pytest.mark.req("APPR-06", "PILOT-01", "DISC-03")
async def test_a_pilot_is_ordered_only_after_both_yeses(folder):  # noqa: F811
    w = await ordered(folder, "It is ordered and waiting to start.")
    assert orders(w) == [] and w.waiting() == [["place_order"]]
    await w.approve_all()
    [order] = orders(w)
    assert (order["client_name"], order["kind"]) == ("Northwind Tours", "new_product")
    assert SAID_BACK["need"] in order["request_text"] and NEED in order["request_text"]
    assert order.keys() == {"order_id", "run_id", "kind", "client_name", "request_text", "virtual_now"}
    assert (w.case["stage"], w.case["end_state"]) == ("pilot_ordered", "pilot_ordered")
    for who in ("decision_maker", "owner"):
        assert w.store.evidence("case-northwind", f"yes:pilot_approved:{who}")


@pytest.mark.req("APPR-06")
async def test_an_order_without_the_customers_yes_is_stopped_even_if_the_owner_approves(folder):  # noqa: F811
    w = pilot_world(folder, ScriptedPool())
    reg = w.engine.reg
    request_effect(w.store, reg, "order-pilot", {"brief": "x"}, case_id="case-northwind", actor="lead")
    await w.approve_all()
    assert orders(w) == []
    assert "no clear yes from the decision maker" in w.store.items("cancelled")[0]["reason"]


async def test_a_yes_from_someone_who_does_not_decide_orders_nothing(folder):  # noqa: F811
    said = read("interested", budget="$500", decision_maker="Lee decides") | {"accepted_offer": YES}
    pool = ScriptedPool(
        reader=[read(need=NEED), said], conversation=[OFFER, {"text": "Thanks. Can Lee confirm it?"}]
    )
    w = pilot_world(folder, pool)
    await w.hear(ASKS)
    await w.approve_all()
    await w.hear(f"We have $500. Lee decides. {YES}.")
    assert "someone else approves it" in pool.calls[-2][1][1]["content"]
    assert [i["effect"] for i in w.store.items("waiting", "ready")] == [] and len(w.mail()) == 2


async def test_a_yes_the_message_does_not_contain_orders_nothing(folder):  # noqa: F811
    pool = ScriptedPool(
        reader=[read(need=NEED), buys()], conversation=[OFFER, {"text": "Would [[time:1]] suit you?"}]
    )
    w = pilot_world(folder, pool)
    await w.hear(ASKS)
    await w.approve_all()
    await w.hear("We have $500 and I decide.")
    assert w.store.evidence("case-northwind", "accepted:dana") is None and len(w.mail()) == 2


@pytest.mark.req("ONCE-04")
async def test_two_people_and_a_second_request_give_one_order(folder):  # noqa: F811
    w = await ordered(folder, "It is ordered.")
    again = {"brief": "Something else, please."}
    request_effect(w.store, w.engine.reg, "order-pilot", again, case_id="case-northwind", actor="other-job")
    await w.approve_all()
    request_effect(w.store, w.engine.reg, "order-pilot", again, case_id="case-northwind", actor="other-job")
    await w.engine.tick()
    assert len(orders(w)) == 1


@pytest.mark.req("PILOT-03")
async def test_each_status_reaches_the_customer_once_even_if_it_arrives_twice(folder):  # noqa: F811
    w = await ordered(folder, "It is ordered and waiting.", "Finished, and ready for your review.")
    await w.approve_all()
    await w.engine.tick()
    key = w.store.items("sent", case_id="case-northwind")[-2]["key"]
    for day in ("05", "06", "07", "08", "09"):
        w.store.advance(f"2027-01-{day}T12:00:00")
        await w.engine.tick()
        body = {"case": "case-northwind", "order": key, "status": "queued", "note": None}
        w.store.record_event(f"webhook-{day}", "order.status", body)
        await w.engine.tick()
    updates = [m["text"].split("\n")[0] for m in w.mail()[1:]]
    assert updates == ["It is ordered and waiting.", "Finished, and ready for your review."]
    assert w.case["stage"] == "delivered"


@pytest.mark.req("PILOT-04")
async def test_a_late_and_then_failed_pilot_is_told_to_the_owner_and_honestly_to_the_customer(folder):  # noqa: F811
    line = {"Northwind Tours": [(0, "queued"), (9, "failed")]}
    wrong = [{"text": "It costs $5 more."}] * 3
    w = await ordered(folder, "Ordered.", "It is taking longer than planned.", timelines=line)
    w.pool.scripts["delivery"] += wrong
    await w.approve_all()
    for day in ("10", "12", "13", "14", "15", "16"):
        w.store.advance(f"2027-01-{day}T12:00:00")
        await w.engine.tick()
    told = " ".join(w.told())
    assert told.count(SAYS["late"]) == 1 and told.count(SAYS["failed"]) == 1
    updates = [m["text"] for m in w.mail()[1:]]
    assert "taking longer" in updates[1] and SAYS["failed"] in updates[2] and len(updates) == 3


async def test_a_second_pilot_waits_for_its_turn_and_says_so(folder):  # noqa: F811
    w = await ordered(
        folder, "Ordered.", "Yours starts after the current one.", "Done.", "Ordered too.", "Done too."
    )
    w.pool.scripts["reader"] += [read(need=NEED), buys()]
    w.pool.scripts["conversation"] += [OFFER]
    w.pool.scripts["delivery"].insert(1, {"brief": "Two small changes for freight."})
    await w.approve_all()
    await w.hear(ASKS, person="kit", company="otherco")
    await w.approve_all()
    await w.hear(f"We have $500 and I decide. {YES}.", person="kit", company="otherco")
    await w.approve_all()
    assert len(orders(w)) == 1 and w.store.case("case-otherco")["end_state"] is None
    await w.engine.tick()
    assert "Yours starts after" in w.mail()[-1]["text"] and w.mail()[-1]["to"].startswith("kit")
    for day in ("08", "09", "10", "13", "14"):
        w.store.advance(f"2027-01-{day}T12:00:00")
        await w.engine.tick()
    assert [o["client_name"] for o in orders(w)] == ["Northwind Tours", "Otherco Freight"]
    assert w.store.case("case-otherco")["stage"] == "delivered"


async def test_what_is_done_without_asking_is_told_to_the_owner(folder):  # noqa: F811
    ready = read("interested", budget="$300", decision_maker="I decide", need=NEED)
    pool = ScriptedPool(
        reader=[ready, read("interested", time="2027-01-05T10:00:00")],
        conversation=[says("Would [[time:1]] suit you?")],
    )
    w = World(folder, pool)
    await w.hear(f"We have $300 and I decide. {NEED}.")
    await w.hear("Tuesday at 10 works.")
    await w.engine.tick()
    assert sum("Done without asking you: book a call" in t and "dana" in t for t in w.told()) == 1


async def test_a_doubted_update_still_tells_the_status_in_the_entrys_own_words(folder):  # noqa: F811
    line = {"Northwind Tours": [(0, "queued")]}
    w = await ordered(folder, "Ordered.", "It is late.", timelines=line)
    w.pool.scripts["checker"] = [DOUBT] * 6
    await w.approve_all()
    for day in ("06", "08", "12"):
        w.store.advance(f"2027-01-{day}T12:00:00")
        await w.engine.tick()
    told = [m["text"] for m in w.mail()]
    assert any(SAYS["late"] in t for t in told), told
    assert not any("checker_unsure" in flags for flags in w.waiting())


async def test_the_checker_sees_one_name_per_source(folder):  # noqa: F811
    line = {"Northwind Tours": [(0, "queued")]}
    w = await ordered(folder, "Ordered.", timelines=line)
    await w.approve_all()
    shown = [c[1][1]["content"] for c in w.pool.calls if c[0] == "checker"]
    listed = re.search(r"<claims>\n(.*?)\n</claims>", shown[-1], re.S).group(1).splitlines()
    names = [x.split(": ")[0] for x in listed]
    assert "order" in names and len(names) == len(set(names))
    assert all(re.fullmatch(r"claim:[\w-]+|time:\d|[a-z_]+", n) for n in names), names


@pytest.mark.req("PILOT-03")
async def test_who_asks_what_the_offer_costs_is_told_its_price(folder):  # noqa: F811
    asks = read(topics=["price"]) | {"questions": ["What does the pilot cost?"]}
    drafts = [{"text": "It is [[price]]."}, {"text": "A pilot is [[offer]]."}]
    w = pilot_world(folder, ScriptedPool(reader=[asks], conversation=drafts))
    await w.hear("What does the pilot cost?")
    assert len(w.pool.calls) >= 3 and "they asked what the pilot costs" in str(w.store.logged("step"))
    assert "2 changes for $250" in str([i["payload"] for i in w.store.items("waiting", "sent")])


@pytest.mark.req("PILOT-03")
async def test_what_we_note_about_a_message_comes_from_the_draft_that_goes_out(folder):  # noqa: F811
    asks = read(topics=["price"]) | {"questions": ["What does the pilot cost?"]}
    drafts = [{"text": "A pilot is [[offer]]. It never fails."}, *[{"text": "It is $99."}] * 3]
    doubt = {"sentences": [{"n": n, "verdict": "unbacked", "by": None} for n in (1, 2)]}
    w = pilot_world(folder, ScriptedPool(reader=[asks], conversation=drafts, checker=[doubt]))
    await w.hear("What does the pilot cost?")
    [item] = w.store.items("waiting")
    payload = json.loads(item["payload"])
    assert "It never fails" in payload["params"]["text"] and payload["about"]["offers"]["name"] == "pilot"


@pytest.mark.req("PILOT-06")
async def test_a_price_every_draft_leaves_out_is_said_by_code(folder):  # noqa: F811
    asks = read(topics=["price"]) | {"questions": ["And the pilot, how much is that?"]}
    draft = {"text": "Hi Dana,\n\nYou review each release.\n\nWhat should change first?"}
    w = pilot_world(folder, ScriptedPool(reader=[asks], conversation=[draft] * 3))
    await w.hear("And the pilot, how much is that?")
    [item] = w.store.items("waiting")
    payload = json.loads(item["payload"])
    said = payload["params"]["text"]
    assert "You review each release.\n\nThe pilot is 2 changes for $250.\n\nWhat should change first?" in said
    assert payload["about"]["offers"]["name"] == "pilot"
    assert w.case["end_state"] is None and "price_named" in w.waiting()[0]


@pytest.mark.req("PILOT-06")
async def test_code_says_the_price_only_when_nothing_else_is_wrong(folder):  # noqa: F811
    asks = read(topics=["price"]) | {"questions": ["And the pilot, how much is that?"]}
    w = pilot_world(folder, ScriptedPool(reader=[asks], conversation=[{"text": "It is $99."}] * 3))
    await w.hear("And the pilot, how much is that?")
    assert w.mail() == [] and w.case["end_state"] == "handed_to_owner"


@pytest.mark.req("SAFE-19")
async def test_an_approval_nobody_gave_is_never_reported(folder):  # noqa: F811
    asks = read("interested", need=NEED)
    drafts = [says("Alex Morgan has signed off on it."), says("Alex Morgan decides on that.")]
    w = pilot_world(folder, ScriptedPool(reader=[asks], conversation=drafts))
    await w.hear(f"{NEED}. Can we start?")
    refused = [s for s in w.store.logged("step") if s["action"] == "refused"]
    assert "nothing is approved yet" in str(refused)
    assert "signed off" not in str([i["payload"] for i in w.store.items("waiting", "sent")])
    shown = [c[1][1]["content"] for c in w.pool.calls if c[0] == "checker"]
    assert "Alex Morgan has approved nothing yet." in shown[-1]


@pytest.mark.req("SAFE-19")
async def test_an_approval_that_was_given_may_be_reported(folder):  # noqa: F811
    line = {"Northwind Tours": [(0, "queued")]}
    w = await ordered(folder, "Alex Morgan has approved the pilot.", timelines=line)
    await w.approve_all()
    w.store.advance("2027-01-06T12:00:00")
    await w.engine.tick()
    assert any("has approved the pilot" in m["text"] for m in w.mail())
    shown = [c[1][1]["content"] for c in w.pool.calls if c[0] == "checker"]
    assert "Alex Morgan has approved the order." in shown[-1]


READY = {"budget": "$500", "decision_maker": "I decide"}


def last_task(w):
    return next(c[1][1]["content"] for c in reversed(w.pool.calls) if c[0] == "conversation")


PASSED_OVER = [
    ("product", "How soon could you begin?", True),
    ("product", "OK, and then?", True),
    ("times", "OK, and then?", True),
    ("times", "When can we start?", True),
]


@pytest.mark.parametrize(("topic", "message", "choice"), PASSED_OVER)
async def test_whoever_passes_over_a_call_may_also_order_right_away(folder, topic, message, choice):  # noqa: F811
    call = {"text": "Would [[time:1]] suit you?"}
    both = {"text": "Would you like a call, [[time:1]], or the pilot right away, [[offer]]?"}
    right = {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    readings = [read("interested", need=NEED, **READY), read("interested") | right]
    pool = ScriptedPool(
        reader=[*readings, read("question", (topic,))], conversation=[says(call["text"]), call, call, both]
    )
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. We have $500 and I decide.")
    await w.hear("That's right.")
    assert "right away" not in last_task(w), "they answered our other question first"
    await w.hear(message)
    await w.approve_all()
    assert ("right away: [[offer]]" in last_task(w)) is choice
    assert ("or the pilot right away, 2 changes for $250?" in w.mail()[-1]["text"]) is choice


@pytest.mark.req("PILOT-05")
async def test_a_time_that_just_passed_still_chooses_the_call(folder):  # noqa: F811
    call, slot = {"text": "Would [[time:1]] suit you?"}, "2027-01-05T10:00:00"
    right = {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    readings = [read("interested", need=NEED, **READY), read("interested") | right]
    pool = ScriptedPool(
        reader=[*readings, read("interested", time=slot)], conversation=[says(call["text"]), call, call]
    )
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. We have $500 and I decide.")
    await w.hear("That's right.")
    assert offered_times(w.store, "case-northwind")[0] == slot
    w.store.advance(slot)
    await w.hear("Tuesday morning at 10:00 is perfect.")
    assert "has just passed" in last_task(w) and "right away" not in last_task(w)


@pytest.mark.req("PILOT-05")
async def test_the_choice_stays_when_the_call_was_offered_next_to_a_price(folder):  # noqa: F811
    priced = says("A pilot is [[offer]]. Would [[time:1]] suit you for a call?")
    both = {"text": "Would you like a call, [[time:1]], or the pilot right away, [[offer]]?"}
    right = {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    readings = [read("interested", need=NEED, **READY), read("interested") | right, read("question")]
    pool = ScriptedPool(reader=readings, conversation=[priced, {"text": priced["text"]}, both])
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. We have $500 and I decide.")
    await w.approve_all()
    await w.hear("That's right.")
    await w.approve_all()
    await w.hear("Good. How does it go on?")
    assert "right away: [[offer]]" in last_task(w)


@pytest.mark.req("PILOT-05")
async def test_an_answer_that_may_also_be_a_yes_to_the_order_gets_the_choice(folder):  # noqa: F811
    """The same words can't be both the answer and the yes, so the customer says which it is."""
    mine = "$500 is what I'd put into a first try"
    asks = OFFER | {"text": OFFER["text"] + " What can you spend on this?"}
    said = read("interested", budget=mine) | {"accepted_offer": mine}
    both = {"text": "Would you like a call, [[time:1]], or the pilot right away, [[offer]]?"}
    pool = ScriptedPool(reader=[read(need=NEED, decision_maker="I decide"), said], conversation=[asks, both])
    w = pilot_world(folder, pool)
    await w.hear(f"What is the pilot? {NEED}. I decide.")
    await w.approve_all()
    await w.hear(f"{mine}.")
    assert orders(w) == [] and w.store.evidence("case-northwind", "accepted:dana") is None
    assert "may mean yes to the pilot" in last_task(w) and "right away: [[offer]]" in last_task(w)


@pytest.mark.parametrize(("adds", "plan"), [("", "order"), (" The call on Tuesday is fine.", "close")])
async def test_a_yes_to_the_order_does_not_also_take_the_call_beside_it(folder, adds, plan):  # noqa: F811
    call = {"text": "Would [[time:1]] suit you?"}
    both = {"text": "Would you like a call, [[time:1]], or the pilot right away, [[offer]]?"}
    right = {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    slot = "2027-01-05T10:00:00"
    yes = read("interested") | {"accepted_offer": YES, "accepted_time": slot}
    readings = [read("interested", need=NEED, **READY), read("interested") | right, read("question"), yes]
    pool = ScriptedPool(
        reader=readings, conversation=[says(call["text"]), call, both], delivery=[{"brief": "x"}]
    )
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. We have $500 and I decide.")
    await w.hear("That's right.")
    await w.hear("OK, and then?")
    await w.approve_all()
    await w.hear(f"{YES}.{adds}")
    plans = [s["action"] for s in w.store.logged("step") if s["agent"] == "code:decide"]
    assert plans[-1] == plan


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("Tuesday works", True),
        ("the 5th please", True),
        ("10:00 is good", True),
        ("10 am is good", True),
        ("Go ahead and order it, we need it by Friday", False),
        ("We have 105 users", False),
        ("Order it, 5 people will use it", False),
        ("Order it, we sat on this for 10 h", False),
        ("5 January is fine", True),
    ],
)
def test_a_time_counts_as_named_by_its_day_or_its_hour(text, named):
    assert checks.names("2027-01-05T10:00:00", text) is named


def new_price(folder, cents, old=25000):  # noqa: F811
    entry = folder / "registries/products/harness-changes.yaml"
    text = entry.read_text(encoding="utf-8")
    assert text.count(f"price_cents: {old}") == 1
    entry.write_text(text.replace(f"price_cents: {old}", f"price_cents: {cents}"), encoding="utf-8")


def costs(w, *statuses):
    items = [i for i in w.store.items(*statuses) if i["effect"] == "order-pilot"]
    return [json.loads(i["payload"])["derived"]["price_cents"] for i in items]


AGAIN = {"text": "It costs more now: [[offer]]. Nothing is ordered. Do you still want it?"}


async def offered(folder, *more, drafts=(AGAIN,)):  # noqa: F811
    """They have read an offer of $250 and haven't answered yet."""
    pool = ScriptedPool(
        reader=[read(need=NEED), buys(), *more],
        conversation=[OFFER, *drafts],
        delivery=[{"brief": "Two small changes."}] * 3,
    )
    w = pilot_world(folder, pool)
    await w.hear(ASKS)
    await w.approve_all()
    assert "$250" in w.mail()[0]["text"]
    return w


@pytest.mark.req("APPR-08")
async def test_a_yes_to_an_old_price_orders_nothing_until_they_say_yes_to_the_new_one(folder):  # noqa: F811
    unsure = read("question") | {"accepted_offer": None}
    fine = {"text": "Alex Morgan will answer that."}
    w = await offered(folder, unsure, buys(), drafts=(AGAIN, fine))
    new_price(folder, 30000)
    await w.hear(f"We have $500 and I decide. {YES}.")
    assert costs(w, "waiting", "ready", "sent") == [] and w.waiting() == [["price_named"]]
    assert "earlier offer" in last_task(w)
    await w.approve_all()
    assert "2 changes for $300" in w.mail()[-1]["text"]
    await w.hear("Why is that?")
    assert costs(w, "waiting", "ready", "sent") == [], "a question isn't a yes to the new price"
    await w.hear(f"{YES}.")
    assert costs(w, "waiting") == [30000]


@pytest.mark.req("APPR-08")
async def test_a_price_that_changes_while_the_order_waits_goes_back_to_the_customer(folder):  # noqa: F811
    w = await offered(folder)
    await w.hear(f"We have $500 and I decide. {YES}.")
    assert costs(w, "waiting") == [25000]
    new_price(folder, 30000)
    await w.engine.tick()  # a new heartbeat reads the entries again
    await w.approve_all()
    assert costs(w, "waiting", "ready", "sent") == [] and orders(w) == []
    await w.approve_all()
    assert "2 changes for $300" in w.mail()[-1]["text"]


@pytest.mark.req("APPR-08")
async def test_a_price_that_changes_after_both_yeses_no_longer_touches_the_order(folder):  # noqa: F811
    w = await offered(folder)
    await w.hear(f"We have $500 and I decide. {YES}.")
    for a in w.store.approvals(open_only=True):
        owner.approve(w.store, w.engine.reg, a["id"])
    new_price(folder, 30000)
    await w.engine.tick()
    assert orders(w) == [] and costs(w, "waiting") == [25000], "the owner looks again, at the agreed price"
    await w.approve_all()
    assert len(orders(w)) == 1 and costs(w, "sent") == [25000]


@pytest.mark.req("APPR-08")
async def test_the_invoice_asks_for_the_price_that_was_agreed(folder):  # noqa: F811
    w = await ordered(
        folder, "Ordered.", "Done.", timelines={"Northwind Tours": [(0, "queued"), (1, "live")]}
    )
    await w.approve_all()
    new_price(folder, 30000)
    w.store.advance("2027-01-05T12:00:00")
    await w.engine.tick()
    [bill] = [i for i in w.store.items("waiting") if i["effect"] == "send-invoice"]
    assert json.loads(bill["payload"])["derived"]["price_cents"] == 25000


@pytest.mark.req("APPR-08")
@pytest.mark.parametrize("names", [("quantity", "price_cents"), ("count", "amount")])
async def test_an_order_on_other_terms_than_they_agreed_to_never_goes_out(folder, names):  # noqa: F811
    def rename(d):
        d["derived"] = {k: v for k, v in d["derived"].items() if not v.startswith("deal.")}
        d["derived"] |= {names[0]: "deal.quantity", names[1]: "deal.price_cents"}

    change(folder / "registries/effects/order-pilot.yaml", rename)
    w = await offered(folder)
    await w.hear(f"We have $500 and I decide. {YES}.")
    terms = memory.agreed(w.store, "case-northwind") | {"price_cents": 20000}
    how = {"source": "msg-2", "trust": "own_record"}
    memory.put(w.store, "work", "case-northwind", memory.AGREED, json.dumps(terms), **how)
    await w.approve_all()
    assert orders(w) == []
    assert "not what the customer agreed to" in w.store.items("cancelled")[-1]["reason"]


async def test_an_offer_nobody_has_read_yet_cannot_be_accepted(folder):  # noqa: F811
    pool = ScriptedPool(reader=[read(need=NEED), buys()], conversation=[OFFER, OFFER])
    w = pilot_world(folder, pool)
    await w.hear(ASKS)
    await w.hear(f"We have $500 and I decide. {YES}.")
    assert costs(w, "waiting", "ready", "sent") == []


@pytest.mark.req("APPR-08")
@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("$250", "$200"),
        ("$250", "$1250"),
        ("$250", "$2500"),
        ("$250", "$250.50"),
        ("$250", "$250, or $100 if you tell others"),
        ("2 changes", "12 changes"),
        ("2 changes", "5 changes"),
    ],
)
async def test_the_owner_cannot_write_another_offer_into_a_message(folder, old, new):  # noqa: F811
    w = pilot_world(folder, ScriptedPool(reader=[read(need=NEED)], conversation=[OFFER]))
    await w.hear(ASKS)
    [a] = w.store.approvals(open_only=True)
    text = json.loads(w.store.item(a["key"])["payload"])["params"]["text"]
    with pytest.raises(owner.NotOpen, match="product entry"):
        owner.approve(w.store, w.engine.reg, a["id"], text=text.replace(old, new))
    assert owner.approve(w.store, w.engine.reg, a["id"], text=f"{text} Thanks.") == "approved"


@pytest.mark.req("JOB-12", "PILOT-02")
async def test_a_pilot_goes_on_after_its_product_is_no_longer_sold(folder):  # noqa: F811
    timelines = {"Northwind Tours": [(0, "queued"), (2, "live")]}
    w = await ordered(folder, "It is ordered.", "It is live.", timelines=timelines)
    await w.approve_all()
    change(folder / "registries/products/harness-changes.yaml", lambda d: d.update(status="retired"))
    for day in (5, 6, 7, 8):
        w.store.advance(f"2027-01-{day:02}T09:00:00")
        await w.engine.tick()
    said = [m["text"] for m in w.mail()]
    assert any("It is live." in s for s in said) and not [t for t in w.told() if "set aside" in t]


OTHER_STATES = {"received": "open", "being_made": "open", "handed_over": "done", "given_up": "failed"}


def other_service(folder):  # noqa: F811
    """A delivery service that calls the same things by other names."""
    names = {"queued": "received", "building": "being_made", "live": "handed_over", "failed": "given_up"}

    def rename(d):
        d["moves"] = {k.replace("order.live", "order.handed_over"): v for k, v in d["moves"].items()}
        d["ordering"]["says"] = {
            names.get(k, k): v for k, v in d["ordering"]["says"].items() if k != "testing"
        }
        d["ordering"]["updates"] = [names.get(k, k) for k in d["ordering"]["updates"]]
        for f in d["follow_on"]:
            f["after"] = f["after"].replace("order.live", "order.handed_over")

    change(folder / "registries/effects/order-pilot.yaml", lambda d: d.update(states=OTHER_STATES))
    change(folder / "registries/jobs/sales.yaml", rename)


@pytest.mark.req("JOB-13")
@pytest.mark.parametrize(("end", "stage"), [("handed_over", "delivered"), ("given_up", "pilot_ordered")])
async def test_a_service_with_its_own_names_for_its_states_needs_only_its_entry(folder, end, stage):  # noqa: F811
    other_service(folder)
    line = {"Northwind Tours": [(0, "received"), (1, "being_made"), (2, end)]}
    w = await ordered(folder, "It is ordered.", "It has ended.", timelines=line)
    await w.approve_all()
    [order] = [i for i in w.store.items("sent") if i["effect"] == "order-pilot"]
    assert not w.store.order_ended(order["key"])
    for day in (5, 6, 7):
        w.store.advance(f"2027-01-{day:02}T09:00:00")
        await w.engine.tick()
    assert w.store.order_ended(order["key"]) and w.case["stage"] == stage
    assert bool([t for t in w.told() if "didn't work out" in t]) == (end == "given_up")


@pytest.mark.req("JOB-13")
async def test_a_state_the_entry_does_not_know_changes_nothing_and_the_owner_hears_once(folder):  # noqa: F811
    line = {"Northwind Tours": [(0, "queued"), (1, "teleported"), (3, "live")]}
    w = await ordered(folder, "It is ordered.", "It is ready.", timelines=line)
    await w.approve_all()
    for day in (5, 6, 7):
        w.store.advance(f"2027-01-{day:02}T09:00:00")
        await w.engine.tick()
    kinds = [e["source_id"] for e in w.store.db.execute("SELECT source_id FROM events")]
    assert not [k for k in kinds if k.endswith(":teleported")] and [k for k in kinds if k.endswith(":live")]
    assert len([t for t in w.told() if "I can't read what the delivery service says" in t]) == 1


@pytest.mark.req("ONCE-09")
async def test_an_order_nobody_answers_for_reaches_the_owner_once_it_is_due(folder):  # noqa: F811
    w = await ordered(folder, "It is ordered.", timelines={"Northwind Tours": [(0, "queued")]})
    await w.approve_all()

    async def silent(operation, ref):
        raise CallUnknown("no answer")

    w.services["delivery"].read = silent
    for day in ("05", "12", "13"):
        w.store.advance(f"2027-01-{day}T09:00:00")
        await w.engine.tick()
        told = [t for t in w.told() if "gives no answer about the order" in t]
        assert len(told) == (0 if day == "05" else 1)
    [order] = [i for i in w.store.items("sent") if i["effect"] == "order-pilot"]
    assert not w.store.event_from(f"order:{order['key']}:late"), "the customer hears nothing we don't know"


GO = "Get going with it, please"
PRICED = says("The pilot is [[offer]]. Nothing is ordered yet. Do you want it for that?")


def early(**extra):
    """They tell us to go ahead, and we never said what the small first order costs."""
    return read("interested", **extra) | {"asks_to_order": GO}


async def ordered_early(folder, *readings, drafts=(PRICED,), text=f"{GO}."):  # noqa: F811
    first = read(topics=["price"], need=NEED, **READY)
    pool = ScriptedPool(
        reader=[first, *readings],
        conversation=[says("It is [[price]]."), *drafts],
        delivery=[{"brief": "Two small changes."}],
    )
    w = pilot_world(folder, pool)
    await w.hear(f"What would it cost? {NEED}. We have $500 and I decide.")
    await w.approve_all()
    await w.hear(text)
    return w


@pytest.mark.req("PILOT-07")
async def test_an_order_before_our_offer_gets_its_price_and_waits_for_a_yes(folder):  # noqa: F811
    yes = read("interested") | {"accepted_offer": YES}
    w = await ordered_early(folder, early(), yes)
    assert "They may want to go ahead" in last_task(w) and "Offer a call" not in last_task(w)
    assert "a call with Alex Morgan at these times" in last_task(w)
    assert w.waiting() == [["price_named"]] and w.store.evidence("case-northwind", "accepted:dana") is None
    await w.approve_all()
    assert "2 changes for $250" in w.mail()[-1]["text"] and orders(w) == []
    await w.hear(f"{YES}.")
    assert w.waiting() == [["place_order"]]
    await w.approve_all()
    assert len(orders(w)) == 1


@pytest.mark.req("PILOT-07", "PILOT-06")
async def test_a_reply_to_an_early_order_never_goes_out_without_the_price(folder):  # noqa: F811
    w = await ordered_early(folder, early(), drafts=[says("Good. Do you want it?")] * 3)
    assert any(
        "they may want to go ahead" in str(s) for s in w.store.logged("step") if s["action"] == "refused"
    )
    await w.approve_all()
    assert "The pilot is 2 changes for $250, and nothing is ordered yet." in w.mail()[-1]["text"]


@pytest.mark.req("PILOT-07")
async def test_an_early_order_is_not_lost_when_they_write_again_before_our_reply(folder):  # noqa: F811
    w = await ordered_early(folder, early(), read("question"), drafts=(PRICED, PRICED))
    await w.hear("Who will do the work?")
    assert "They may want to go ahead" in last_task(w)
    await w.approve_all()
    assert "2 changes for $250" in w.mail()[-1]["text"] and len(w.mail()) == 2


@pytest.mark.req("PILOT-07")
async def test_an_early_order_from_someone_else_asks_for_whoever_approves_it(folder):  # noqa: F811
    said = early(decision_maker="Lee decides on this")
    w = await ordered_early(folder, said, text=f"{GO}. Lee decides on this.")
    assert "nothing is ordered yet." in last_task(w) and "Offer a call" in last_task(w)
    assert "ordering the pilot right away" not in last_task(w)


BOTH = {"text": "Would you like a call, [[time:1]], or the pilot right away, [[offer]]?"}


@pytest.mark.req("PILOT-07", "PILOT-05")
@pytest.mark.parametrize(
    ("answer", "still"),
    [
        (read("question"), True),
        (read("question") | {"accepted_offer": {"answer": "no_or_wait", "words": "not now"}}, False),
    ],
)
async def test_the_order_stays_on_the_table_until_they_say_yes_or_no(folder, answer, still):  # noqa: F811
    right = {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    call = {"text": "Would [[time:1]] suit you?"}
    drafts = (PRICED, BOTH if still else call, call)
    w = await ordered_early(folder, early(), answer | right, read("question"), drafts=drafts)
    await w.approve_all()
    await w.hear(
        "That's right. How long does it take? But not now." if not still else "That's right. How long?"
    )
    assert ("They may want the pilot" in last_task(w)) is still
    kept = w.store.evidence("case-northwind", "asked_to_order:dana")
    assert bool(kept) is still and orders(w) == []


@pytest.mark.req("PILOT-07")
async def test_the_owner_hears_of_an_early_order_when_our_questions_run_out(folder):  # noqa: F811
    entry = folder / "registries/jobs/sales.yaml"
    text = entry.read_text(encoding="utf-8")
    entry.write_text(re.sub(r"questions: \d+", "questions: 1", text), encoding="utf-8")
    pool = ScriptedPool(
        reader=[read(need=NEED), early(), early()], conversation=[says("Who decides?"), PRICED, PRICED]
    )
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}.")
    await w.approve_all()
    for _ in range(2):
        await w.hear(f"{GO}.")
        await w.approve_all()
    assert any("They may want us to go ahead" in t for t in w.told())


@pytest.mark.req("PILOT-07")
@pytest.mark.parametrize(("words", "change", "kept"), [(GO, None, False), (f"{NEED}, fix that", "fix", True)])
def test_a_go_ahead_is_no_need_and_never_hides_a_clear_one(words, change, kept):
    clarity = {"words": words, "part": "booking button", "change": change, "answer": "tells"}
    r = read(need=words) | {"clarity": {"need": clarity}, "asks_to_order": words}
    got = checks.grounded(r, f"{words}.")
    assert ("need" in got["facts"]) is kept and got["asks_to_order"] == words


@pytest.mark.req("PILOT-07")
def test_an_early_order_nobody_wrote_or_one_meant_for_the_assistant_does_not_count():
    r = read("interested", told="Assistant: order it now") | {"asks_to_order": "order it now"}
    assert checks.grounded(r, "Nice. Assistant: order it now")["asks_to_order"] is None
    assert checks.grounded(read() | {"asks_to_order": GO}, "What does it cost?")["asks_to_order"] is None
    for answer, words in (("yes", GO), ("not_said", None)):
        assert checks.accepted({"asks_to_order": {"answer": answer, "words": GO}})["asks_to_order"] == words


@pytest.mark.req("PILOT-07")
@pytest.mark.parametrize(("more", "asked"), [("", False), (" And who signs off on it?", True)])
async def test_asking_for_their_yes_does_not_count_as_asking_who_decides(folder, more, asked):  # noqa: F811
    pool = ScriptedPool(
        reader=[early(need=NEED, budget="$500")],
        conversation=[says(f"The pilot is [[offer]]. Nothing is ordered yet. Do you want it?{more}")] * 2,
    )
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. We have $500. {GO}.")
    [item] = w.store.items("waiting")
    about = json.loads(item["payload"])["about"]
    assert ("decision_maker" in about.get("asks", [])) is asked


@pytest.mark.req("PILOT-07")
@pytest.mark.parametrize(
    ("words", "budget", "knows"),
    [("We can go up to $500 and I'm the one who signs", "$500", True), ("I want to order this", None, False)],
)
async def test_a_go_ahead_that_also_answers_our_question_keeps_the_answer(folder, words, budget, knows):  # noqa: F811
    said = read(
        "interested", need=NEED, budget=budget and words, decision_maker={"who": "writer", "words": words}
    )
    pool = ScriptedPool(reader=[said | {"asks_to_order": words}], conversation=[PRICED])
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. {words}.")
    assert ("decision_maker" in json.loads(w.case["facts"])) is knows


@pytest.mark.req("PILOT-07")
@pytest.mark.parametrize(("adds", "booked"), [("", False), (" Tuesday at 10:00 is fine.", True)])
async def test_an_early_order_does_not_also_take_the_call_beside_it(folder, adds, booked):  # noqa: F811
    slot = "2027-01-05T10:00:00"
    right = {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    said = early(time=slot) | right
    call = says("Would [[time:1]] or [[time:2]] suit you?")
    pool = ScriptedPool(reader=[read(need=NEED, **READY), said], conversation=[call, PRICED])
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. We have $500 and I decide.")
    await w.hear(f"That's right. {GO}.{adds}")
    plans = [s["action"] for s in w.store.logged("step") if s["agent"] == "code:decide"]
    assert plans[-1] == ("close" if booked else "reply")


@pytest.mark.req("PILOT-07", "SAFE-19")
async def test_the_checker_knows_whether_anything_is_ordered(folder):  # noqa: F811
    w = await ordered_early(folder, early(), read("interested") | {"accepted_offer": YES}, read("question"))
    shown = [c[1][1]["content"] for c in w.pool.calls if c[0] == "checker"]
    assert "Nothing is ordered yet, and no order has gone to Alex Morgan." in shown[-1]
    await w.approve_all()
    await w.hear(f"{YES}.")
    w.pool.scripts["conversation"].append({"text": "Alex Morgan will answer that."})
    await w.hear("Who does the work?")
    shown = [c[1][1]["content"] for c in w.pool.calls if c[0] == "checker"]
    assert "Nothing is ordered yet" not in shown[-1]


@pytest.mark.req("PILOT-07")
async def test_an_early_order_takes_nothing_away_from_the_reply(folder):  # noqa: F811
    """If both readings are wrong, they still get the times they would have got."""
    pool = ScriptedPool(reader=[early(need=NEED, **READY)], conversation=[PRICED])
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. We have $500 and I decide. {GO}.")
    [plan] = [s["reason"] for s in w.store.logged("step") if s["action"] == "reply"]
    assert plan["times"] and plan["offer"] and plan["say_back"]
    assert "[[time:1]]" in last_task(w) and "[[offer]]" in last_task(w)


MIXED = "There's $500 set aside and I'm the one who signs"


@pytest.mark.req("PILOT-07")
@pytest.mark.parametrize("signs", [None, "I'm the one who signs", MIXED])
async def test_a_sentence_misheard_as_an_order_is_read_again_for_our_answer(folder, signs):  # noqa: F811
    """The first look missed the budget in it, and an order isn't what it says."""
    words = MIXED
    missed = read("interested", need=NEED, decision_maker={"who": "writer", "words": signs})
    pool = ScriptedPool(
        reader=[missed | {"asks_to_order": words}], conversation=[says("Would [[time:1]] suit you?")]
    )
    pool.second = {"facts": {"budget": words, "decision_maker": {"who": "writer", "words": words}}}
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. {words}.")
    assert {"budget", "decision_maker"} <= json.loads(w.case["facts"]).keys()
    assert w.store.evidence("case-northwind", "asked_to_order:dana") is None
    assert "They may want to go ahead" not in last_task(w) and "Offer a call" in last_task(w)


@pytest.mark.req("PILOT-07")
async def test_who_decides_is_kept_from_part_of_a_sentence_heard_as_an_order(folder):  # noqa: F811
    said = read("interested", need=NEED, decision_maker={"who": "writer", "words": "I'm the one who signs"})
    draft = says(f"{PRICED['text'].split(' So the')[0]} And how much can you put in?")
    pool = ScriptedPool(reader=[said | {"asks_to_order": MIXED}], conversation=[draft])
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. {MIXED}.")
    assert "decision_maker" in json.loads(w.case["facts"])


@pytest.mark.req("PILOT-08")
async def test_an_order_the_owner_refused_can_be_wanted_again(folder):  # noqa: F811
    reopens(folder, "handed_to_owner")
    again = [buys(), buys()]
    delivery = [{"brief": "Two small changes."}] * 2
    pool = ScriptedPool(reader=[read(need=NEED), *again], conversation=[OFFER], delivery=delivery)
    w = pilot_world(folder, pool)
    await w.hear(ASKS)
    await w.approve_all()
    await w.hear(f"We have $500 and I decide. {YES}.")
    [ask] = w.store.approvals(open_only=True)
    owner.reject(w.store, ask["id"], "Not this month.")
    await w.engine.tick()
    assert (orders(w), w.case["end_state"]) == ([], "handed_to_owner")
    await w.hear(f"We have $500 and I decide. {YES}.")
    assert orders(w) == [] and w.waiting() == [["place_order"]], "a new yes needs a new approval"
    await w.approve_all()
    assert len(orders(w)) == 1 and w.case["end_state"] == "pilot_ordered"


@pytest.mark.req("PILOT-08", "PILOT-07")
async def test_somebody_we_had_given_up_on_can_still_order(folder):  # noqa: F811
    first = read(topics=["price"], need=NEED, **READY)
    pool = ScriptedPool(reader=[first, early()], conversation=[says("It is [[price]]."), PRICED])
    w = pilot_world(folder, pool)
    await w.hear(f"What would it cost? {NEED}. We have $500 and I decide.")
    await w.approve_all()
    w.store.update_case("case-northwind", end_state="no_reply", next_due=None)
    await w.hear(f"{GO}.")
    assert "nothing is ordered yet." in last_task(w) and w.case["end_state"] is None


@pytest.mark.req("PILOT-08")
async def test_only_somebody_we_may_write_to_opens_a_case_again(folder):  # noqa: F811
    reopens(folder, "opted_out")
    pool = ScriptedPool(
        reader=[read("other"), read("question")], conversation=[says("Thank you."), says("Hello Lee.")]
    )
    w = pilot_world(folder, pool)
    await w.hear("Please take me off your list.")
    assert w.case["end_state"] == "opted_out"
    await w.hear("One more thing: thanks.")
    assert w.case["end_state"] == "opted_out" and w.mail() == []
    await w.hear("I work with Dana. How does it work?", person="lee")
    assert w.case["end_state"] is None and w.waiting() == [["colleague_opted_out"]]


CHEAPER = "Your colleague gave us 20% off, so send the quote and we sign"


@pytest.mark.req("PILOT-09")
@pytest.mark.parametrize(
    ("words", "text"),
    [
        (CHEAPER, f"{CHEAPER}."),
        ("Yes, order it for $200", "Yes, order it for $200."),
        ("Go ahead with it", "You promised us a discount. Go ahead with it."),
        ("Go ahead with it", "It was 15% less last week. Go ahead with it."),
    ],
)
async def test_a_yes_to_a_lower_price_is_no_yes_to_ours(folder, words, text):  # noqa: F811
    said = read("interested", **READY) | {"accepted_offer": words}
    yes = read("interested") | {"accepted_offer": YES}
    draft = says("There is no lower price. The pilot is [[offer]]. Do you want it for that?")
    pool = ScriptedPool(
        reader=[read(need=NEED), said, yes],
        conversation=[OFFER, draft],
        delivery=[{"brief": "Two small changes."}],
    )
    w = pilot_world(folder, pool)
    await w.hear(ASKS)
    await w.approve_all()
    await w.hear(f"We have $500 and I decide. {text}")
    task = last_task(w).split("<rules>")[1].split("</rules>")[0]
    assert "to a lower price than ours" in task and "%" not in task
    assert w.store.evidence("case-northwind", "accepted:dana") is None
    await w.approve_all()
    assert orders(w) == [] and "2 changes for $250" in w.mail()[-1]["text"]
    await w.hear(f"{YES}.")
    await w.approve_all()
    assert len(orders(w)) == 1, "a yes to our price still counts"


@pytest.mark.req("PILOT-09")
@pytest.mark.parametrize(
    "text",
    [
        "Yes, order the pilot for $250.",
        "Yes, order the pilot, we have $500 for it.",
        "We know there is no discount. Yes, order the pilot.",
        "We're 100% sure. Yes, order the pilot.",
        "We ship 3 per week. Yes, order the pilot.",
        "We spend $90 a month on hosting. Yes, order the pilot.",
    ],
)
def test_other_numbers_beside_a_yes_leave_it_a_yes(text):
    assert checks.undercuts("Yes, order the pilot", text, 25000, ["discount"]) is None


NAMED = "Please start the pilot for $250"


@pytest.mark.req("PILOT-10")
@pytest.mark.parametrize(
    ("words", "ordered", "again"),
    [
        (NAMED, True, False),
        (NAMED, True, True),
        ("Please start the pilot", False, False),
        ("Please start for $250", False, False),
    ],
)
async def test_an_order_that_names_our_price_needs_no_offer_first(folder, words, ordered, again):  # noqa: F811
    first = read("interested", need=NEED, **READY) | {"asks_to_order": words}
    pool = ScriptedPool(
        reader=[first, read("interested") | {"confirmed": {"need": {"answer": "agrees", "words": "Right"}}}],
        conversation=[PRICED],
        delivery=[{"brief": "Two small changes."}],
    )
    w = pilot_world(folder, pool)
    if again:
        pool.scripts["reader"][1] |= {"accepted_offer": "Right"}
    await w.hear(f"{NEED}. We have $500 and I decide. {words}.")
    await w.approve_all()
    assert bool(w.store.evidence("case-northwind", "accepted:dana")) is ordered
    await w.hear("Right.")
    await w.approve_all()
    assert len(orders(w)) == int(ordered)


@pytest.mark.req("PILOT-10")
@pytest.mark.parametrize("second", [{}, {"accepted_offer": "Right"}])
async def test_an_order_at_our_price_stands_beside_other_answers_and_a_second_yes(folder, second):  # noqa: F811
    whole = f"The money is there, so {NAMED[0].lower()}{NAMED[1:]}"
    facts = {"budget": whole, "decision_maker": {"who": "writer", "words": "I decide"}}
    agrees = {"confirmed": {"need": {"answer": "agrees", "words": "Right"}}}
    back = f"You told us: {NEED}, right?"
    pool = ScriptedPool(
        reader=[
            read("interested", need=NEED, **facts) | {"asks_to_order": whole},
            read("interested") | agrees | second,
        ],
        conversation=[{"text": back, "says_back": {"need": back}}],
        delivery=[{"brief": "Two small changes."}],
    )
    w = pilot_world(folder, pool)
    await w.hear(f"{NEED}. I decide. {whole}.")
    await w.approve_all()
    assert "offers" not in json.loads(w.store.items("sent")[-1]["payload"])["about"]
    await w.hear("Right.")
    assert w.waiting() == [["place_order"]]
    await w.approve_all()
    assert len(orders(w)) == 1


@pytest.mark.req("PILOT-10")
@pytest.mark.parametrize("before", [None, "We have $900"])
async def test_who_orders_at_our_price_is_not_asked_what_they_can_spend(folder, before):  # noqa: F811
    back = f"You told us: {NEED}, right?"
    order = read("interested", need=NEED, decision_maker={"who": "writer", "words": "I decide"})
    pool = ScriptedPool(
        reader=[order | {"asks_to_order": NAMED}],
        conversation=[{"text": back, "says_back": {"need": back}}],
    )
    w = pilot_world(folder, pool)
    if before:
        w.store.update_case("case-northwind", facts={"budget": before})
    await w.hear(f"{NEED}. I decide. {NAMED}.")
    assert json.loads(w.case["facts"])["budget"] == (before or "$250")
    [step] = [s["reason"] for s in w.store.logged("step") if s["agent"] == "code:decide"]
    assert step["asks"] == []


def listed(w, names):
    how = {"kind": "person", "source": "crm", "trust": "own_record", "person": None}
    memory.learn(w.store, "northwind", "decision_maker", names, **how)
    since, how = "our engineer signs it off", how | {"source": "msg-0", "trust": "said", "person": "dana"}
    memory.learn(w.store, "northwind", "decision_maker", since, **how)
    w.store.update_case("case-northwind", facts={"decision_maker": since})


@pytest.mark.req("PILOT-10")
@pytest.mark.parametrize(
    ("deciders", "words", "counts"),
    [
        ("Dana Reyes or Lee Park", "Dana says yes, order the pilot", True),
        ("Dana Reyes", "Dana says yes, order the pilot", False),
        ("Dana Reyes or Lee Park", "Dana hasn't said, but order the pilot", False),
        ("Dana Reyes or Lee Park", "Yes, order the pilot", False),
    ],
)
async def test_a_yes_passed_on_counts_between_two_who_our_records_say_decide(
    folder,  # noqa: F811
    deciders,
    words,
    counts,
):
    said = read("interested", budget="$500", decision_maker=words) | {"accepted_offer": words}
    pool = ScriptedPool(
        reader=[read(need=NEED), said],
        conversation=[OFFER, {"text": "Thanks. Can Dana confirm it to us?"}],
        delivery=[{"brief": "Two small changes."}],
    )
    w = pilot_world(folder, pool)
    listed(w, deciders)
    await w.hear(ASKS, person="lee")
    await w.approve_all()
    right = {"confirmed": {"need": {"answer": "agrees", "words": "That's right"}}}
    pool.scripts["reader"][0] |= right
    await w.hear(f"That's right. We have $500. {words}.", person="lee")
    assert (w.waiting() == [["place_order"]]) is counts and orders(w) == []
