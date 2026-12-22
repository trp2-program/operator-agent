"""The planted faults must keep fitting the code they break."""

from evals.faults import ROOT, planted, read_faults


def test_every_planted_fault_still_fits_the_code():
    faults = read_faults()
    assert len(faults) >= 15 and len({f["id"] for f in faults}) == len(faults)
    for f in faults:
        text = (ROOT / f["file"]).read_text(encoding="utf-8")
        compile(planted(text, f), f["file"], "exec")
