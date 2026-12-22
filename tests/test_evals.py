"""The eval itself must be able to fail."""

import pytest

from evals.passed import why_not
from evals.runner import play, read_cases
from operator_agent.models.pool import NoModel, build_pool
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
