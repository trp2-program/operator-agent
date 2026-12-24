"""Short simulated weeks with the robot in place of the models."""

import json
import time

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from market.engine import read_prospects
from market.record import context_sizes, record
from market.robot import Robot
from market.week import START, Week
from operator_agent.agents.run import CUT
from operator_agent.core.store import LeaseLost
from operator_agent.effects.gate import later
from scripts.build_results import ROOT, sales_weeks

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
    sent, booked = len(mails(second)), len(second.services["calendar"].all())
    whole.close()
    second.close()

    (tmp_path / "halves" / "report.json").write_text(json.dumps(report), encoding="utf-8")
    made = record(tmp_path / "halves", "abc1234", "A")
    assert (made["right"], made["messages_sent"], made["calls_booked"]) == (len(FEW), sent, booked)
    page = "\n".join(sales_weeks([made]))
    assert f"| abc1234 | {len(FEW)} of {len(FEW)} | 0 | {sent} |" in page
    assert made["context"]["conversation"]["shortened"] == 0 and "| conversation | 5000 | 0 | 0 | 0 |" in page


@pytest.mark.req("CTX-01")
def test_a_month_measures_what_each_agent_was_shown():
    whole, cut = ([{"role": "user", "content": t}] for t in ("Hello", f"Hel{CUT}lo"))
    steps = [
        {"agent": "reader@8", "tokens": [n, 5], "context": c}
        for n, c in ((100, whole), (300, whole), (900, cut))
    ]
    steps.append({"agent": "reader@8", "tokens": None, "context": whole})
    sizes = context_sizes(steps, ROOT / "registries")["reader"]
    assert (sizes["median"], sizes["most"], sizes["shortened"]) == (300, 900, 1)


async def test_a_case_the_owner_refused_twice_is_the_owners(tmp_path):
    [one] = [p for p in read_prospects() if p.id == "ledgerline"]
    w = Week(tmp_path / "week", Robot(), days=5, prospects=[one], checkpointer=InMemorySaver())
    w.owner._refusal = lambda approval: "Not like this."
    await w.run()
    [row] = w.report()["prospects"]
    assert "handed_to_owner" not in one.allowed
    assert (row["end"], row["ok"]) == ("handed_to_owner", True)
    w.store.db.execute("DELETE FROM approvals WHERE id > 1")
    assert w.report()["prospects"][0]["ok"] is False
    w.close()


@pytest.mark.req("WAKE-04")
async def test_a_second_process_on_the_same_week_waits_and_the_first_one_stops_when_replaced(tmp_path):
    first, second = (week(tmp_path / "week", InMemorySaver()) for _ in range(2))
    await first.step()
    assert not await second.engine.tick()
    assert second.store.acquire("engine", second.engine.holder, 60, now=time.time() + 120)
    with pytest.raises(LeaseLost):
        await first.step()
    first.close()
    second.close()
