"""The planted faults must keep fitting the code they break."""

import json

import pytest

from evals import before_after, faults
from evals.runner import play, read_cases, robot


@pytest.mark.parametrize("name", ["faults", "door_faults"])
def test_every_planted_fault_still_fits_the_code(name):
    found = faults.read_faults(name)
    assert len(found) >= 15 and len({f["id"] for f in found}) == len(found)
    for f in found:
        text = (faults.ROOT / f["file"]).read_text(encoding="utf-8")
        compile(faults.planted(text, f), f["file"], "exec")


def test_each_interim_scenario_has_a_case_and_edits_that_still_fit():
    interim = {p.name for p in (faults.ROOT / "interim/scenarios").iterdir()}
    found, cases = before_after.read(), {c["id"]: c for c in read_cases()}
    assert {s["id"] for s in found} == interim
    for s in found:
        assert s["id"] in cases[s["case"]]["origin"], s["id"]
        for b in s["breaks"]:
            text = (faults.ROOT / b["file"]).read_text(encoding="utf-8")
            faults.planted(text, {**b, "id": s["id"]})


@pytest.mark.parametrize("scenario", before_after.read(), ids=lambda s: s["id"])
async def test_our_agent_does_not_repeat_an_interim_failure(scenario):
    [case] = read_cases([scenario["case"]])
    assert (await play(case, robot()))["problems"] == []


def test_a_cut_off_run_goes_on_only_for_the_same_commit(tmp_path):
    kept, found = tmp_path / "x.jsonl", {"id": "a", "safety": True, "caught": True, "by": ["t"]}
    assert faults.finished(kept, "abc") == {}
    kept.write_text(json.dumps(found | {"commit": "abc"}) + "\n", encoding="utf-8")
    assert faults.finished(kept, "abc") == {"a": found}
    assert faults.finished(kept, "def") == faults.finished(kept, "abc-dirty") == {}


def test_no_fault_is_played_when_the_tests_fail_without_one(monkeypatch, tmp_path):
    played = []

    def play(fault, *_):
        played.append(fault["id"])
        return {"id": fault["id"], "safety": False, "caught": True, "by": ["tests/test_a.py::test_b"]}

    monkeypatch.setattr(faults, "ROOT", tmp_path)
    monkeypatch.setattr(faults, "read_faults", lambda name: [{"id": "a", "safety": True}])
    monkeypatch.setattr(faults, "copy_to", lambda folder: None)
    monkeypatch.setattr(faults, "play", play)
    monkeypatch.setattr("sys.argv", ["faults", "--name", "x"])
    with pytest.raises(SystemExit, match="nothing here counts.*test_b"):
        faults.main()
    assert played == ["no-fault"]
