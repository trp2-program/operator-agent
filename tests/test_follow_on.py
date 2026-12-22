"""What an entry can chain: an effect after an event, a case for another job, an end told by facts."""

import json

import httpx
import pytest
import yaml

from operator_agent.connectors.base import CallFailed, CallUnknown
from operator_agent.connectors.http import Http
from operator_agent.connectors.ours import Billing
from operator_agent.effects.request import request_effect
from operator_agent.registry.loader import RegistryError, load
from tests.test_agents import change
from tests.test_path import ScriptedPool, folder, read  # noqa: F401
from tests.test_pilots import ordered

BILL = {
    "id": "bill-it",
    "version": 1,
    "summary": "Bill the customer",
    "action": "bill",
    "params": {"person": {"type": "string"}},
    "derived": {"to": "person.address", "cents": "product.offer.price_cents", "money": "product.currency"},
    "connector": "http",
    "host": "billing.example",
    "operation": "create_invoice",
    "request": {"customer": "{to}", "amount_cents": "{cents}", "currency": "{money}", "for": "{case}"},
    "key": ["case"],
    "confirm": "get_invoice",
    "tier": "wait",
    "limits": {"per_case": 1},
    "undo": "void_invoice",
    "emits": {"ok": "bill.sent", "failed": "bill.failed", "unknown": "bill.unknown"},
}
ASK_AFTER = {
    "id": "after",
    "version": 1,
    "status": "live",
    "goal": "Know how it went",
    "subject": "a finished order",
    "facts": [{"id": "fine", "means": "that it works"}, {"id": "wrong", "means": "what is wrong with it"}],
    "triggers": ["follow_up.due", "message.in", "effect.result", "owner.decision"],
    "stages": [{"id": "due"}, {"id": "asked"}],
    "end_states": [
        {"id": "trouble", "proof": "handover", "needs": ["wrong"]},
        {"id": "happy", "proof": "outcome", "needs": ["fine"]},
        {"id": "silent", "proof": "follow_ups_exhausted"},
        {"id": "gone", "proof": "opt_out"},
    ],
    "agents": ["reader", "conversation", "checker"],
    "permissions": {"follow_up_on_approved_template": "act", "reply_from_approved_claims": "act"},
    "moves": {"message.sent": "asked", "intent.opt_out": "gone"},
    "outreach": ["after-first"],
}
FIRST = {
    "id": "after-first",
    "version": 1,
    "job": "after",
    "step": "first",
    "segment": "small-software-team",
    "status": "approved",
    "text": "Hi {first_name},\n\nDoes it work as you wanted?",
}
LIVE = {"Northwind Tours": [[0, "queued"], [1, "live"]]}


def chain(root, *follow_on, **bill):
    change(root / "effects/bill-it.yaml", lambda d: d.update(BILL | bill))
    change(root / "jobs/after.yaml", lambda d: d.update(ASK_AFTER))
    change(root / "templates/after-first.yaml", lambda d: d.update(FIRST))
    change(root / "jobs/sales.yaml", lambda d: d.update(follow_on=list(follow_on)))


def later_days(w, n):
    w.store.advance(f"2027-01-{4 + n:02d}T10:00:00")


async def delivered(folder, *follow_on, **bill):  # noqa: F811
    chain(folder / "registries", *follow_on, **bill)
    w = await ordered(folder, "It is ordered.", "It is finished.", timelines=LIVE)
    await w.approve_all()
    later_days(w, 1)
    await w.engine.tick()
    return w


@pytest.mark.req("EFF-05", "EFF-07")
async def test_an_effect_follows_an_event_and_runs_dry_until_it_has_passed(folder):  # noqa: F811
    w = await delivered(folder, {"after": "order.live", "effect": "bill-it"})
    assert ["bill"] in w.waiting() and w.services["http"].all() == []
    await w.approve_all()
    assert w.services["http"].all() == []
    [dry] = w.store.logged("effect.dry_run")
    assert (
        dry["request"]["customer"] == "dana@northwind.example" and dry["request"]["amount_cents"] == "25000"
    )
    assert any("Dry run, nothing was sent" in t for t in w.told())


@pytest.mark.req("EFF-05", "EFF-07")
async def test_a_passed_effect_runs_once_and_its_result_wakes_the_job(folder):  # noqa: F811
    w = await delivered(folder, {"after": "order.live", "effect": "bill-it"}, passed="round")
    await w.approve_all()
    await w.engine.tick()
    [bill] = w.services["http"].all()
    assert bill == {
        "customer": "dana@northwind.example",
        "amount_cents": "25000",
        "currency": "USD",
        "for": "case-northwind",
    }
    results = [json.loads(e["body"]) for e in w.store.events_for("case-northwind", "effect.result")]
    assert [r["outcome"] for r in results if r["event"] == "bill.sent"] == ["ok"]


async def test_a_job_opens_a_case_for_another_and_facts_end_it(folder):  # noqa: F811
    w = await delivered(folder, {"after": "order.live", "opens": "after", "days": 3})
    new = "after:case-northwind"
    assert w.store.case(new)["stage"] == "due"
    await w.engine.tick()
    assert "Does it work" not in str(w.mail())
    later_days(w, 5)
    await w.engine.tick()
    await w.approve_all()
    assert w.store.case(new)["stage"] == "asked" and "Does it work as you wanted?" in w.mail()[-1]["text"]
    w.pool.scripts["reader"] = [
        read("other") | {"facts": {"fine": None, "wrong": "It still shows the old week"}}
    ]
    w.pool.scripts["conversation"] = [{"text": "Thank you. Alex Morgan will look at it."}]
    w.store.record_event(
        "m-late", "message.in", {"case": new, "person": "dana", "text": "It still shows the old week."}
    )
    await w.engine.tick()
    assert w.store.case(new)["end_state"] == "trouble"
    assert any("It still shows the old week" in t for t in w.told())
    assert w.mail()[-1]["text"].startswith("Thank you.")


async def test_a_case_ends_once_its_last_message_got_no_answer(folder):  # noqa: F811
    w = await delivered(folder, {"after": "order.live", "opens": "after"})
    for n in range(2, 8):
        await w.engine.tick()
        await w.approve_all()
        later_days(w, n)
    await w.engine.tick()
    assert w.store.case("after:case-northwind")["end_state"] == "silent"


@pytest.mark.req("SAFE-08")
async def test_a_case_that_may_not_write_any_more_goes_to_the_owner(folder):  # noqa: F811
    limits = {"follow_ups": 0, "follow_up_gap_days": 3}
    chain(folder / "registries", {"after": "order.live", "opens": "after"})
    change(folder / "registries/jobs/after.yaml", lambda d: d.update(limits=limits))
    w = await ordered(folder, "It is ordered.", "It is finished.", timelines=LIVE)
    params = {"person": "dana", "campaign": "sales", "step": 0, "text": "Hello from an earlier job."}
    request_effect(w.store, w.engine.reg, "send-message", params, case_id="case-northwind", actor="t")
    for n in range(1, 9):
        await w.approve_all()
        later_days(w, n)
        await w.engine.tick()
    assert w.store.case("after:case-northwind")["end_state"] == "trouble"
    assert "Does it work" not in str(w.mail()) and any("as many messages as I may" in t for t in w.told())


@pytest.mark.parametrize(
    ("line", "why"),
    [
        ({"after": "order.gone", "effect": "bill-it"}, "follows on unknown event order.gone"),
        ({"after": "order.live", "effect": "order-pilot"}, "order-pilot can't follow"),
        ({"after": "order.live", "opens": "sales"}, "can't open a case for sales"),
        ({"after": "order.live"}, "name an effect or a job to open"),
    ],
)
def test_a_follow_on_that_cannot_work_is_refused(folder, line, why):  # noqa: F811
    chain(folder / "registries", line)
    with pytest.raises(RegistryError, match=why):
        load(folder / "registries")


def test_an_effect_may_only_call_a_host_the_owner_allows(folder):  # noqa: F811
    chain(folder / "registries", {"after": "order.live", "effect": "bill-it"}, host="elsewhere.example")
    with pytest.raises(RegistryError, match="elsewhere.example is not on the allowlist"):
        load(folder / "registries")
    assert yaml.safe_load((folder / "registries/owner.yaml").read_text(encoding="utf-8"))["allowed_hosts"]


async def test_the_billing_stand_in_keeps_one_invoice_per_key(tmp_path):
    http = Billing(tmp_path / "s.db").at("billing.example")
    ask = {"customer": "a", "amount_cents": "1", "currency": "USD", "for": "x"}
    first = await http.call("create_invoice", ask, "k1")
    assert await http.call("create_invoice", ask, "k1") == first == await http.read("get_invoice", "k1")
    assert await http.read("get_invoice", "k2") is None
    with pytest.raises(CallFailed, match="422"):
        await http.call("create_invoice", {"customer": "a"}, "k3")
    with pytest.raises(CallFailed, match="not a host"):
        Billing(tmp_path / "s.db").at("elsewhere.example")


@pytest.mark.parametrize(
    ("status", "error"), [(500, CallUnknown), (429, CallUnknown), (302, CallUnknown), (400, CallFailed)]
)
async def test_an_unclear_answer_is_never_taken_for_a_no(status, error):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status)))
    with pytest.raises(error):
        await Http(client, ["a.example"], "a.example").call("create_invoice", {}, "k")


@pytest.mark.req("EFF-06")
async def test_a_finished_pilot_is_invoiced_once_after_the_owners_yes(folder):  # noqa: F811
    change(folder / "registries/effects/send-invoice.yaml", lambda d: d.update(passed="round"))
    w = await ordered(folder, "It is ordered.", "It is finished.", timelines=LIVE)
    await w.approve_all()
    later_days(w, 1)
    await w.engine.tick()
    assert ["send_invoice"] in w.waiting() and w.services["http"].all() == []
    await w.approve_all()
    later_days(w, 2)
    await w.engine.tick()
    [invoice] = w.services["http"].all()
    assert (invoice["amount_cents"], invoice["for"]) == ("25000", "pilot: 2 changes")


@pytest.mark.req("JOB-04")
@pytest.mark.parametrize(
    ("fact", "text", "end"),
    [
        ("works", "Yes, it does what we wanted", "satisfied"),
        ("trouble", "The list still flickers", "problem_with_owner"),
        (None, None, "no_reply"),
    ],
)
async def test_the_check_in_after_a_pilot_reaches_an_end_state(folder, fact, text, end):  # noqa: F811
    w = await ordered(folder, "It is ordered.", "It is finished.", timelines=LIVE)
    await w.approve_all()
    for n in range(1, 5):
        later_days(w, n)
        await w.engine.tick()
        await w.approve_all()
    case = w.store.case("pilot-checkin:case-northwind")
    assert (
        case["stage"] == "customer_asked"
        and "Do the changes work the way you wanted?" in w.mail()[-1]["text"]
    )
    if fact:
        w.pool.scripts["reader"] = [read("other") | {"facts": {"works": None, "trouble": None, fact: text}}]
        w.pool.scripts["conversation"] = [{"text": "Thank you for telling me."}]
        body = {"case": case["id"], "person": "dana", "text": f"{text}."}
        w.store.record_event("m-late", "message.in", body)
    for n in range(5, 16):
        await w.engine.tick()
        await w.approve_all()
        later_days(w, n)
    await w.engine.tick()
    assert w.store.case(case["id"])["end_state"] == end
    assert w.case["stage"] == "delivered"
