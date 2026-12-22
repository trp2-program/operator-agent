"""Short simulated weeks with the robot in place of the models."""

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


async def test_a_week_ends_right_and_a_restart_changes_nothing(tmp_path):
    whole = week(tmp_path / "whole", InMemorySaver())
    await whole.run()
    report = whole.report()
    assert report["wrong"] == [] and report["right"] == report["of"] == len(FEW), report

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
