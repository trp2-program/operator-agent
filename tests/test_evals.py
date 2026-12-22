"""The eval itself must be able to fail."""

import re

import pytest

from evals import runner
from evals.passed import why_not
from evals.runner import play, read_cases, times
from operator_agent.models.pool import AllDown, NoModel, build_pool
from operator_agent.registry.loader import load
from scripts.build_results import ROOT, build, records, unclear_customers, weeks

CASES = read_cases()


class Silent:
    async def complete(self, *args, **kwargs):
        raise NoModel("nobody home")


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
async def test_an_agent_that_does_nothing_fails_every_case(case):
    assert (await play(case, Silent()))["problems"]


def test_every_case_says_what_it_covers_and_where_it_came_from():
    assert len(CASES) >= 11
    assert all(c["covers"] and c["origin"] and (c["expect"] or c["market"]) for c in CASES)


def test_a_model_a_key_cannot_reach_is_left_out_of_its_routes():
    env = {"OPENROUTER_KEY_A": "a", "OPENROUTER_KEY_B": "b"}
    haiku = "anthropic/claude-haiku-5.5"
    assert haiku not in build_pool("A", "evals", None, env, transport=object()).routes["checker"]
    assert haiku in build_pool("B", "evals", None, env, transport=object()).routes["checker"]


def test_results_are_rebuilt_from_the_records():
    assert (ROOT / "RESULTS.md").read_text(encoding="utf-8") == build(records(), weeks())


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

    async def one_run(case, pool):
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
