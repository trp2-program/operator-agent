"""The goal report, the daily brief and what the owner is told."""

import json

import pytest

from operator_agent import reports
from operator_agent.core.errors import Outage
from operator_agent.core.store import Store
from operator_agent.effects.request import notify
from operator_agent.registry.schemas import Goal
from tests.test_path import ScriptedPool, World, folder, read  # noqa: F401

GOAL = Goal(id="calls", job="sales", measure="call_booked", target=2, within_days=28)


def reach(w, case, at):
    w.store.advance(at)
    w.store.log("case.moved", {"case": case, "to": "call_booked"})


@pytest.mark.req("GOAL-01", "GOAL-02")
async def test_a_week_ends_with_the_measure_against_the_goal_and_says_why_it_is_at_risk(folder):  # noqa: F811
    w = World(folder, ScriptedPool())
    await w.engine.tick()
    w.store.record_event("x", "ping", {})
    w.store.advance("2027-01-11T09:00:00")
    await w.engine.tick()
    [r] = w.store.logged("goal.report")
    assert (r["week"], r["count"], r["target"], r["status"]) == (1, 0, 5, "at_risk")
    assert "0 of 5" in r["text"] and "2 companies started, 0 wrote back" in r["text"]
    await w.engine.tick()
    assert sum(t.startswith("Week 1:") for t in w.told()) == 1
    w.store.advance("2027-01-26T09:00:00")
    await w.engine.tick()
    assert [r["week"] for r in w.store.logged("goal.report")] == [1, 2, 3]


@pytest.mark.req("GOAL-01")
def test_each_case_counts_once_and_only_until_the_week_ended(folder):  # noqa: F811
    w = World(folder, ScriptedPool())
    w.store.record_event("x", "ping", {})
    reach(w, "case-northwind", "2027-01-06T09:00:00")
    reach(w, "case-northwind", "2027-01-07T09:00:00")
    reach(w, "case-otherco", "2027-01-20T09:00:00")
    status = {
        end: reports.goal_report(w.store, GOAL, end)[0]["status"]
        for end in ("2027-01-11T09:00:00", "2027-01-21T09:00:00")
    }
    assert reports.standing(w.store, GOAL, "2027-01-11T09:00:00")["count"] == 1
    assert list(status.values()) == ["on_track", "reached"]
    assert (
        reports.goal_report(w.store, GOAL.model_copy(update={"target": 9}), "2027-02-01T09:00:00")[0][
            "status"
        ]
        == "missed"
    )


@pytest.mark.req("OWN-01")
async def test_the_brief_is_counted_from_the_records_once_a_day(folder):  # noqa: F811
    pool = ScriptedPool(
        reader=[read(), read(topics=["price"])], conversation=[{"text": "Yes."}, {"text": "[[price]]."}]
    )
    w = World(folder, pool)
    await w.hear("Do you use GitHub?")
    await w.hear("What does it cost?", person="kit", company="otherco")
    w.store.advance("2027-01-05T07:00:00")
    await w.engine.tick()
    await w.engine.tick()
    [b] = [t for t in w.told() if t.startswith("Brief for 2027-01-04")]
    lines = dict(line.split(": ", 1) for line in b.splitlines()[1:])
    sent = [i for i in w.store.items("sent") if i["effect"] == "send-reply"]
    assert lines["Done"] == f"1 send-reply (#{sent[0]['id']})."
    [a] = w.store.approvals(open_only=True)
    assert lines["Waiting for you"].startswith(f"[{a['id']}] send-reply for case-otherco")
    assert lines["Cases"] == "2 in conversation." and "first on 2027-01-07" in lines["Next"]
    w.store.advance("2027-01-08T07:00:00")
    await w.engine.tick()
    assert [b["day"] for b in w.store.logged("brief")] == ["2027-01-04", "2027-01-07"]


@pytest.mark.req("OWN-04")
async def test_the_same_blocker_gives_one_notice_and_progress_waits_for_the_brief(folder):  # noqa: F811
    pool = ScriptedPool(reader=[Outage("down")] * 9 + [read()], conversation=[{"text": "Yes."}])
    w = World(folder, pool)
    await w.hear("Do you use GitHub?")
    for _ in range(8):
        await w.engine.tick()
    assert len(w.told()) == 1 and "not answering" in w.told()[0]
    await w.engine.tick()
    assert len(w.mail()) == 1 and len(w.told()) == 1


@pytest.mark.req("OWN-04")
async def test_a_notice_whose_record_fails_is_not_sent(folder, monkeypatch):  # noqa: F811
    w = World(folder, ScriptedPool())

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(Store, "enqueue", broken)
    with pytest.raises(OSError):
        notify(w.store, w.engine.reg, "a", "Something is wrong.")
    monkeypatch.undo()
    await w.engine.tick()
    assert w.told() == [] and json.dumps(w.store.logged("effect.requested")) == "[]"


def test_an_unfinished_case_is_named_with_its_reason(folder):  # noqa: F811
    w = World(folder, ScriptedPool())
    w.store.update_case("case-otherco", next_due="2027-01-09T09:00:00")
    assert reports.unfinished(w.store, w.engine.reg.jobs["sales"]) == [
        ("case-northwind", "has no next step"),
        ("case-otherco", "next step on 2027-01-09"),
    ]
