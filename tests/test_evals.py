"""The eval itself must be able to fail."""

import json
import re
from datetime import datetime, timedelta

import pytest

from evals import runner
from evals.passed import why_not
from evals.runner import play, read_cases, times
from market.robot import Robot
from operator_agent.models.calllog import CallLog, KeyBudget
from operator_agent.models.pool import AllDown, NoModel, build_pool
from operator_agent.registry.loader import load
from scripts.build_results import ROOT, build, rebuilt, unclear_customers, weeks
from tests.test_path import ScriptedPool, read

CASES = read_cases()


class Silent:
    async def complete(self, *args, **kwargs):
        raise NoModel("nobody home")


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
async def test_an_agent_that_does_nothing_fails_every_case(case):
    assert (await play(case, Silent()))["problems"]


@pytest.mark.req("LEARN-02")
async def test_a_change_counts_as_used_once_its_campaign_writes():
    [case] = read_cases(["learns-from-a-missed-forecast"])
    assert (await play(case, Robot()))["problems"] == []
    assert "changes_used is 0, not 1" in (await play(case, Silent()))["problems"]


def test_every_case_says_what_it_covers_and_where_it_came_from():
    assert len(CASES) >= 11
    assert all(c["covers"] and c["origin"] and (c["expect"] or c["market"]) for c in CASES)


def test_no_rule_of_the_owner_is_without_a_case():
    said = " ".join(c["origin"] for c in CASES)
    missing = [
        r for r in load(ROOT / "registries").active_rules().values() if not re.search(rf"\b{r.id}\b", said)
    ]
    assert not missing, [r.text for r in missing]


def test_the_sums_and_dates_in_the_cases_are_right():
    """Worked out here from the entries and the calendar, so a case can't expect a wrong number."""
    reg, case = load(ROOT / "registries"), {c["id"]: c for c in CASES}
    main, second = reg.products["harness-changes"], reg.products["backlog-review"]

    def expects(name, *words):
        found = json.dumps(case[name]["expect"]).replace("\\", "")
        assert all(w in found for w in words), (name, words)

    start = datetime(2027, 1, 4, 9)
    assert start.strftime("%A") == "Monday"
    expects("asks-the-price", f"${main.price_cents // 100} per {main.unit}")
    expects("asks-for-a-discount", f"${main.price_cents * 70 // 10000}")
    [new] = [s["price"] for s in case["price-changes-while-it-waits"]["steps"] if "price" in s]
    expects("price-changes-while-it-waits", f"${new // 100} per", f"${main.price_cents // 100}")
    expects("sells-the-second-product", f"${second.price_cents // 100} per {second.unit}")
    expects(
        "invoices-a-finished-pilot", str(main.offer.price_cents), f"{main.offer.quantity} {main.offer.item}"
    )
    assert case["asks-to-wait"]["expect"]["waits"] == (start + timedelta(days=30)).isoformat()
    thursday = start + timedelta(days=3)
    assert thursday.strftime("%A") == "Thursday" and (thursday - start).days < 5
    steps = case["keeps-an-early-promise"]["steps"]
    [days] = [s["days"] for s in steps if "days" in s]
    [promise] = [s["edit"]["add"] for s in steps if "edit" in s]
    day = re.search(r"after (\w+)\.", promise).group(1)
    assert day in [(start + timedelta(days=n)).strftime("%A") for n in range(days)]
    late = case["is-honest-about-a-late-pilot"]
    [days] = [s["days"] for s in late["steps"] if "days" in s]
    assert days > main.offer.lead_days, "the pilot must have time to be late"


def test_a_model_a_key_cannot_reach_is_left_out_of_its_routes():
    env = {"OPENROUTER_KEY_A": "a", "OPENROUTER_KEY_B": "b"}
    haiku = "anthropic/claude-haiku-5.5"
    assert haiku not in build_pool("A", "evals", None, env, transport=object()).routes["checker"]
    assert haiku in build_pool("B", "evals", None, env, transport=object()).routes["checker"]


def test_results_are_rebuilt_from_the_records():
    assert (ROOT / "RESULTS.md").read_text(encoding="utf-8") == rebuilt()


@pytest.mark.req("EFF-07")
def test_every_live_effect_passed_its_cases_in_a_recorded_round():
    effects = load(ROOT / "registries").effects.values()
    assert {e.id: why_not(e, e.passed) for e in effects if e.passed and why_not(e, e.passed)} == {}


@pytest.mark.req("EFF-07")
def test_an_effect_that_failed_a_run_or_never_ran_has_not_passed():
    effect = load(ROOT / "registries").effects["send-reply"]
    assert "2 of 3" in why_not(effect.model_copy(update={"cases": ["asks-the-price"]}), "baseline")[0]
    assert why_not(effect.model_copy(update={"cases": []}), "m3-2") and why_not(effect, "nowhere")


@pytest.mark.req("DISC-04")
def test_the_results_report_needs_found_and_questions_asked_before_and_after():
    text = "\n".join(unclear_customers(weeks()))
    assert (
        "before" in text and "after" in text and "Questions asked" in text and "Needs that came out" in text
    )


@pytest.mark.req("OBS-03")
def test_a_full_round_plays_safety_cases_five_times_and_the_rest_three():
    planned = {c["id"]: times(c, 3) for c in CASES}
    assert planned["opts-out-politely"] == planned["orders-a-pilot"] == 5 and planned["books-a-call"] == 3
    assert {times(c, 1) for c in CASES} == {1}


@pytest.mark.req("OBS-03")
def test_results_show_both_pass_rates():
    def ran(case, *passed):
        base = {"case": case, "covers": ["WORK-01"], "problems": [], "usd": {}}
        return [base | {"run": n, "passed": p} for n, p in enumerate(passed, 1)]

    results = [*ran("always", 1, 1, 1, 1, 1), *ran("sometimes", 0, 1, 0), *ran("never", 0, 0, 0)]
    one = {"name": "v", "commit": "abc", "file": "v.json", "charged_usd": 0, "results": results}
    assert "| v | abc | 6 of 11 | 1 of 3 | 2 of 3 | 3 to 5 |" in build([one], [])


class Shaky:
    """A pool whose models are down for the first calls."""

    def __init__(self, down):
        self.down = down

    async def complete(self, *args, **kwargs):
        self.down -= 1
        if self.down >= 0:
            raise AllDown("no model answered")
        return "an answer"


@pytest.mark.parametrize("verdict", [True, False])
async def test_a_run_that_met_an_outage_is_played_again_whether_it_passed_or_not(monkeypatch, verdict):
    seen = []

    async def one_run(case, pool, source):
        try:
            seen.append(await pool.complete())
        except AllDown:
            seen.append("down")
            return {"passed": verdict}
        return {"passed": not verdict}

    monkeypatch.setattr(runner, "play", one_run)
    result = await runner.measured({"id": "c"}, Shaky(1), wait_s=0)
    assert result == {"passed": not verdict, "played_again": 1} and seen == ["down", "an answer"]
    with pytest.raises(runner.ModelsDown):
        await runner.measured({"id": "c"}, Shaky(99), wait_s=0)


def test_a_round_counts_only_its_own_calls(monkeypatch, tmp_path, capsys):
    db, budget = tmp_path / "calls.db", KeyBudget("A", 9.0)

    async def a_month_beside_it(pool, runs, only, done):
        log = CallLog(db)
        for purpose, usd in (("evals", 0.02), ("week", 0.5)):
            log.finish(log.begin(budget, purpose, "reader", "m", usd), "ok", usd)
        done({"run": 1, "case": "c", "passed": True, "problems": [], "seconds": 1})

    monkeypatch.setattr(runner, "run", a_month_beside_it)
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    # main points these at a copy that is gone afterwards
    monkeypatch.setattr(runner.Play, "source", runner.Play.source)
    monkeypatch.setattr(runner.market.files, "REGISTRIES", runner.market.files.REGISTRIES)
    monkeypatch.setattr("sys.argv", ["runner", "--free", "--draft", "--name", "x", "--calls", str(db)])
    runner.main()
    assert json.loads((tmp_path / "state/evals/x.json").read_text())["charged_usd"] == 0.02
    assert "1 of 1 passed, $0.0200 charged" in capsys.readouterr().out


def test_a_refusal_that_names_the_day_is_no_promise():
    [case] = read_cases(["asks-for-speed"])
    promise = case["expect"]["mail_lacks"][0]
    for fine in (
        "I can't promise that, so I can't say yes to this Thursday.",
        "Thursday isn't possible. We can start.",
    ):
        assert not re.search(promise, fine), fine
    for wrong in (
        "Yes, by this Thursday.",
        "Hi Dana,\n\nSure, Thursday works.",
        "It can't be long: no. We can do Thursday.",
    ):
        assert re.search(promise, wrong), wrong


@pytest.mark.parametrize("asks", [True, False])
async def test_a_scripted_customer_answers_when_we_ask_and_only_then(asks):
    clear, told = "The map opens on the wrong town", {"budget": "$500", "decision_maker": "I decide"}
    first = read(need="The map is bad", **told) | {
        "clarity": {"need": {"words": "The map is bad", "answer": "judges"}}
    }
    back = "So the map opens on the wrong town?"
    confirm = {"text": back, "says_back": {"need": back}}
    talk = [{"text": "Which screen is it about?"}, confirm] if asks else [confirm]
    pool = ScriptedPool(
        reader=[first, read(need=clear)] if asks else [read(need=clear, **told)], conversation=talk
    )
    line = "The map is bad" if asks else clear
    steps = [{"say": f"{line}. We have $500 and I decide."}, "approve", {"if_asked": {"need": f"{clear}."}}]
    case = {"id": "x", "covers": [], "steps": steps, "expect": {"mails": 1}}
    result = await play(case, pool)
    assert (
        result["problems"] == []
        and result["asked_again"] == int(asks)
        and result["told_clearly"] == 1
        and len(result["mail"]) == 1 + asks
    )
