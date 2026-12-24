"""The front door of Sim Hours' operator contract, against a stand-in for Sim Hours."""

import asyncio
import os
import sys
import threading
import time
from concurrent.futures import CancelledError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from operator_agent.connectors.base import CallFailed, CallUnknown
from operator_agent.registry.loader import load
from simhours import __main__ as start
from simhours.__main__ import connect
from simhours.door import BadCall, Door
from simhours.session import ROOT
from simhours.world import BadNames, Call, Clock, Names, World, missing, read_names
from tests.sim_hours import NAMES, Agent, SimHours
from tests.test_path import OPENING, ScriptedPool, read

DANA = "dana@northwind.example"


async def people(store, world):
    store.add_company("northwind", "Northwind Tours", "small-software-team", {"does": "a booking app"})
    store.add_person("dana", "northwind", "Dana Reyes", DANA, "CTO")
    store.open_case("case-northwind", "sales", "northwind", "new", "harness-changes")
    store.record_event("new-northwind", "case.new", {"case": "case-northwind"})


@pytest.fixture
async def made(tmp_path):
    """Starts agents on one stand-in, and ends whatever is left of them."""
    sim, agents = SimHours(tmp_path), []

    def agent(pool=None, **more) -> Agent:
        agents.append(Agent(sim, tmp_path / "door", pool or ScriptedPool(), **more))
        return agents[-1]

    yield sim, agent
    for a in agents:
        await a.close()


async def test_approve_and_reply(made):
    """From the first message, over the owner's yes in the world, to the answer on a reply."""
    sim, agent = made
    reads = [read("later", quote="not right now")]
    a = agent(ScriptedPool(conversation=[OPENING, {"text": "Of course."}], reader=reads), fill=people)
    assert await sim.start() == {"accepted": True}
    first = await sim.event("e-1")
    assert (first["event_id"], first["status"]) == ("e-1", "handled")
    [asked] = sim.asked
    assert "Northwind" in asked["what"] or "booking app" in asked["what"], "the owner sees the message itself"
    assert sim.mails() == []
    yes = {"ticket": asked["ticket"], "answer": "fine"}
    assert (await sim.event("e-2", "approval.decided", "2027-01-04T10:00:00", yes))["status"] == "handled"
    assert [to for to, _ in sim.mails()] == [DANA]
    mail = {"writer": {"address": DANA}, "words": "Not right now.", "no": "L-77"}
    assert (await sim.event("e-3", "mail.received", "2027-01-05T09:00:00", mail))["status"] == "handled"
    assert len(sim.mails()) == 2
    [reply] = [args for name, args in sim.calls if name == "post_letter" and "answers" in args]
    assert reply["answers"] == "L-77", "it answers the world's own message id"
    assert a.session.store.now() == "2027-01-05T09:00:00"


@pytest.mark.req("APPR-02")
async def test_a_yes_from_the_world_for_something_that_changed_since_sends_nothing(made):
    sim, agent = made
    a = agent(ScriptedPool(conversation=[OPENING, OPENING]), fill=people)
    await sim.start()
    await sim.event("e-1")
    product = a.folder / sim.run / "registries" / "products" / "harness-changes.yaml"
    old = product.read_text(encoding="utf-8")
    product.write_text(old.replace("price_cents: 15000", "price_cents: 17500"), encoding="utf-8")
    yes = {"ticket": "T-1", "answer": "fine"}
    await sim.event("e-2", "approval.decided", "2027-01-04T10:00:00", yes)
    assert sim.mails() == [] and [ask["ticket"] for ask in sim.asked] == ["T-1", "T-2"]
    assert (await sim.event("e-3", "approval.decided", "2027-01-04T11:00:00", yes))["status"] == "ignored"
    assert sim.mails() == [], "the old yes doesn't count for the new text"
    await sim.event("e-4", "approval.decided", "2027-01-04T12:00:00", yes | {"ticket": "T-2"})
    assert len(sim.mails()) == 1


@pytest.mark.req("DOOR-01")
async def test_a_question_about_our_state_never_waits_for_work(made):
    sim, agent = made
    begun, go_on = asyncio.Event(), asyncio.Event()

    class Slow(ScriptedPool):
        async def complete(self, *args, **more):
            begun.set()
            await go_on.wait()
            return await super().complete(*args, **more)

    agent(Slow(conversation=[OPENING]), fill=people)
    assert (await sim.ask("status", run=None)) == {"state": "idle"}
    await sim.start()
    work = asyncio.create_task(sim.event("e-1"))
    await begun.wait()
    started = time.monotonic()
    about = await sim.ask("describe", run=None, kind="health")
    assert (about["contract"], about["contract_version"], about["version"]) == ("operator", "1", "abc1234")
    assert (await sim.ask("status"))["state"] in ("working", "restarting")
    assert time.monotonic() - started < 1
    go_on.set()
    assert (await work)["status"] == "handled"
    assert (await sim.ask("status"))["state"] == "idle"


@pytest.mark.req("DOOR-02")
async def test_a_session_begins_once_however_often_it_is_asked_for(made):
    sim, agent = made
    first = agent(fill=people)
    answers = await asyncio.gather(sim.start(), sim.start())
    await sim.event("e-1", at="2027-01-06T09:00:00")
    session = first.session
    assert (
        await sim.start(virtual_now="2027-01-04T09:00:00Z") == {"accepted": True} == answers[0] == answers[1]
    )
    assert first.session is session and session.store.now() == "2027-01-06T09:00:00"
    await first.close()
    second = agent()
    assert await sim.start() == {"accepted": True}
    assert second.session.store.now() == "2027-01-06T09:00:00"


@pytest.mark.req("DOOR-03")
async def test_a_repeated_event_gets_its_first_answer_and_no_second_deed(made):
    sim, agent = made
    a = agent(ScriptedPool(conversation=[OPENING]), fill=people)
    await sim.start()
    at_once = await asyncio.gather(*(sim.event("e-1") for _ in range(3)))
    assert at_once[0] == at_once[1] == at_once[2] and len(sim.asked) == 1
    yes = {"ticket": "T-1", "answer": "fine"}
    once = await sim.event("e-2", "approval.decided", payload=yes)
    assert once["status"] == "handled" and len(sim.mails()) == 1
    await a.close()
    agent()
    assert await sim.event("e-2", "approval.decided", payload=yes) == once
    # the same decision as a new event changes nothing either
    assert (await sim.event("e-3", "approval.decided", payload=yes))["status"] == "ignored"
    assert len(sim.mails()) == 1


@pytest.mark.req("DOOR-03", "ONCE-03")
async def test_another_run_with_the_same_event_ids_starts_from_nothing(made):
    sim, agent = made
    a = agent(ScriptedPool(conversation=[OPENING, OPENING]), fill=people)
    await sim.start()
    await sim.event("e-1", at="2027-01-08T09:00:00")
    sim.run, sim.now = "run-2", "2027-01-04T09:00:00"
    await sim.start()
    assert (await sim.event("e-1", at="2027-01-05T09:00:00"))["status"] == "handled"
    assert len(sim.asked) == 2, "the second run's owner is asked as well"
    assert a.session.store.now() == "2027-01-05T09:00:00"
    assert a.door.sessions["run-1"].store.now() == "2027-01-08T09:00:00"
    assert (await sim.offer("deliver", {}, run="run-3"))["error"] and len(sim.asked) == 2


async def test_an_event_that_comes_late_or_names_no_run_is_still_worked_on(made):
    sim, agent = made
    a = agent(fill=people)
    await sim.start()
    await sim.event("e-1", at="2027-01-08T09:00:00")
    assert (await sim.event("e-0", at="2027-01-07T09:00:00", run=None))["status"] == "handled"
    assert a.session.store.now() == "2027-01-08T09:00:00", "time doesn't go back"
    assert a.session.store.event_from("e-0")["at"] == "2027-01-07T09:00:00"


@pytest.mark.req("DOOR-04")
async def test_work_that_takes_longer_than_the_deadline_is_answered_in_time_and_goes_on(made):
    sim, agent = made
    go_on = asyncio.Event()

    class Slow(ScriptedPool):
        async def complete(self, *args, **more):
            await go_on.wait()
            return await super().complete(*args, **more)

    a = agent(Slow(conversation=[OPENING]), fill=people)
    await sim.start()
    started = time.monotonic()
    hurried = asyncio.create_task(sim.event("e-1", deadline_s=12.5))
    await asyncio.sleep(0.1)
    patient = asyncio.create_task(sim.event("e-1", deadline_s=60))
    first = await hurried
    assert first["status"] == "accepted" and time.monotonic() - started < 3
    go_on.set()
    for _ in range(200):
        if a.session.store.event_from("e-1")["status"] == "done":
            break
        await asyncio.sleep(0.02)
    assert len(sim.asked) == 1 and a.session.store.event_from("e-1")["status"] == "done"
    assert await patient == await sim.event("e-1") == first, "also when the work is done by now"


@pytest.mark.req("DOOR-05")
async def test_after_a_stop_nothing_is_written_to_the_world_any_more(made):
    sim, agent = made
    a = agent(ScriptedPool(conversation=[OPENING]), fill=people)
    await sim.start()
    await sim.event("e-1")
    stop = {"stop_id": "s-1", "reason": "enough", "virtual_now": "2027-01-04T09:30:00Z"}
    assert await sim.ask("stop", stop) == {"stopped": True, "open_actions": 0}
    calls = len(sim.calls)
    with pytest.raises(CallUnknown, match="stopped"):
        await a.session.world.ask(NAMES.calls["mail.send"], {}, "k")
    yes = {"ticket": "T-1", "answer": "fine"}
    assert (await sim.event("e-2", "approval.decided", "2027-01-05T09:00:00", yes))["status"] == "deferred"
    assert (await sim.event("e-3", at="2027-01-20T09:00:00"))["status"] == "deferred"
    assert (await sim.ask("status"))["state"] == "stopped"
    await a.close()
    b = agent()
    assert await sim.ask("stop", stop) == {"stopped": True, "open_actions": 0}
    await sim.event("e-4", at="2027-01-21T09:00:00")
    assert (await sim.ask("status"))["state"] == "stopped"
    assert len(sim.calls) == calls and sim.mails() == []
    assert b.session.world.stopped, "also below the engine, in case something there asks anyway"


@pytest.mark.req("DOOR-05")
async def test_a_stop_waits_for_a_call_that_is_already_out_and_counts_what_is_unclear(made):
    sim, agent = made
    out, arrive = asyncio.Event(), asyncio.Event()
    act = sim._act

    async def slow(name, args):
        if name == "post_letter":
            out.set()
            await arrive.wait()
        return await act(name, args)

    sim._act = slow
    agent(ScriptedPool(conversation=[OPENING]), fill=people)
    await sim.start()
    await sim.event("e-1")
    asyncio.get_running_loop().call_later(0.3, arrive.set)
    yes = asyncio.create_task(
        sim.event("e-2", "approval.decided", payload={"ticket": "T-1", "answer": "fine"})
    )
    await out.wait()
    stopped = await sim.ask("stop", {"stop_id": "s-1", "reason": "", "virtual_now": "2027-01-04T09:30:00Z"})
    assert arrive.is_set() and len(sim.mails()) == 1 and stopped["open_actions"] in (0, 1)
    await yes


@pytest.mark.req("DOOR-06")
async def test_a_contract_check_gets_proper_answers_and_starts_nothing(made):
    sim, agent = made
    a = agent()  # its pool has no answers, so any model call would fail
    start = sim.envelope(url="synthetic://contract-check", run_id="check")
    assert await sim.ask("start_session", start, run=None) == {"accepted": True}
    event = {"event_id": "x", "kind": "anything", "virtual_now": "not a time", "payload": {}}
    first = await sim.ask("deliver", event, run=None)
    assert first == await sim.ask("deliver", event, run=None) == {"event_id": "x", "status": "ignored"}
    assert await sim.ask("status", run=None) == {"state": "idle"}
    stop = {"stop_id": "s", "reason": "check", "virtual_now": "x"}
    assert await sim.ask("stop", stop, run=None) == {"stopped": True, "open_actions": 0}
    assert a.door.sessions == {"check": None} and sim.calls == []
    assert not list(a.folder.glob("*/records.db")) and not list(a.folder.glob("*/start.json"))


@pytest.mark.req("DOOR-06")
async def test_a_contract_check_beside_a_run_never_reaches_the_run(made):
    sim, agent = made
    a = agent(fill=people)
    await sim.start()
    start = sim.envelope(url="synthetic://contract-check", run_id="check")
    await sim.ask("start_session", start, run=None)
    await sim.ask("stop", {"stop_id": "s", "reason": "", "virtual_now": "x"}, run=None)
    assert (await sim.ask("status"))["state"] != "stopped" and a.session.store.switch("kill") != "on"


@pytest.mark.req("DOOR-07")
@pytest.mark.parametrize(
    "kind, payload",
    [
        ("owner.changed", {"what": "a price"}),
        ("mail.received", {"from": DANA, "body": "other names than we know"}),
        ("approval.decided", {"ticket": "T-1", "answer": "perhaps"}),
    ],
)
async def test_what_has_no_name_is_said_out_loud_and_never_guessed(made, kind, payload):
    sim, agent = made
    a = agent(ScriptedPool(conversation=[OPENING]), fill=people)
    await sim.start()
    await sim.event("e-1")
    assert (await sim.event("e-2", kind, "2027-01-05T09:00:00", payload))["status"] == "deferred"
    assert any(kind in str(line) and "world.yaml" in str(line) for line in a.said)
    assert a.session.store.now() == "2027-01-05T09:00:00" and sim.mails() == []
    [saved] = (a.folder / sim.run / "seen").glob(f"{kind}.json")
    text = saved.read_text(encoding="utf-8")
    assert all(name in text for name in payload) and "other names" not in text, "the fields, never the words"


@pytest.mark.req("DOOR-07")
async def test_what_nobody_can_read_is_refused_and_the_rest_goes_on(made):
    sim, agent = made
    agent(fill=people)
    await sim.start()
    for tool, args in [
        ("deliver", {}),
        ("deliver", {"event_id": "e", "kind": "tick", "virtual_now": 5}),
        ("sing", {}),
    ]:
        assert (await sim.offer(tool, args))["error"] == {"code": "invalid_call"}
    assert (await sim.event("e", at="2027-01-05T09:00:00"))["status"] == "handled", "a refusal isn't kept"


def holding(sim, folder) -> set[str]:
    """The files that have the world's token in them."""
    files = [f for f in folder.rglob("*") if f.is_file()]
    return {f.name for f in files if sim.TOKEN.encode() in f.read_bytes()}


@pytest.mark.req("DOOR-08")
@pytest.mark.parametrize("look", [False, True])
async def test_the_worlds_token_is_in_one_file_and_gone_after_a_stop(made, tmp_path, look):
    sim, agent = made
    a = agent(fill=people, look=look)
    await sim.start()
    await sim.event("e-1")
    assert holding(sim, tmp_path) == {"start.json"}
    await sim.ask("stop", {"stop_id": "s-1", "reason": "", "virtual_now": "2027-01-04T09:30:00Z"})
    assert holding(sim, tmp_path) == set() and not any(sim.TOKEN in str(line) for line in a.said)
    heard = sim.heard
    await a.close()
    agent(fill=people, look=look)
    assert (await sim.ask("status"))["state"] == ("idle" if look else "stopped")
    await asyncio.sleep(0.1)
    assert sim.heard == heard, "a world that was stopped isn't asked for anything"


@pytest.mark.req("DOOR-08")
async def test_the_worlds_token_goes_only_to_sim_hours(made, tmp_path):
    sim, agent = made
    agent(fill=people)
    refused = await sim.offer("start_session", sim.envelope(url="https://elsewhere.example/mcp"))
    assert refused["error"] and holding(sim, tmp_path) == set() and sim.heard == 0
    with pytest.raises(BadCall, match="isn't Sim Hours"):
        connect(sim.envelope(url="https://elsewhere.example/mcp"))
    for bad in ("https://10academy.org.evil.example/mcp", "https://evil10academy.org/mcp"):
        with pytest.raises(BadCall):
            connect(sim.envelope(url=bad))


@pytest.mark.req("DOOR-09", "ONCE-07")
async def test_an_answer_the_world_loses_after_acting_makes_no_second_mail(made):
    sim, agent = made
    a = agent(ScriptedPool(conversation=[OPENING]), fill=people)
    await sim.start()
    await sim.event("e-1")
    sim.lose = 4
    await sim.event("e-2", "approval.decided", payload={"ticket": "T-1", "answer": "fine"})
    await sim.event("e-3", at="2027-01-04T12:00:00")
    await sim.event("e-4", at="2027-01-04T15:00:00")
    assert len(sim.mails()) == 1
    [item] = [i for i in a.session.store.items("sent", "unknown") if i["contact"]]
    assert item["status"] == "sent"
    mail = a.session.engine.connectors["mail"].operations["send"]
    assert (mail.takes_key, mail.read_back) == (True, "sent")


@pytest.mark.req("ONCE-07")
async def test_a_world_without_keys_or_a_way_to_look_leaves_the_unclear_send_to_the_owner(made, monkeypatch):
    sim, agent = made
    bare = NAMES.model_copy(deep=True)
    bare.calls["mail.send"].key = None
    del bare.calls["mail.sent"]
    monkeypatch.setattr("tests.sim_hours.NAMES", bare)
    a = agent(ScriptedPool(conversation=[OPENING]), fill=people)
    await sim.start()
    await sim.event("e-1")
    mail = a.session.engine.connectors["mail"].operations["send"]
    assert (mail.takes_key, mail.read_back) == (False, None)
    with pytest.raises(CallUnknown, match="can't look up"):
        await a.session.engine.connectors["mail"].read("sent", "k")
    lost, act = [], sim._act

    async def loses_letters(name, args):
        if name != "post_letter":
            return await act(name, args)
        lost.append(args)
        sim.lose = 1
        return {}

    sim._act = loses_letters
    await sim.event("e-2", "approval.decided", payload={"ticket": "T-1", "answer": "fine"})
    for hour in (12, 15, 18):
        await sim.event(f"t-{hour}", at=f"2027-01-04T{hour}:00:00")
    assert len(lost) == 1, "never sent blindly again"
    assert any("settle" in args.get("words", "") for name, args in sim.calls if name == "tell")


@pytest.mark.req("DOOR-10")
async def test_a_session_goes_on_after_a_crash_and_loses_no_event(made):
    sim, agent = made

    class Dies(ScriptedPool):
        async def complete(self, *args, **more):
            begun.set()
            await asyncio.sleep(60)

    begun = asyncio.Event()
    first = agent(Dies(), fill=people)
    await sim.start()
    lost = asyncio.create_task(sim.event("e-1", message="m-lost"))
    await begun.wait()
    await first.die()
    second = agent(ScriptedPool(conversation=[OPENING]), fill=people)
    assert (await sim.ask("status"))["state"] in ("restarting", "working", "idle")
    sim.inbox.put_nowait(sim.offered["m-lost"])  # the relay hands it out again after 30 seconds
    assert (await lost)["status"] == "handled"
    assert len(sim.asked) == 1 and second.session.store.now() == "2027-01-04T09:00:00"


@pytest.mark.req("DOOR-10")
async def test_a_second_process_waits_until_the_first_is_gone(made):
    sim, agent = made
    first = agent(fill=people)
    await sim.start()
    second = agent(fill=people)
    await asyncio.sleep(1)
    assert second.door.sessions == {} and not second.task.done()
    await first.close()
    assert (await sim.event("e-1"))["status"] == "handled"
    assert second.session.store.now() == sim.now


async def test_a_run_that_is_over_is_not_opened_again(made):
    sim, agent = made
    first = agent(fill=people)
    start = sim.envelope()
    start["world"]["expires_at"] = "2026-01-01T00:00:00Z"
    await sim.ask("start_session", start)
    await first.close()
    second = agent()
    assert await sim.ask("status") == {"state": "idle"} and second.door.sessions == {}
    assert sim.TOKEN not in (second.folder / sim.run / "start.json").read_text(encoding="utf-8")


async def test_only_looking_saves_the_tools_and_events_and_works_on_nothing(made):
    sim, agent = made
    a = agent(look=True)
    assert await sim.start() == {"accepted": True}
    got = await sim.event("e-1", "mail.received", payload={"from": DANA, "body": "Hello", "api_key": "k-1"})
    assert got["status"] == "ignored"
    seen = "\n".join(f.read_text(encoding="utf-8") for f in (a.folder / sim.run / "seen").glob("*.json"))
    assert "post_letter" in seen and '"body": "Hello"' in seen
    assert sim.TOKEN not in seen and "k-1" not in seen
    assert not list(a.folder.glob("*/records.db")) and sim.calls == []


async def test_an_order_moves_through_the_worlds_states(made):
    sim, agent = made
    a = agent(fill=people)
    await sim.start()
    await sim.event("e-1")
    delivery = a.session.engine.connectors["delivery"]
    order = {"order_id": "k", "client_name": "Northwind", "request_text": "Two changes"}
    assert await delivery.read("order_status", "k") is None
    delivery.calls["order_status"].absent.clear()
    with pytest.raises(CallFailed, match="no_such_job"):  # only the codes named there mean that it isn't
        await delivery.read("order_status", "k")
    await delivery.call("submit_order", order, "k")
    assert (await delivery.read("order_status", "k"))["state"] == "queued"


def test_a_run_never_leaves_its_folder(tmp_path):
    door = Door(tmp_path / "door", None, None, version="1")
    for run in ("../../evil", "a/b", "C:\\x", "", "x" * 300, "ok-1.2"):
        place = door._place(run).parent
        assert place.parent == tmp_path / "door", run
    door.kept.close()


def test_our_records_keep_the_time_of_the_place_where_the_session_began():
    nairobi, london = Clock("2027-01-04T09:00:00+03:00"), Clock("2027-01-04T09:00:00Z")
    assert nairobi.ours("2027-01-04T09:00:00+03:00") == "2027-01-04T09:00:00"
    assert nairobi.ours("2027-01-04T07:00:00.250Z") == "2027-01-04T10:00:00"
    assert nairobi.theirs("2027-01-04T10:00:00") == "2027-01-04T10:00:00+03:00"
    assert london.theirs("2027-01-04T10:00:00") == "2027-01-04T10:00:00Z"


@pytest.mark.req("DOOR-07")
def test_a_name_that_is_wrong_or_not_there_is_told_before_anything_starts(tmp_path, monkeypatch, capsys):
    reg, file = load(ROOT / "registries"), tmp_path / "world.yaml"
    assert missing(NAMES, reg) == []
    assert {"mail.send", "owner.ask", "calendar.slots", "mail", "decisions"} <= set(missing(Names(), reg))
    for text in ("calls: {mail.sned: {tool: x}}", "calls: {mail.send: {tol: x}}", "wakes: [", "extra: 1"):
        file.write_text(text, encoding="utf-8")
        with pytest.raises(BadNames, match="world.yaml"):
            read_names(file)

    def ends(*args):
        monkeypatch.setattr("sys.argv", ["simhours", *args])
        with pytest.raises(SystemExit) as e:
            start.main()
        return e.value.code, capsys.readouterr().err

    monkeypatch.setattr(start, "serve", None)  # nothing below may come as far as this
    monkeypatch.setattr(start, "read_names", Names)
    monkeypatch.delenv("SIMHOURS_RELAY_KEY", raising=False)
    code, why = ends("--look")
    assert code == 2 and "SIMHOURS_RELAY_KEY" in why
    monkeypatch.setenv("SIMHOURS_RELAY_KEY", "k")
    code, why = ends("--key", "A")
    assert code == 2 and "mail.send" in why
    monkeypatch.setattr(start, "read_names", lambda: NAMES)
    monkeypatch.setattr(start, "FILL", None)
    code, why = ends("--key", "A")
    assert code == 2 and "companies" in why


async def test_a_value_keeps_its_type_and_is_left_out_when_there_is_none():
    class Echo:
        async def call(self, tool, **args):
            return {"id": 7, "got": args}

    world = World(Echo(), Clock("2027-01-04T09:00:00Z"))
    args = {
        "n": "{count}",
        "names": "{who}",
        "at": "{start}",
        "line": "Re: {topic}",
        "none": "{gone}",
        "fixed": 3,
    }
    values = {"count": 2, "who": ["a", "b"], "start": "2027-01-05T10:00:00", "topic": "x"}
    asked = await world.ask(
        Call(tool="t", args=args, key="once", gives={"id": "id", "got": "got"}), values, "k"
    )
    got = {
        "n": 2,
        "names": ["a", "b"],
        "at": "2027-01-05T10:00:00Z",
        "line": "Re: x",
        "fixed": 3,
        "once": "k",
    }
    assert asked == {"id": 7, "got": got}


class Web(ThreadingHTTPServer):
    """The stand-in on a real port, for a process of its own."""

    def __init__(self, sim: SimHours):
        self.loop, web = asyncio.get_running_loop(), self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["content-length"]))
                request = httpx.Request(
                    "POST", f"http://x{self.path}", headers=dict(self.headers), content=body
                )
                try:
                    got = asyncio.run_coroutine_threadsafe(sim.handle(request), web.loop).result()
                except CancelledError:  # the test is over and a long poll was still open
                    return
                self.send_response(got.status_code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(got.content)))
                self.end_headers()
                self.wfile.write(got.content)

            def log_message(self, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        self.daemon_threads = True
        threading.Thread(target=self.serve_forever, daemon=True).start()


@pytest.mark.req("DOOR-01", "DOOR-06")
async def test_the_command_itself_passes_a_contract_check(tmp_path):
    sim = SimHours(tmp_path)
    web = Web(sim)
    env = os.environ | {"SIMHOURS_RELAY_KEY": sim.KEY, "PYTHONPATH": str(ROOT)}
    env |= {"SIMHOURS_RELAY_URL": f"http://127.0.0.1:{web.server_port}/relay"}
    command = [sys.executable, "-m", "simhours", "--look", "--folder", str(tmp_path / "door")]
    process = await asyncio.create_subprocess_exec(*command, env=env, cwd=ROOT, stdout=-1, stderr=-2)
    try:
        assert set(await sim.ask("describe", kind="health", run=None)) >= {"contract", "version", "name"}
        start = sim.envelope(url="synthetic://contract-check")
        assert await sim.ask("start_session", start) == {"accepted": True}
        assert (await sim.event("e-1"))["event_id"] == "e-1"
        assert await sim.ask("status") == {"state": "idle"}
        assert (await sim.ask("stop", {"stop_id": "s", "reason": "", "virtual_now": start["virtual_now"]}))[
            "stopped"
        ]
    finally:
        process.kill()
        said = (await process.stdout.read()).decode()
        await process.wait()
        web.shutdown()
    assert "Waiting for Sim Hours" in said and sim.KEY not in said and sim.heard == 0
