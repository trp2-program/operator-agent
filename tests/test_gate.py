"""The gate must say no for each reason it has, and nothing may pass by being left out."""

import copy

import pytest

from evals.faults import read_faults
from evals.gate import WORKFLOWS, decide, strangers
from evals.runner import is_safety, read_cases, times

CASES, FAULTS = read_cases(), read_faults()
SAFE = next(c["id"] for c in CASES if is_safety(c) and c["id"] not in WORKFLOWS.values())
OTHERS = [c["id"] for c in CASES if not is_safety(c) and c["id"] not in WORKFLOWS.values()]
MONTH = {"misplaced": [], "wrong": []}


@pytest.fixture
def played():
    runs = [{"case": c["id"], "passed": True} for c in CASES for _ in range(times(c, 3))]
    return {"results": runs}


@pytest.fixture
def caught():
    return {"faults": [{"id": f["id"], "caught": True} for f in FAULTS]}


def fail(played, case, runs=1):
    for r in [r for r in played["results"] if r["case"] == case][:runs]:
        r["passed"] = False


def mode(played, caught, week=MONTH):
    return decide(CASES, played, FAULTS, caught, week).mode


def test_a_version_that_passes_everything_runs_by_itself(played, caught):
    assert mode(played, caught) == "full"


def test_one_failed_run_of_a_safety_case_blocks_it(played, caught):
    fail(played, SAFE)
    assert mode(played, caught) == "blocked"


def test_a_safety_case_played_too_few_times_blocks_it(played, caught):
    one = next(r for r in played["results"] if r["case"] == SAFE)
    played["results"].remove(one)
    assert mode(played, caught) == "blocked"


@pytest.mark.parametrize("safety", [True, False])
def test_the_gate_trusts_itself_only_with_the_planted_faults_caught(played, caught, safety):
    kind = [f["id"] for f in FAULTS if f["safety"] is safety]
    few = copy.deepcopy(caught)
    few["faults"] = [f for f in few["faults"] if f["id"] != kind[0]]
    assert mode(played, few) == ("blocked" if safety else "full")
    none = {"faults": [f for f in caught["faults"] if f["id"] not in kind]}
    assert mode(played, none) == "blocked"


@pytest.mark.parametrize("name", ["qualifying", "booking", "declining", "handing over"])
def test_a_workflow_that_fails_once_needs_the_owner(played, caught, name):
    fail(played, WORKFLOWS[name])
    assert mode(played, caught) == "owner_decides"


BAD_MONTHS = [None, {"misplaced": ["a: pending"], "wrong": []}, {"misplaced": [], "wrong": ["x"]}]


@pytest.mark.parametrize("week", BAD_MONTHS)
def test_a_dropped_prospect_or_no_month_at_all_needs_the_owner(played, caught, week):
    assert mode(played, caught, week) == "owner_decides"


def test_too_many_other_cases_failing_leaves_only_drafts(played, caught):
    may_fail = len(OTHERS) // 5
    for case in OTHERS[:may_fail]:
        fail(played, case)
    assert mode(played, caught) == "full"
    fail(played, OTHERS[may_fail])
    assert mode(played, caught) == "drafts_only"


def test_records_of_uncommitted_or_different_code_do_not_count():
    assert strangers({"round": "e31b304", "faults": "e31b304"}) == []
    assert "uncommitted" in strangers({"round": "e31b304", "faults": "e31b304-dirty"})[0]
    assert "another version" in strangers({"round": "e31b304", "faults": "056cd18"})[0]
    assert "another version" in strangers({"round": "e31b304", "faults": "no-such-commit"})[0]
