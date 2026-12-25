import asyncio
import json
import shutil
import time
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from operator_agent.connectors.ours import sandbox
from operator_agent.core import memory
from operator_agent.core.cases import MoveRefused, move_case
from operator_agent.core.engine import MAX_CRASHES, Engine
from operator_agent.core.errors import MAX_ATTEMPTS, Outage
from operator_agent.core.store import Store
from operator_agent.effects.dispatch import dispatch
from operator_agent.effects.owner import stop_contact
from operator_agent.effects.request import request_effect
from operator_agent.models.pool import NoModel, Refused, SomeDown
from operator_agent.registry.in_use import gone
from operator_agent.registry.loader import RegistryError, load

ROOT = Path(__file__).resolve().parent.parent
T0 = "2027-01-04T09:00:00"


@pytest.fixture
def folder(tmp_path):
    shutil.copytree(ROOT / "registries", tmp_path / "registries")
    return tmp_path


def open_store(folder) -> Store:
    s = Store(folder / "records.db", "run-1")
    s.start_clock(T0)
    s.add_company("northwind", "Northwind Tours", "small-software-team", {})
    s.add_person("dana", "northwind", "Dana Reyes", "dana@northwind.example")
    s.open_case("c1", "sales", "northwind", "new", "harness-changes")
    return s


@pytest.fixture
def store(folder):
    return open_store(folder)


@pytest.fixture(scope="module")
def reg():
    return load(ROOT / "registries")


class Work:
    """Stands in for the message path: remembers what woke it, and can queue a message."""

    def __init__(self, text=None, fail=0):
        self.woken, self.text, self.fail = [], text, fail

    async def __call__(self, store, reg, event):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("model gave nonsense")
        self.woken.append((event["kind"], event["body"]["case"]))
        if self.text and event["kind"] != "effect.result":
            text = self.text(reg) if callable(self.text) else self.text
            params = {"person": "dana", "answered": event["source_id"], "text": text}
            return lambda: request_effect(
                store, reg, "send-reply", params, case_id="c1", actor="conversation"
            )


def engine(folder, work, store=None, holder="proc-a", **kw) -> Engine:
    services = sandbox(folder / "services.db")
    return Engine(
        store or open_store(folder), lambda: load(folder / "registries"), services, work, holder=holder, **kw
    )


def mail(folder):
    return [m["text"].split("\n")[0] for m in sandbox(folder / "services.db")["mail"].all()]


# the heartbeat


@pytest.mark.req("WAKE-01")
async def test_an_idle_heartbeat_does_nothing(folder, store):
    work = Work()
    beat = engine(folder, work, store)
    store.update_case("c1", next_due="2027-01-05T09:00:00")
    for _ in range(3):
        assert await beat.tick()
    assert work.woken == [] and store.pending_events() == []
    assert all(s.all() == [] for s in beat.connectors.values())


@pytest.mark.req("WAKE-02")
async def test_work_due_while_the_engine_was_down_happens_once(folder, store):
    store.open_case("c2", "sales", "otherco", "new", "harness-changes")
    store.update_case("c1", next_due="2027-01-06T09:00:00")
    store.update_case("c2", next_due="2027-01-08T09:00:00")
    store.advance("2027-02-01T09:00:00")
    store.close()
    work = Work()
    for _ in range(3):
        await engine(folder, work).tick()
    assert work.woken == [("follow_up.due", "c1"), ("follow_up.due", "c2")]


@pytest.mark.req("WAKE-04")
async def test_only_the_process_with_the_lease_acts(folder):
    a, b = Work("Hello."), Work("Hello.")
    first, second = engine(folder, a), engine(folder, b, holder="proc-b")
    first.store.record_event("msg-1", "message.in", {"case": "c1"})
    assert await first.tick() and not await second.tick()
    first.store.record_event("msg-2", "message.in", {"case": "c1"})
    assert not await second.tick() and b.woken == []
    first.store.release("engine", "proc-a")
    assert await second.tick() and ("message.in", "c1") in b.woken
    assert len(mail(folder)) == 2


@pytest.mark.req("WAKE-04")
async def test_a_process_that_was_replaced_while_it_worked_changes_and_sends_nothing(folder):
    other = open_store(folder)

    class Slow(Work):
        async def __call__(self, store, reg, event):
            assert other.acquire("engine", "proc-b", ttl_s=60, now=time.time() + 120)
            return await super().__call__(store, reg, event)

    first = engine(folder, Slow("From the first."))
    first.store.record_event("msg-1", "message.in", {"case": "c1"})
    assert not await first.tick()
    assert mail(folder) == [] and first.store.items("ready", "waiting", "sent") == []
    assert first.store.event_from("msg-1")["status"] == "received"
    assert first.store.event_from("msg-1")["attempts"] == 0, "it isn't the message's fault"
    other.release("engine", "proc-b")
    assert await engine(folder, Work("From the second."), holder="proc-b").tick()
    assert mail(folder) == ["From the second."]


@pytest.mark.req("WAKE-04")
async def test_many_restarts_leave_one_heartbeat(folder):
    work = Work("Hello.")
    open_store(folder).record_event("msg-1", "message.in", {"case": "c1"})
    for n in range(5):
        beat = engine(folder, work, holder=f"proc-{n}", ttl_s=0.01)
        await beat.tick()
        beat.store.close()
    s = open_store(folder)
    assert s.db.execute("SELECT count(*) FROM leases").fetchone()[0] == 1
    assert work.woken.count(("message.in", "c1")) == 1 and len(mail(folder)) == 1


@pytest.mark.req("EFF-05")
async def test_a_job_wakes_on_the_result_of_its_effect(folder, store):
    work = Work("Hello.")
    store.record_event("msg-1", "message.in", {"case": "c1"})
    await engine(folder, work, store).tick()
    assert work.woken == [("message.in", "c1"), ("effect.result", "c1")]


@pytest.mark.req("SAFE-07")
async def test_a_killed_engine_does_no_work(folder, store):
    store.record_event("msg-1", "message.in", {"case": "c1"})
    store.set_switch("kill", "on")
    work = Work("Hello.")
    assert not await engine(folder, work, store).tick()
    assert work.woken == [] and len(store.pending_events()) == 1


@pytest.mark.req("APPR-04")
async def test_a_price_changed_in_the_registry_is_used_from_the_next_message(folder, store):
    def price(reg):
        return f"It is ${reg.products['harness-changes'].price_cents / 100:.0f}."

    beat = engine(folder, Work(price), store)
    store.record_event("msg-1", "message.in", {"case": "c1"})
    await beat.tick()
    path = folder / "registries/products/harness-changes.yaml"
    entry = yaml.safe_load(path.read_text(encoding="utf-8")) | {"price_cents": 17500, "version": 2}
    path.write_text(yaml.safe_dump(entry), encoding="utf-8")
    store.record_event("msg-2", "message.in", {"case": "c1"})
    await beat.tick()
    assert mail(folder) == ["It is $150.", "It is $175."]


async def test_a_broken_registry_keeps_the_last_good_one_and_tells_the_owner(folder, store):
    beat = engine(folder, Work("Hello."), store)
    (folder / "registries/jobs/sales.yaml").write_text("id: sales\n", encoding="utf-8")
    store.record_event("msg-1", "message.in", {"case": "c1"})
    await beat.tick()
    await beat.tick()
    assert len(mail(folder)) == 1
    assert len(beat.connectors["owner"].all()) == 1


@pytest.mark.req("JOB-12")
async def test_a_file_with_a_typing_error_stops_nothing(folder, store):
    beat = engine(folder, Work("Hello."), store)
    (folder / "registries/rules.yaml").write_text("rules: [", encoding="utf-8")
    store.record_event("msg-1", "message.in", {"case": "c1"})
    for _ in range(2):
        assert await beat.tick()
    (told,) = [n["text"] for n in beat.connectors["owner"].all()]
    assert (
        len(mail(folder)) == 1 and "kept the old registries" in told and "rules.yaml: can't be read" in told
    )


@pytest.mark.req("JOB-12")
async def test_an_entry_the_records_still_need_can_not_disappear(folder, store):
    quiet = folder / "registries/jobs/quiet.yaml"
    job = yaml.safe_load((folder / "registries/jobs/sales.yaml").read_text(encoding="utf-8"))
    quiet.write_text(yaml.safe_dump({**job, "id": "quiet"}), encoding="utf-8")
    store.open_case("q1", "quiet", "northwind", "new", "harness-changes")
    beat = engine(folder, Work("Hello."), store)
    quiet.unlink()
    store.record_event("msg-1", "message.in", {"case": "c1"})
    for _ in range(2):
        assert await beat.tick()
    assert "quiet" in beat.reg.jobs and len(mail(folder)) == 1, "work goes on with the last good entries"
    (told,) = [n["text"] for n in beat.connectors["owner"].all()]
    assert "job quiet is gone, but this run has used it" in told
    with pytest.raises(RegistryError, match="job quiet is gone"):
        engine(folder, Work(), store)


@pytest.mark.req("JOB-12")
def test_everything_the_records_point_to_is_looked_for(store, reg):
    params = {"person": "dana", "slot": "2027-01-06T10:00"}
    request_effect(store, reg, "book-call", params, case_id="c1", actor="x")
    store.update_case("c1", end_state="declined")
    assert gone(store, reg) == []
    fewer = {k: v for k, v in reg.effects.items() if k != "book-call"}
    assert "effect book-call is gone" in gone(store, replace(reg, effects=fewer))[0]
    assert "product harness-changes is gone" in gone(store, replace(reg, known={}))[0]
    job = reg.jobs["sales"].model_copy(update={"stages": [], "end_states": []})
    lost = " ".join(gone(store, replace(reg, jobs={"sales": job})))
    assert "stage new of job sales" in lost and "end state declined of job sales" in lost


async def test_an_event_that_keeps_failing_is_set_aside_and_reported(folder, store):
    beat = engine(folder, Work("Hello.", fail=99), store)
    store.record_event("msg-1", "message.in", {"case": "c1"})
    for _ in range(3):
        await beat.tick()
    assert store.pending_events() == []
    assert "set aside" in beat.connectors["owner"].all()[0]["text"]


class Died(BaseException):
    """Ends the process without a word, as a crash would."""


@pytest.mark.req("ONCE-10")
async def test_a_message_that_keeps_ending_the_process_is_set_aside_and_only_that_one(folder):
    begun = []

    class Deadly(Work):
        async def __call__(self, store, reg, event):
            begun.append(event["source_id"])
            await asyncio.sleep(0)
            if event["source_id"] == "bad":
                raise Died
            await asyncio.sleep(0.01)
            return await super().__call__(store, reg, event)

    store = open_store(folder)
    store.add_company("otherco", "Otherco Freight", "small-software-team", {})
    store.open_case("c2", "sales", "otherco", "new", "harness-changes")
    for source, case in (("bad", "c1"), ("good", "c2"), ("after", "c1")):
        store.record_event(source, "message.in", {"case": case})
    store.close()
    deaths = 0
    while deaths < 20:
        beat = engine(folder, Deadly())
        try:
            assert await beat.tick()
            break
        except (Died, BaseExceptionGroup):
            deaths += 1
        finally:
            beat.store.close()
    store = open_store(folder)
    assert deaths == MAX_CRASHES == begun.count("bad") and begun.count("good") == 2
    assert [store.event_from(s)["status"] for s in ("bad", "good", "after")] == ["parked", "done", "done"]
    assert any("I stopped 5 times while I worked on it" in i["payload"] for i in store.items("ready", "sent"))


@pytest.mark.req("ONCE-10")
async def test_a_routine_that_breaks_does_not_stop_the_customers_work(folder, store, monkeypatch):
    def broken(*args):
        raise ZeroDivisionError("no days")

    monkeypatch.setattr(Engine, "strict", False)
    monkeypatch.setattr("operator_agent.core.engine.daily", broken)
    beat = engine(folder, Work("Hello."), store)
    for n in range(3):
        store.record_event(f"msg-{n}", "message.in", {"case": "c1"})
        assert await beat.tick()
    told = [n["text"] for n in beat.connectors["owner"].all()]
    assert len(mail(folder)) == 3 and len([t for t in told if "no days" in t]) == 1


@pytest.mark.req("ONCE-10")
async def test_one_send_that_breaks_does_not_hold_up_the_others(folder, store, reg):
    beat = engine(folder, Work("Hello."), store)
    params = {"person": "dana", "slot": "2027-01-06T10:00"}
    broken = request_effect(store, reg, "book-call", params, case_id="c1", actor="x")
    del beat.connectors["calendar"]
    for n in range(2):
        store.record_event(f"msg-{n}", "message.in", {"case": "c1"})
        assert await beat.tick()
    told = [n["text"] for n in beat.connectors["owner"].all()]
    assert len(mail(folder)) == 2 and len([t for t in told if "can't handle book-call" in t]) == 1
    assert store.item(broken["key"])["status"] in ("ready", "sending", "unknown")


async def test_an_event_that_fails_is_tried_again_at_the_next_heartbeat(folder, store):
    beat = engine(folder, Work("Hello.", fail=1), store)
    store.record_event("msg-1", "message.in", {"case": "c1"})
    await beat.tick()
    assert mail(folder) == []
    await beat.tick()
    assert len(mail(folder)) == 1


# stages and end states


@pytest.mark.req("JOB-06")
def test_a_stage_waits_for_the_facts_it_needs(store, reg):
    with pytest.raises(MoveRefused, match="qualified needs budget, decision_maker"):
        move_case(store, reg, "c1", "qualified", actor="conversation")
    store.update_case("c1", facts={"budget": "$500", "decision_maker": ""})
    with pytest.raises(MoveRefused, match="qualified needs decision_maker"):
        move_case(store, reg, "c1", "qualified", actor="conversation")
    assert store.case("c1")["stage"] == "new" and len(store.logged("case.refused")) == 2
    store.update_case("c1", facts={"budget": "$500", "decision_maker": "Dana"})
    move_case(store, reg, "c1", "qualified", actor="conversation")
    assert store.case("c1")["stage"] == "qualified"


@pytest.mark.req("JOB-06")
def test_a_stage_waits_for_the_approvals_it_needs(store, reg):
    store.update_case(
        "c1", facts={"need": "Search", "budget": "$500", "decision_maker": "Dana"}, stage="qualified"
    )
    store.add_evidence("c1", "yes:pilot_approved:owner", "approval-1")
    with pytest.raises(MoveRefused, match="needs a yes from decision_maker"):
        move_case(store, reg, "c1", "pilot_approved", actor="conversation")


@pytest.mark.parametrize(("to", "why"), [("contacted", "not after"), ("moonbase", "not a stage")])
def test_a_case_moves_only_forward_and_only_to_its_jobs_stages(store, reg, to, why):
    store.update_case("c1", stage="in_conversation")
    with pytest.raises(MoveRefused, match=why):
        move_case(store, reg, "c1", to, actor="conversation")


async def finish(store, reg, folder, effect, params):
    item = request_effect(store, reg, effect, params, case_id="c1", actor="conversation")
    if item["status"] == "waiting":
        store.mark_approval(1, decision="approved")
        store.move(item["key"], "ready")
    await dispatch(store, reg, sandbox(folder / "services.db"))


@pytest.mark.req("WORK-08")
@pytest.mark.parametrize(
    "end", ["call_booked", "declined", "opted_out", "handed_to_owner", "pilot_ordered", "no_reply"]
)
async def test_an_end_state_needs_its_proof_and_cancels_what_still_waits(store, reg, folder, end):
    qualified = {"need": "Search", "budget": "$500", "decision_maker": "Dana"}
    store.update_case("c1", facts=qualified, stage="qualified")
    for who in ("owner", "decision_maker"):
        store.add_evidence("c1", f"yes:pilot_approved:{who}", "msg-3")
    with pytest.raises(MoveRefused, match="on record"):
        move_case(store, reg, "c1", end, actor="conversation")

    if end == "call_booked":
        await finish(store, reg, folder, "book-call", {"person": "dana", "slot": "2027-01-06T10:00"})
    elif end == "pilot_ordered":
        deal = json.dumps(reg.products["harness-changes"].deal())
        memory.put(store, "work", "c1", memory.AGREED, deal, source="msg-3", trust="own_record")
        await finish(store, reg, folder, "order-pilot", {"brief": "Two changes"})
    elif end == "opted_out":
        stop_contact(store, "dana", "opted_out", "msg-9")
    elif end == "no_reply":
        for step in range(3):
            params = {"person": "dana", "campaign": "intro", "step": step, "text": "Hello."}
            await finish(store, reg, folder, "send-message", params)
            with pytest.raises(MoveRefused, match="on record"):
                move_case(store, reg, "c1", end, actor="engine")
            store.advance(f"2027-01-{8 + 4 * step:02}T09:00:00")
    else:
        store.add_evidence("c1", "refusal" if end == "declined" else "handover", "msg-9")

    answer = {"person": "dana", "answered": "msg-3", "text": "Hi."}
    nudge = {"person": "dana", "campaign": "late", "step": 0, "text": "Hello."}
    reply, follow_up = (
        request_effect(store, reg, effect, p, case_id="c1", actor="x", flags=frozenset({"checker_unsure"}))
        for effect, p in (("send-reply", answer), ("send-message", nudge))
    )
    move_case(store, reg, "c1", end, actor="engine")
    case = store.case("c1")
    assert case["end_state"] == end and json.loads(case["proof"])["ref"] and case["next_due"] is None
    assert store.item(follow_up["key"])["status"] == "cancelled"
    goes_on = end in ("call_booked", "pilot_ordered")
    left = [i["key"] for i in store.items("draft", "waiting", "ready", case_id="c1")]
    assert left == ([reply["key"]] if goes_on else []), "an answer they wait for survives a booked call"


@pytest.mark.req("WORK-08")
def test_a_closed_case_stays_closed(store, reg):
    store.add_evidence("c1", "refusal", "msg-9")
    move_case(store, reg, "c1", "declined", actor="engine")
    with pytest.raises(MoveRefused, match="the case ended as declined"):
        move_case(store, reg, "c1", "contacted", actor="conversation")


@pytest.mark.req("ONCE-06")
async def test_work_waits_out_an_outage_and_the_owner_hears_once(folder, store):
    class Down(Work):
        async def __call__(self, store, reg, event):
            if self.fail:
                self.fail -= 1
                raise Outage("no model can be reached")
            return await super().__call__(store, reg, event)

    beat = engine(folder, Down("Hello.", fail=MAX_ATTEMPTS + 2), store)
    store.record_event("msg-1", "message.in", {"case": "c1"})
    for _ in range(MAX_ATTEMPTS + 2):
        await beat.tick()
        assert mail(folder) == [] and store.case("c1")["end_state"] is None
    await beat.tick()
    assert mail(folder) == ["Hello."]
    assert sum("not answering" in n["text"] for n in beat.connectors["owner"].all()) == 1


@pytest.mark.req("ONCE-06")
@pytest.mark.parametrize(
    ("why", "tries"), [(NoModel, MAX_ATTEMPTS), (SomeDown, MAX_ATTEMPTS * 4), (Refused, 1)]
)
async def test_how_often_a_message_is_tried_goes_by_what_went_wrong(folder, store, why, tries):
    class Fails(Work):
        async def __call__(self, store, reg, event):
            raise why("no usable answer")

    beat = engine(folder, Fails("Hello.", fail=0), store)
    store.record_event("msg-1", "message.in", {"case": "c1"})
    for n in range(tries):
        assert store.event_from("msg-1")["status"] == "received", n
        await beat.tick()
    assert store.event_from("msg-1")["status"] == "parked"


@pytest.mark.req("WAKE-03")
async def test_every_trigger_starts_the_job_that_wants_it_and_the_trace_leads_back_to_it(folder):
    path = folder / "registries/jobs/sales.yaml"
    job = yaml.safe_load(path.read_text(encoding="utf-8"))
    quiet = {**job, "id": "quiet", "triggers": ["case.new"]}
    (folder / "registries/jobs/quiet.yaml").write_text(yaml.safe_dump(quiet), encoding="utf-8")
    store, woken = open_store(folder), []
    store.open_case("q1", "quiet", "northwind", "new", "harness-changes")

    async def handler(store, reg, event):
        woken.append((event["kind"], event["body"].get("case") or event["body"]["job"], event["source_id"]))

    engine = Engine(store, lambda: load(folder / "registries"), {}, handler, holder="t")
    kinds = ("message.in", "case.new", "owner.decision", "order.status", "follow_up.due", "plan.due")
    for kind in kinds:
        for case, job_id in (("c1", "sales"), ("q1", "quiet")):
            body = {"job": job_id} if kind == "plan.due" else {"case": case}
            store.record_event(f"{kind}-{job_id}", kind, body)
    await engine.tick()
    assert {(k, who) for k, who, _ in woken} == {
        *((k, "c1") for k in kinds[:-1]),
        ("plan.due", "sales"),
        ("case.new", "q1"),
    }
    assert all(store.event_from(source)["kind"] == kind for kind, _, source in woken)
