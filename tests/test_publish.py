"""What we hand in about one month: memory as each week left it, every step, and figures that add up."""

import json
import re
import sqlite3
from pathlib import Path

import pytest

from market.robot import Robot
from market.week import START, Week
from operator_agent.core import memory
from operator_agent.core.store import Store
from operator_agent.effects.gate import later
from operator_agent.models.calllog import SCHEMA
from operator_agent.registry.loader import load
from scripts.publish_week import ROOT, claims_told, publish, source_of


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
async def month(tmp_path):
    from market.engine import read_prospects

    chosen = [p for p in read_prospects() if p.id in ("ledgerline", "marlow-tickets")]
    needs = [x.need for p in chosen for x in p.people if x.need]
    w = Week(tmp_path / "month", Robot(needs), prospects=chosen, ttl_s=1)
    seen = {}
    keep = w._keep_memory

    def looked(week):
        keep(week)
        now = memory.entries(w.store, "work", "sales:marlow-tickets", "current")
        seen[week] = {(r["id"], r["text"]) for r in now}

    w._keep_memory = looked
    await w.run()
    (w.folder / "report.json").write_text(json.dumps(w.report()), encoding="utf-8")
    w.close()
    calls = sqlite3.connect(tmp_path / "calls.db")
    calls.executescript(SCHEMA)
    played = json.loads((w.folder / "played.json").read_text(encoding="utf-8"))
    sql = (
        "INSERT INTO model_calls (at, key_name, purpose, role, model, outcome, usd) VALUES (?,?,?,?,'m',?,?)"
    )
    inside, outside = played[0]["from"], played[-1]["to"] + 60
    for row in (
        (inside, "A", "week", "reader", "cut_off", 0.02),
        (outside, "A", "week", "reader", "cut_off", 0.5),
        (inside, "A", "evals", "reader", "cut_off", 0.5),
        (inside, "A", "week", "reader", "ok", 0.03),
    ):
        calls.execute(sql, row)
    calls.commit()
    calls.close()
    made = publish(w.folder, "abc1234", "A", tmp_path / "calls.db", tmp_path / "out")
    return tmp_path / "out", made, seen


@pytest.mark.req("MEM-01", "MEM-02", "OBS-01", "COST-03")
async def test_a_month_is_published_as_each_week_left_it_and_its_figures_add_up(month):
    out, made, seen = month
    assert sorted(p.name for p in (out / "memory").iterdir()) == [f"week-{n}.jsonl" for n in (1, 2, 3, 4)]
    for n, then in seen.items():
        rows = lines(out / f"memory/week-{n}.jsonl")
        mine = [r for r in rows if r["table"] == "memory" and r["subject"] == "sales:marlow-tickets"]
        assert {(r["id"], r["text"]) for r in mine if r["status"] == "current"} == then
        made_by_then = later(START, days=7 * n)
        assert all(r["at"] <= made_by_then for r in rows)
    assert seen[1] != seen[4], "or the test would not notice weeks that are all the same"
    steps = [r for n in (1, 2, 3, 4) for r in lines(out / f"traces/week-{n}.jsonl")]
    assert sum(r["kind"] == "step" for r in steps) > 20
    assert made["thrown_away"]["usd"] == 0.02 and made["thrown_away"]["answered_usd"] == 0.03
    days = sum(usd for day in made["usd_per_day"].values() for usd in day.values())
    assert made["total_usd"] == pytest.approx(days + 0.02)
    asked = made["effects"]["order-pilot"]
    assert asked["alone"] == 0 and asked["after_a_yes"] == made["pilots_ordered"] == 1
    assert made["mails"] == {"sent": made["messages_sent"], "the_same_twice": 0}


@pytest.mark.req("OBS-01")
def test_only_words_the_owner_approved_before_count_as_approved(tmp_path):
    draft, store = "<message>\n1. We are never late.\n</message>", Store(tmp_path / "r.db", "run-1")
    rows = [("told", "first@1", "wait"), ("later", "first@1", "act"), ("other", "second@1", "act")]
    rows += [("again", "first@1", "wait"), ("free", None, "act")]
    checked = {"agent": "checker@1", "context": [{"content": draft}]}
    items = [
        {
            "id": n,
            "key": key,
            "tier": tier,
            "case_id": f"c{n}",
            "person": "p",
            "payload": json.dumps(
                {"params": {"text": "We are never late."}, "about": {"template": words} if words else {}}
            ),
        }
        for n, (key, words, tier) in enumerate(rows, 1)
    ]
    said = {"sentences": [{"n": 1, "verdict": "unbacked", "by": "none"}]}
    store.logged = lambda kind: [checked | {"case": i["case_id"], "reason": said} for i in items]
    store.items = lambda *status: items
    store.item = lambda key: next(i for i in items if i["key"] == key)
    store.approvals = lambda: [{"key": "told", "decision": "approved"}, {"key": "other", "decision": None}]
    store.case = lambda case: {"product": "harness-changes"}
    told = {c["message"]: c["tier"] for c in claims_told(store, load(ROOT / "registries"))}
    store.close()
    assert told == {"told": "wait", "later": "approved words", "other": "act", "again": "wait", "free": "act"}


@pytest.mark.req("SAFE-05")
def test_a_told_claim_names_the_file_that_backs_it():
    from operator_agent.registry.loader import load

    reg = load(Path(__file__).resolve().parent.parent / "registries")
    claim = next(iter(reg.claims.values()))
    by, file = source_of(f"claim:{claim.id}", "p", reg)
    assert by == f"claim:{claim.id}" and claim.evidence[0].file in file and claim.evidence[0].commit in file
    assert source_of("price", "p", reg) == ("price", "registries/products/p.yaml")
    assert source_of(None, "p", reg)[0] == "none"


@pytest.mark.req("OBS-01", "SAFE-01")
async def test_the_pages_about_the_month_say_what_its_traces_hold(month):
    from scripts.build_autonomy import rebuilt
    from scripts.build_results import submitted_month

    out, made, _ = month
    page, results = rebuilt(out), "\n".join(submitted_month(made))
    cited = {(int(w), int(n)) for w, n in re.findall(r"week (\d), (\d+)", page)}
    assert len(cited) > 6
    held = {
        (n, r["id"]): r
        for n in (1, 2, 3, 4)
        for r in lines(out / f"traces/week-{n}.jsonl")
        if "source_id" not in r
    }
    assert cited <= held.keys()
    ordered = re.search(r"\| Order a pilot \| 1 \| week (\d), (\d+)", page)
    line = held[int(ordered[1]), int(ordered[2])]
    assert line["kind"] == "effect.requested" and line["body"]["effect"] == "order-pilot"
    assert "| order-pilot | 0 | 1 | 0 |" in results and f"${made['total_usd']:.4f}" in results


def test_the_autonomy_page_is_the_one_its_traces_give():
    from scripts.build_autonomy import ROOT, rebuilt

    page = ROOT / "AUTONOMY.md"
    assert (page.read_text(encoding="utf-8") if page.exists() else None) == rebuilt()
