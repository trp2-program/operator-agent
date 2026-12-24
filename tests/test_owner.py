import asyncio
import json
import re
import subprocess
import sys
import time
from dataclasses import replace
from importlib.metadata import entry_points
from pathlib import Path

import pytest

from operator_agent import cli
from operator_agent.claims import Git, loader
from operator_agent.connectors.base import CATALOG
from operator_agent.connectors.ours import sandbox
from operator_agent.core import vocab
from operator_agent.core.inbox import receive
from operator_agent.core.policy import tier_for
from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.effects.dispatch import dispatch
from operator_agent.effects.request import request_effect

ROOT = Path(__file__).resolve().parent.parent
PRICE = frozenset({"price_named"})


@pytest.fixture(scope="module")
def reg():
    return loader(ROOT / "registries", Git())()


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "records.db", "run-1")
    s.start_clock("2027-01-04T09:00:00")
    s.add_person("dana", "northwind", "Dana Reyes", "dana@northwind.example")
    s.add_person("lee", "northwind", "Lee Park", "lee@northwind.example")
    s.open_case("c1", "sales", "northwind", "in_conversation", "harness-changes")
    return s


@pytest.fixture
def services(tmp_path):
    return sandbox(tmp_path / "services.db")


def newer(reg, section="products"):
    """The registry after the owner changed something."""
    return replace(reg, versions=reg.versions | {section: "changed"})


def reply(store, reg, person="dana", answered="msg-7", text="Here is how it works.", flags=frozenset()):
    params = {"person": person, "answered": answered, "text": text}
    return request_effect(store, reg, "send-reply", params, case_id="c1", actor="conversation", flags=flags)


def nudge(store, reg, step, person="dana", campaign="intro"):
    params = {"person": person, "campaign": campaign, "step": step, "text": "Hello."}
    return request_effect(store, reg, "send-message", params, case_id="c1", actor="conversation")


def status(store, item):
    return store.item(item["key"])["status"]


def notices(services):
    return [n["subject"] for n in services["owner"].all()]


# opt-outs and contact limits


@pytest.mark.req("SAFE-01")
async def test_nobody_who_opted_out_is_contacted_by_any_job(store, reg, services):
    owner.stop_contact(store, "dana", "opted_out", "msg-9")
    items = [reply(store, reg), nudge(store, reg, 0, campaign="another-job")]
    await dispatch(store, reg, services)
    assert services["mail"].all() == []
    for item in items:
        row = store.item(item["key"])
        assert (row["status"], row["reason"]) == ("cancelled", "dana is opted out")


@pytest.mark.req("SAFE-02")
async def test_an_opt_out_before_the_send_cancels_it_even_if_it_was_approved(store, reg, services):
    ready, waiting = reply(store, reg), reply(store, reg, answered="msg-8", flags=PRICE)
    owner.approve(store, reg, 1)
    owner.stop_contact(store, "dana", "opted_out", "msg-9")
    await dispatch(store, reg, services)
    assert status(store, ready) == status(store, waiting) == "cancelled"
    assert services["mail"].all() == []


@pytest.mark.req("SAFE-02")
async def test_the_recheck_itself_stops_an_opted_out_person(store, reg, services):
    item = reply(store, reg)
    store.set_contact("dana", "opted_out")
    await dispatch(store, reg, services)
    assert status(store, item) == "cancelled" and services["mail"].all() == []


@pytest.mark.req("SAFE-01")
async def test_people_they_ask_us_to_leave_out_are_left_out(store, reg, services):
    item = reply(store, reg, person="lee")
    owner.stop_contact(store, "dana", "opted_out", "msg-9", also=("lee",))
    await dispatch(store, reg, services)
    assert status(store, item) == "cancelled" and services["mail"].all() == []


@pytest.mark.req("SAFE-03")
async def test_a_colleague_of_someone_who_opted_out_waits_for_the_owner(store, reg, services):
    drafted_before = reply(store, reg, person="lee")
    owner.stop_contact(store, "dana", "opted_out", "msg-9")
    drafted_after = reply(store, reg, person="lee", answered="msg-8")
    await dispatch(store, reg, services)
    assert status(store, drafted_before) == status(store, drafted_after) == "waiting"
    for a in store.approvals(open_only=True):
        owner.approve(store, reg, a["id"])
    await dispatch(store, reg, services)
    assert len(services["mail"].all()) == 2


@pytest.mark.req("SAFE-08")
async def test_follow_ups_keep_three_days_apart_and_stop_after_two(store, reg, services):
    nudge(store, reg, 0)
    await dispatch(store, reg, services)
    nudge(store, reg, 1)
    store.advance("2027-01-07T08:59:59")
    await dispatch(store, reg, services)
    assert len(services["mail"].all()) == 1
    store.advance("2027-01-07T09:00:00")
    await dispatch(store, reg, services)
    assert len(services["mail"].all()) == 2
    store.advance("2027-01-11T09:00:00")
    nudge(store, reg, 0, campaign="another-job")
    await dispatch(store, reg, services)
    assert len(services["mail"].all()) == 3
    store.advance("2027-03-01T09:00:00")
    last = nudge(store, reg, 1, campaign="another-job")
    await dispatch(store, reg, services)
    assert status(store, last) == "cancelled" and len(services["mail"].all()) == 3


@pytest.mark.req("SAFE-10")
async def test_every_message_says_an_ai_wrote_it_and_how_to_stop(store, reg, services):
    nudge(store, reg, 0)
    reply(store, reg, person="lee")
    await dispatch(store, reg, services)
    texts = [m["text"] for m in services["mail"].all()]
    assert len(texts) == 2
    assert all("AI assistant" in t and 'Reply "stop"' in t for t in texts)


# approvals


@pytest.mark.req("APPR-02")
async def test_an_approval_covers_only_the_exact_text(store, reg, services):
    item = reply(store, reg, flags=PRICE)
    owner.approve(store, reg, 1)
    payload = item["payload"].replace("how it works", "a better price")
    store.db.execute("UPDATE outbox SET payload=?, payload_hash='new' WHERE key=?", (payload, item["key"]))
    await dispatch(store, reg, services)
    assert status(store, item) == "draft" and services["mail"].all() == []


@pytest.mark.req("APPR-02")
@pytest.mark.parametrize("section", ["products", "rules", "claims"])
async def test_a_price_rule_or_claim_change_voids_an_approval(store, reg, services, section):
    item = reply(store, reg, flags=PRICE)
    owner.approve(store, reg, 1)
    await dispatch(store, newer(reg, section), services)
    assert status(store, item) == "draft" and services["mail"].all() == []
    assert store.approval(1)["decision"] == "void"


@pytest.mark.req("APPR-02")
def test_approving_after_a_price_change_is_refused(store, reg):
    item = reply(store, reg, flags=PRICE)
    assert owner.approve(store, newer(reg), 1) == "void"
    assert status(store, item) == "draft"


@pytest.mark.req("APPR-04")
async def test_a_message_written_before_a_price_change_is_redrafted_and_not_sent(store, reg, services):
    item = reply(store, reg, text="It is $150.")
    now = newer(reg)
    await dispatch(store, now, services)
    assert status(store, item) == "draft" and services["mail"].all() == []
    (woken,) = [e for e in store.pending_events() if e["kind"] == "owner.decision"]
    assert json.loads(woken["body"])["case"] == "c1"
    reply(store, now, text="It is $175.")
    await dispatch(store, now, services)
    assert [m["text"].split("\n")[0] for m in services["mail"].all()] == ["It is $175."]


async def test_the_owners_edit_is_what_goes_out(store, reg, services):
    reply(store, reg, text="Hello there.", flags=PRICE)
    owner.approve(store, reg, 1, text="Hi Dana.")
    await dispatch(store, reg, services)
    (sent,) = services["mail"].all()
    assert sent["text"].startswith("Hi Dana.") and "AI assistant" in sent["text"]


async def test_a_rejected_item_never_goes_and_cannot_be_answered_twice(store, reg, services):
    item = reply(store, reg, flags=PRICE)
    owner.reject(store, 1, "too pushy")
    with pytest.raises(owner.NotOpen):
        owner.approve(store, reg, 1)
    await dispatch(store, reg, services)
    assert status(store, item) == "cancelled" and services["mail"].all() == []


@pytest.mark.req("APPR-03")
async def test_silence_gets_one_reminder_and_is_never_a_yes(store, reg, services):
    item = reply(store, reg, flags=PRICE)
    for at in ("2027-01-05T08:59:59", "2027-01-05T09:00:00", "2027-01-06T09:00:00", "2027-01-20T09:00:00"):
        store.advance(at)
        owner.remind(store, reg)
        await dispatch(store, reg, services)
        assert ("approval 1 reminder" in notices(services)) == (at >= "2027-01-05T09:00:00")
    assert notices(services) == ["approval 1", "approval 1 reminder"]
    assert status(store, item) == "waiting" and services["mail"].all() == []


# the kill switch and the owner's commands


@pytest.mark.req("SAFE-07")
async def test_no_effect_starts_after_the_kill_command(store, reg, tmp_path):
    starts = []

    class Slow:
        operations = CATALOG["mail"]

        async def call(self, operation, request, key):
            starts.append(time.monotonic())
            await asyncio.sleep(0.05)
            return {"id": "m"}

        async def read(self, operation, ref):
            return None

    for n in range(12):
        reply(store, reg, answered=f"msg-{n}")
    sending = asyncio.create_task(dispatch(store, reg, {"mail": Slow()}))
    await asyncio.sleep(0.12)
    owner.kill(Store(tmp_path / "records.db", "run-1"))
    killed_at = time.monotonic()
    await sending
    assert 0 < len(starts) < 12 and max(starts) <= killed_at
    assert await dispatch(store, reg, {"mail": Slow()}) == []
    owner.resume(store)
    await dispatch(store, reg, {"mail": Slow()})
    assert len(starts) == 12


@pytest.mark.req("OWN-03")
def test_kill_and_approve_work_without_any_model(store, reg, tmp_path):
    item = reply(store, reg, flags=PRICE)
    script = (
        "import sys; sys.modules['openai'] = None; sys.modules['operator_agent.models'] = None\n"
        "from operator_agent.cli import main\n"
        "db = ['--db', sys.argv[1]]\n"
        "main([*db, 'kill']); main([*db, 'approvals']); main([*db, 'approve', '1'])\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", script, tmp_path / "records.db"], cwd=ROOT, capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    assert "Stopped." in out.stdout and "Here is how it works." in out.stdout
    assert store.switch("kill") == "on" and status(store, item) == "ready"


@pytest.mark.parametrize("found", sorted(vocab.FLOORS))
def test_what_code_found_in_the_content_raises_the_tier_by_itself(reg, found):
    """No entry has to ask for it, so a loose entry can't lower it."""
    tier = tier_for("reply_from_approved_claims", "act", reg.jobs["sales"], frozenset({found}))
    assert vocab.rank(tier) >= vocab.rank("wait")


def test_a_reply_after_the_case_ended_is_still_heard(store):
    store.update_case("c1", end_state="no_reply")
    event = receive(store, "dana@northwind.example", "m-1", "Sorry, I was away.")
    assert event is not None and [e["id"] for e in store.pending_events()] == [event]


@pytest.mark.req("SAFE-07")
def test_a_command_finds_the_run_it_is_for_and_a_kill_stops_them_all(tmp_path, capsys):
    path = str(tmp_path / "records.db")
    first = Store(path, "week-1")
    first.start_clock("2027-01-04T09:00:00")
    cli.main(["--db", path, "kill"])
    assert first.switch("kill") == "on"
    cli.main(["--db", path, "resume"])
    second = Store(path, "week-2")
    second.start_clock("2027-01-04T09:00:00")
    cli.main(["--db", path, "kill"])
    assert first.switch("kill") == second.switch("kill") == "on"
    cli.main(["--db", path, "--run", "week-2", "resume"])
    assert (first.switch("kill"), second.switch("kill")) == ("on", "off")
    for args, says in [
        (["--db", path, "approvals"], "week-1, week-2"),
        (["--db", path, "--run", "week-3", "kill"], "week-1, week-2"),
        (["--db", str(tmp_path / "none.db"), "kill"], "none.db"),
    ]:
        with pytest.raises(SystemExit, match=says):
            cli.main(args)
    assert not (tmp_path / "none.db").exists()


def test_every_command_a_notice_names_can_be_typed():
    [script] = [e for e in entry_points(group="console_scripts") if e.name == "operator-agent"]
    assert script.load() is cli.main
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "operator_agent").rglob("*.py"))
    named = set(re.findall(r"operator-agent ([a-z][a-z-]+)", code))
    commands = next(a.choices for a in cli.parser()._actions if isinstance(a.choices, dict))
    assert {"opt-out", "try-again"} <= named <= commands.keys()
