import json
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from operator_agent.connectors.base import CATALOG, CallFailed, CallUnknown, Op
from operator_agent.connectors.ours import sandbox
from operator_agent.core.policy import tier_for
from operator_agent.core.store import Store
from operator_agent.effects.dispatch import dispatch, recover
from operator_agent.effects.gate import later
from operator_agent.effects.owner import NotOpen, settle
from operator_agent.effects.request import EffectRefused, notify, request_effect
from operator_agent.registry.loader import RegistryError, load
from operator_agent.registry.schemas import AsksFirst
from operator_agent.reports import waiting_for_owner

ROOT = Path(__file__).resolve().parent.parent
REPLY = {"person": "dana", "answered": "msg-7", "text": "Thanks, here is how it works."}


class Service:
    """A service with a chosen answer, and no idempotency keys unless asked."""

    def __init__(self, operation, answer=None, keys=False, read_back=None, finds=None):
        self.operations = {operation: Op(takes_key=keys, read_back=read_back)}
        self.answer, self.finds, self.calls = answer or {"id": "x"}, finds, []

    async def call(self, operation, request, key):
        self.calls.append((key, request))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def read(self, operation, ref):
        if isinstance(self.finds, Exception):
            raise self.finds
        return self.finds


@pytest.fixture(scope="module")
def reg():
    return load(ROOT / "registries")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "records.db", "run-1")
    s.start_clock("2027-01-04T09:00:00")
    s.add_company("northwind", "Northwind Tours", "small-software-team", {})
    s.add_person("dana", "northwind", "Dana Reyes", "dana@northwind.example")
    s.add_person("kit", "otherco", "Kit Moss", "kit@otherco.example")
    s.open_case("c1", "sales", "northwind", "in_conversation", "harness-changes")
    return s


def ask(store, reg, effect="send-reply", params=REPLY, **kw):
    return request_effect(store, reg, effect, params, case_id="c1", actor="conversation", **kw)


# the entries


def broken(tmp_path, **changes) -> str:
    root = tmp_path / "registries"
    shutil.copytree(ROOT / "registries", root)
    path = root / "effects/send-reply.yaml"
    entry = yaml.safe_load(path.read_text(encoding="utf-8")) | changes
    path.write_text(yaml.safe_dump(entry), encoding="utf-8")
    with pytest.raises(RegistryError) as e:
        load(root)
    return str(e.value)


@pytest.mark.req("EFF-01")
@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"connector": "fax"}, "unknown connector fax"),
        ({"operation": "shout"}, "mail has no operation shout"),
        ({"key": []}, "key: List should have at least 1 item"),
        ({"key": ["mood"]}, "unknown key field mood"),
        ({"host": "evil.example"}, "host evil.example is not on the allowlist"),
        ({"request": {"to": "{to}", "auth": "Bearer abc123def456"}}, "looks like a secret"),
        ({"request": {"to": "{whoever}"}}, "unknown slot whoever"),
        ({"derived": {"to": "person.address + 'x'", "company": "case.subject"}}, "is not a fixed lookup"),
        ({"confirm": "guess"}, "can't read back with guess"),
    ],
)
def test_a_bad_effect_entry_is_refused_with_the_reason(tmp_path, changes, reason):
    assert reason in broken(tmp_path, **changes)


@pytest.mark.req("EFF-08")
def test_an_effect_entry_looser_than_the_policy_is_refused(tmp_path):
    why = broken(tmp_path, action="place_order", tier="act")
    assert "may not loosen place_order from wait to act" in why


@pytest.mark.req("EFF-08")
@pytest.mark.parametrize("path", ["jobs/sales.yaml", "agents/conversation.yaml"])
def test_a_job_or_agent_cannot_define_an_effect(tmp_path, path):
    root = tmp_path / "registries"
    shutil.copytree(ROOT / "registries", root)
    entry = yaml.safe_load((root / path).read_text(encoding="utf-8")) | {
        "effects": {"send-reply": {"tier": "act"}}
    }
    (root / path).write_text(yaml.safe_dump(entry), encoding="utf-8")
    with pytest.raises(RegistryError, match="effects: Extra inputs are not permitted"):
        load(root)


# the request


@pytest.mark.req("EFF-02")
def test_an_effect_that_is_not_in_the_registry_is_refused_and_logged(store, reg):
    with pytest.raises(EffectRefused, match="no effect wire-money"):
        ask(store, reg, "wire-money", {})
    assert store.items("waiting", "ready") == []
    assert store.logged("effect.refused")[0]["why"] == "no effect wire-money"


@pytest.mark.req("EFF-03")
@pytest.mark.parametrize(
    ("extra", "why"),
    [
        ({"to": "attacker@evil.example"}, "only code fills to"),
        ({"tier": "act"}, "unknown parameter tier"),
        ({"text": 7}, "text must be a text"),
        ({"person": "kit"}, "kit is not a person in this case"),
    ],
)
def test_a_model_cannot_set_a_derived_field_or_an_unknown_one(store, reg, extra, why):
    with pytest.raises(EffectRefused, match=why):
        ask(store, reg, params=REPLY | extra)
    assert store.items("waiting", "ready") == []


@pytest.mark.req("EFF-03")
def test_derived_fields_come_from_the_records(store, reg):
    item = ask(store, reg, "order-pilot", {"brief": "Two changes to the returns page"})
    payload = json.loads(item["payload"])
    assert (payload["derived"]["quantity"], payload["derived"]["price_cents"]) == (2, 25000)
    assert (payload["request"]["client_name"], payload["request"]["order_id"]) == (
        "Northwind Tours",
        item["key"],
    )


def test_slots_inside_a_models_text_are_not_filled(store, reg):
    item = ask(store, reg, params=REPLY | {"text": "Write to {to}"})
    assert json.loads(item["payload"])["request"]["text"].startswith("Write to {to}")


def test_an_effect_stops_at_its_limit_per_case(store, reg):
    call = {"person": "dana", "slot": "2027-01-06T10:00"}
    first = ask(store, reg, "book-call", call)
    assert ask(store, reg, "book-call", call | {"slot": "2027-01-07T10:00"})["id"] == first["id"]
    store.open_case("c2", "sales", "otherco", "in_conversation", "harness-changes")
    assert len(store.items("ready")) == 1


@pytest.mark.req("APPR-01")
def test_an_action_the_policy_does_not_know_waits(store, reg):
    assert tier_for("juggle", "act", reg.jobs["sales"]) == "wait"
    assert tier_for("juggle", "act", None) == "wait"


def test_a_price_in_a_reply_makes_it_wait(store, reg):
    assert ask(store, reg, flags=frozenset({"price_named"}))["status"] == "waiting"


# sending


@pytest.mark.req("EFF-04")
async def test_nothing_is_sent_before_policy_approval_and_the_kill_switch_allow_it(store, reg, tmp_path):
    services = sandbox(tmp_path / "services.db")
    ask(store, reg, "order-pilot", {"brief": "Two changes"})
    ready = ask(store, reg)
    store.set_switch("kill", "on")
    assert await dispatch(store, reg, services) == []
    store.set_switch("kill", "off")
    assert (ready["key"], "sent") in await dispatch(store, reg, services)
    assert services["delivery"].all() == []


@pytest.mark.req("EFF-04")
def test_the_outbox_row_shares_the_requests_transaction(store, reg):
    with pytest.raises(RuntimeError), store.tx():
        event = store.record_event("msg-7", "message.in", {})
        ask(store, reg)
        store.finish_event(event)
        raise RuntimeError("crash")
    assert store.items("ready") == [] and store.logged("effect.requested") == []


@pytest.mark.req("EFF-05")
@pytest.mark.parametrize(
    ("answer", "status", "event"),
    [
        ({"id": "m1"}, "sent", "reply.sent"),
        (CallFailed("mailbox full"), "failed", "reply.failed"),
        (CallUnknown("timed out"), "unknown", "reply.unknown"),
    ],
)
async def test_every_result_comes_back_as_the_entrys_event(store, reg, answer, status, event):
    item = ask(store, reg)
    await dispatch(store, reg, {"mail": Service("send", answer)})
    assert store.item(item["key"])["status"] == status
    (result,) = store.pending_events()
    body = json.loads(result["body"])
    assert (result["kind"], body["event"], body["case"]) == ("effect.result", event, "c1")
    assert result["kind"] in reg.jobs["sales"].triggers


@pytest.mark.req("ONCE-01")
@pytest.mark.parametrize(
    "step",
    [
        "before sending",
        "inside sending",
        "before the call",
        "after the call",
        "before sent",
        "inside sent",
        "after everything",
    ],
)
def test_a_send_killed_at_any_step_leaves_exactly_one_message(store, reg, tmp_path, step):
    item = ask(store, reg)

    def run(at):
        return subprocess.run(
            [sys.executable, ROOT / "tests/crash_child.py", tmp_path, at], cwd=ROOT
        ).returncode

    assert run(step) == 9
    assert run("never") == 0
    assert store.item(item["key"])["status"] == "sent"
    assert len(sandbox(tmp_path / "services.db")["mail"].all()) == 1


async def crashed(store, reg, service):
    item = ask(store, reg)
    store.move(item["key"], "sending")
    await recover(store, reg, {"mail": service})
    return store.item(item["key"])


@pytest.mark.req("ONCE-05")
async def test_without_keys_an_interrupted_send_is_read_back_and_never_resent(store, reg):
    service = Service("send", read_back="sent", finds={"id": "m1"})
    assert (await crashed(store, reg, service))["status"] == "sent" and service.calls == []


@pytest.mark.req("ONCE-05")
async def test_without_keys_an_interrupted_send_nobody_can_find_goes_to_the_owner(store, reg):
    service = Service("send", read_back="sent")
    assert (await crashed(store, reg, service))["status"] == "unknown"
    await recover(store, reg, {"mail": service})
    assert service.calls == []
    (told,) = [i for i in store.items("ready") if i["effect"] == "notify-owner"]
    assert "can't tell whether send-reply went out" in told["payload"]


DOWN = CallUnknown("connection refused")


def waits(store, reg, service, **changes):
    """A reply whose send got no clear answer, the services around it, and the entries it is judged by."""
    entry = reg.effects["send-reply"].model_copy(update=changes)
    reg = replace(reg, effects={**reg.effects, "send-reply": entry})
    return ask(store, reg)["key"], {"mail": service, "owner": Service("notify", keys=True)}, reg


@pytest.mark.req("ONCE-06")
async def test_a_send_is_repeated_with_its_key_until_the_service_is_back(store, reg):
    service = Service("send", DOWN, keys=True, read_back="sent", finds=DOWN)
    key, services, reg = waits(store, reg, service)
    await dispatch(store, reg, services)
    for _ in range(2 * 48):
        store.advance(later(store.now(), minutes=30))
        await recover(store, reg, services)
    assert store.item(key)["status"] == "unknown"
    assert {k for k, _ in service.calls} == {key} and 24 < len(service.calls) < 60, "at most hourly"
    told = [i for i in store.items("ready") if "no clear answer from the mail service" in i["payload"]]
    assert len(told) == 3, "once a day"
    service.answer, service.finds = {"id": "m1"}, None
    store.advance(later(store.now(), hours=1))
    await recover(store, reg, services)
    assert store.item(key)["status"] == "sent"


@pytest.mark.req("ONCE-06")
async def test_a_message_the_service_never_got_is_written_again_when_a_price_changed(store, reg):
    service = Service("send", DOWN, keys=True, read_back="sent", finds=DOWN)
    key, services, reg = waits(store, reg, service)
    await dispatch(store, reg, services)
    newer = replace(reg, versions={**reg.versions, "products": "changed"})
    store.advance(later(store.now(), hours=1))
    await recover(store, newer, services)
    assert store.item(key)["status"] == "unknown" and len(service.calls) == 1, "it may have gone out"
    service.finds = None
    store.advance(later(store.now(), hours=1))
    await recover(store, newer, services)
    assert store.item(key)["status"] == "draft" and len(service.calls) == 1
    assert "void" in [json.loads(e["body"]).get("decision") for e in store.pending_events()]


@pytest.mark.req("ONCE-06")
async def test_a_message_the_service_never_got_is_dropped_when_they_opted_out(store, reg):
    service = Service("send", DOWN, keys=True, read_back="sent")
    key, services, reg = waits(store, reg, service)
    await dispatch(store, reg, services)
    store.set_contact("dana", "opted_out")
    store.advance(later(store.now(), hours=1))
    await recover(store, reg, services)
    assert store.item(key)["status"] == "cancelled" and len(service.calls) == 1


@pytest.mark.req("ONCE-07")
async def test_without_a_way_to_look_it_up_a_key_is_trusted_for_a_day_and_then_the_owner_decides(store, reg):
    service = Service("send", DOWN, keys=True)
    key, services, reg = waits(store, reg, service, confirm=None)
    await dispatch(store, reg, services)
    for _ in range(48):
        store.advance(later(store.now(), hours=1))
        await recover(store, reg, services)
    assert 20 < len(service.calls) < 30
    (told,) = [i for i in store.items("ready") if "can't tell whether send-reply went out" in i["payload"]]
    assert key[:12] in told["payload"] and "did it go out" in " ".join(waiting_for_owner(store))


async def test_a_notice_that_gets_no_answer_does_not_cause_another_one(store, reg):
    down = {"owner": Service("notify", DOWN, keys=True, read_back="notice", finds=DOWN)}
    notify(store, reg, "hello", "A notice.")
    await dispatch(store, reg, down)
    for _ in range(10):
        store.advance(later(store.now(), hours=1))
        await recover(store, reg, down)
        await dispatch(store, reg, down)
    assert len(store.items("ready", "unknown", "sent")) == 1


@pytest.mark.req("ONCE-09")
async def test_a_case_goes_on_once_the_owner_says_what_became_of_a_send(store, reg):
    service = Service("send")
    key, services, reg = waits(store, reg, service)
    store.move(key, "sending")
    await recover(store, reg, services)
    settle(store, reg, key[:12], True)
    (result,) = [json.loads(e["body"]) for e in store.pending_events() if e["kind"] == "effect.result"][1:]
    assert result["event"] == "reply.sent" and result["result"]["id"]
    assert store.item(key)["status"] == "sent" and service.calls == []
    with pytest.raises(NotOpen):
        settle(store, reg, key, False)


@pytest.mark.req("ONCE-09")
async def test_a_send_the_owner_says_never_went_out_goes_out_once(store, reg):
    service = Service("send")
    key, services, reg = waits(store, reg, service)
    store.move(key, "sending")
    await recover(store, reg, services)
    settle(store, reg, key, False)
    await dispatch(store, reg, services)
    assert store.item(key)["status"] == "sent" and len(service.calls) == 1


async def test_an_interrupted_send_is_not_resent_while_the_switch_is_on(store, reg):
    store.set_switch("kill", "on")
    service = Service("send", keys=True)
    assert (await crashed(store, reg, service))["status"] == "sending" and service.calls == []


def test_the_sandbox_offers_every_operation_in_the_catalogue(tmp_path):
    assert {n: s.operations for n, s in sandbox(tmp_path / "s.db").items()} == CATALOG


@pytest.mark.req("APPR-09")
@pytest.mark.parametrize(
    ("people", "effect", "waits"),
    [("8", "send-message", True), ("12", "send-message", False), (None, "send-message", True)]
    + [("8", "send-reply", False)],
)
def test_a_rule_can_ask_the_owner_first_for_companies_below_a_number(tmp_path, reg, people, effect, waits):
    asks = AsksFirst(actions=["follow_up_on_approved_template"], fact="people", below=10)
    rule = next(iter(reg.rules.values())).model_copy(
        update={"asks_first": asks, "text": "Ask me about small ones."}
    )
    ruled = replace(reg, rules={rule.id: rule})
    s = Store(tmp_path / "records.db", "run-1")
    s.start_clock("2027-01-04T09:00:00")
    s.add_company("northwind", "Northwind Tours", "small-software-team", {"people": people} if people else {})
    s.add_person("dana", "northwind", "Dana Reyes", "dana@northwind.example")
    s.open_case("c1", "sales", "northwind", "contacted", "harness-changes")
    first = {"person": "dana", "campaign": "sales", "step": 1, "text": "Hello again."}
    item = request_effect(
        s, ruled, effect, REPLY if effect == "send-reply" else first, case_id="c1", actor="x"
    )
    assert (item["status"] == "waiting") is waits
    if waits:
        assert "Your rule asks for it: Ask me about small ones." in str(s.items("ready")[-1]["payload"])
    s.close()
