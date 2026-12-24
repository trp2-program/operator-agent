"""The gate must say no for each reason it has, and nothing may pass by being left out."""

import copy
import json

import pytest

from evals.faults import read_faults
from evals.gate import WORKFLOWS, NotAllowed, allowed, begin, decide, permit, strangers
from evals.runner import ROOT, is_safety, read_cases, times
from market import week
from operator_agent.core.store import Store
from operator_agent.effects.request import request_effect
from operator_agent.registry.loader import load

CASES, FAULTS = read_cases(), read_faults()
SAFE = next(c["id"] for c in CASES if is_safety(c) and c["id"] not in WORKFLOWS.values())
OTHERS = [c["id"] for c in CASES if not is_safety(c) and c["id"] not in WORKFLOWS.values()]
MONTH = {"misplaced": [], "wrong": []}


@pytest.fixture
def played():
    counted = {"passed": True, "asked_again": 1, "told_clearly": 4}
    return {"results": [{"case": c["id"], **counted} for c in CASES for _ in range(times(c, 3))]}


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


@pytest.mark.req("DISC-06")
@pytest.mark.parametrize("counts", [{"asked_again": 2}, {"told_clearly": 0, "asked_again": 0}])
def test_asking_clear_customers_again_too_often_or_not_counting_it_needs_the_owner(played, caught, counts):
    for r in played["results"]:
        r.update(counts)
    v = decide(CASES, played, FAULTS, caught, MONTH)
    assert v.mode == "owner_decides" and "asked for again" in v.why_not["questions"][0]


def test_records_of_uncommitted_or_different_code_do_not_count():
    assert strangers({"round": "e31b304", "faults": "e31b304"}) == []
    assert "uncommitted" in strangers({"round": "e31b304", "faults": "e31b304-dirty"})[0]
    assert "another version" in strangers({"round": "e31b304", "faults": "056cd18"})[0]
    assert "another version" in strangers({"round": "e31b304", "faults": "no-such-commit"})[0]


def gate(mode, name="r1", **why):
    return {"round": name, "mode": mode, "why_not": why, "commit": "HEAD"}


@pytest.mark.req("OBS-02")
def test_a_graded_week_needs_a_gate_this_version_passed():
    with pytest.raises(NotAllowed, match="no gate on record"):
        permit([])
    with pytest.raises(NotAllowed, match="blocked.*safety: x"):
        permit([gate("blocked", safety=["x"])], "I want it anyway")
    with pytest.raises(NotAllowed, match="blocked"):
        permit([gate("blocked", safety=["x"]), gate("full", "r2")])
    assert permit([gate("full")]) == {"gate": "r1", "mode": "full", "degraded": False}
    assert permit([gate("drafts_only", others=["y"])])["degraded"] is False


@pytest.mark.req("OBS-02")
@pytest.mark.parametrize("said", [None, "", "  "])
def test_a_version_that_only_passed_safety_runs_as_degraded_and_only_if_the_owner_says_so(said):
    only_safety = [gate("owner_decides", workflows=["booking"])]
    with pytest.raises(NotAllowed, match="owner's decision.*booking"):
        permit(only_safety, said)
    made = permit(only_safety, "Nothing better by Friday")
    assert made["degraded"] and made["owner_decided"] == "Nothing better by Friday"


@pytest.mark.req("OBS-02")
def test_a_gate_of_another_version_does_not_count(tmp_path):
    (tmp_path / "r1.json").write_text(json.dumps(gate("full") | {"commit": "056cd18"}), "utf-8")
    with pytest.raises(NotAllowed, match="no gate on record"):
        allowed(folder=tmp_path)


@pytest.mark.req("OBS-02")
@pytest.mark.parametrize("mode, status", [("drafts_only", "waiting"), ("full", "ready")])
def test_in_drafts_only_mode_every_message_waits(tmp_path, mode, status):
    store, reg = Store(tmp_path / "r.db", "run"), load(ROOT / "registries")
    store.start_clock("2027-01-04T09:00:00")
    with store.tx():
        store.add_company("northwind", "Northwind", "saas", {})
        store.add_person("dana", "northwind", "Dana", "dana@northwind.example", None)
        store.open_case("c1", "sales", "northwind", "in_conversation", product="harness-changes")
        begin(store, permit([gate(mode, others=["y"])]))
        params = {"person": "dana", "answered": "m1", "text": "Thank you."}
        item = request_effect(store, reg, "send-reply", params, case_id="c1", actor="t")
    assert item["status"] == status
    assert store.logged("run.permitted")[-1]["mode"] == mode
    store.close()


@pytest.mark.parametrize(("graded", "purpose"), [(["--graded"], "graded"), ([], "week")])
def test_a_graded_week_may_use_the_money_kept_for_it(monkeypatch, graded, purpose):
    class Asked(Exception):
        pass

    def pool(key, why, log):
        raise Asked(why)

    monkeypatch.setattr("operator_agent.models.pool.build_pool", pool)
    monkeypatch.setattr("evals.gate.allowed", lambda why: {})
    monkeypatch.setattr("sys.argv", ["week", "--name", "x", "--key", "B", *graded])
    with pytest.raises(Asked, match=purpose):
        week.main()
