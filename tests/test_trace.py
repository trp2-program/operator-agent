from scripts.trace_requirements import main, problems, read_spec, read_tests

SPEC = """
**Finished milestones:** M0

## Map from the brief

| Behaviour | Ids |
|---|---|
| B1 Goal | GOAL-01 to GOAL-02 |
| Budget | COST-01 |

## Deferrable

| Id | Status | Reason if dropped |
|---|---|---|
| GOAL-02 | planned | |

## All

| Id | Given | When | Then | Proof | By |
|---|---|---|---|---|---|
| GOAL-01 | a | b | c | T, E | M0 |
| GOAL-02 | a | b | c | T | M0 |
| COST-01 | a | b | c | T | M1 |
"""
TESTS = {"GOAL-01": {"t"}, "GOAL-02": {"t"}}
CASES = {"GOAL-01": {"c"}}


def check(text=SPEC, behaviours=("B1",), tests=TESTS, cases=CASES):
    return problems(read_spec(text), set(behaviours), tests, cases)


def test_a_covered_spec_has_no_problems():
    assert check() == []


def test_a_finished_requirement_without_its_proof_fails():
    assert check(cases={}) == ["GOAL-01 (M0 is finished) has no eval case"]


def test_an_unknown_id_in_a_test_fails():
    assert check(tests=TESTS | {"NOPE-01": {"t"}}) == ["test t names NOPE-01, which isn't defined"]


def test_an_unmapped_behaviour_or_requirement_fails():
    assert check(behaviours=("B1", "B2")) == ["B2 from REQUIREMENTS.md is in no map row"]
    assert check(SPEC.replace("| Budget | COST-01 |\n", "")) == ["COST-01 is in no map row"]


def test_dropping_needs_a_reason():
    tests = {"GOAL-01": {"t"}}
    assert "GOAL-02 is dropped without a reason" in check(
        SPEC.replace("planned | |", "dropped | |"), tests=tests
    )
    assert check(SPEC.replace("planned | |", "dropped | no time |"), tests=tests) == []


def test_marks_are_read_from_test_files(tmp_path):
    source = 'import pytest\n@pytest.mark.req("A-01", "A-02")\nasync def test_y(): ...\n'
    (tmp_path / "test_x.py").write_text(source, encoding="utf-8")
    assert read_tests(tmp_path) == {"A-01": {"test_x.py::test_y"}, "A-02": {"test_x.py::test_y"}}


def test_this_repository_traces_cleanly():
    assert main() == 0
