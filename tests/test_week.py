"""Short simulated weeks with the robot in place of the models."""

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from market.engine import read_prospects
from market.robot import Robot
from market.week import START, Week
from operator_agent.effects.gate import later

FEW = ("ledgerline", "cobalt-parking", "tidewater-yoga", "zephyr-rentals")


def week(folder, saver) -> Week:
    chosen = [p for p in read_prospects() if p.id in FEW]
    return Week(folder, Robot(), days=10, prospects=chosen, checkpointer=saver)


def mails(w) -> list[tuple]:
    return sorted((m["to"], m["text"]) for m in w.services["mail"].all())


@pytest.mark.req("WORK-07")
async def test_a_week_ends_right_and_a_restart_changes_nothing(tmp_path):
    whole = week(tmp_path / "whole", InMemorySaver())
    await whole.run()
    report = whole.report()
    assert report["wrong"] == [] and report["right"] == report["of"] == len(FEW), report

    order = [s.id for s in whole.engine.reg.jobs["sales"].stages]
    for case in {m["case"] for m in whole.store.logged("case.moved")}:
        steps = [m["to"] for m in whole.store.logged("case.moved") if m["case"] == case]
        reached = [order.index(s) for s in steps if s in order]
        assert reached == sorted(set(reached)), steps
    unfinished = whole.prospects[0]
    whole.store.db.execute("UPDATE cases SET end_state=NULL, next_due=NULL WHERE subject=?", (unfinished.id,))
    whole.prospects = [unfinished.model_copy(update={"allowed": None})]
    [row] = whole.report()["prospects"]
    assert (row["ok"], row["end"], row["why"]) == (False, "pending", "has no next step")

    saver = InMemorySaver()
    first = week(tmp_path / "halves", saver)
    await first.run(until=later(START, days=2))
    first.close()
    second = week(tmp_path / "halves", saver)
    await second.run()
    assert [r["end"] for r in second.report()["prospects"]] == [r["end"] for r in report["prospects"]]
    assert len(mails(second)) == len(set(mails(second)))
    whole.close()
    second.close()
