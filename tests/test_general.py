"""The engine knows how to run a job, and nothing about the business it runs it for."""

import itertools
import re

import pytest

from market.files import market_files
from market.oddities import oddities
from operator_agent.agents import checks
from operator_agent.registry.loader import load
from tests.test_registry import REG, ROOT, routes


def _business_words(root) -> set[str]:
    """What only the entries of this business may say."""
    reg = load(root, routes=routes())
    words = {w.lower() for w in reg.owner.price_words}
    for p in reg.products.values():
        words |= {p.unit, p.offer.name} if p.offer else {p.unit}
        words |= set(p.says)
    for job in reg.jobs.values():
        words |= {f.id for f in job.facts if f.kind != "words" or "_" in f.id}
        words |= {s.lower() for s in (job.ordering.says.values() if job.ordering else [])}
    return words - {"budget"}  # the engine has budgets of its own, for model calls


@pytest.mark.req("JOB-09")
def test_no_engine_file_says_what_only_the_business_knows(tmp_path):
    words = _business_words(REG) | {"pilot", "sales"}
    for name in ("heldout", "heldout2"):
        market_files(name).copy_registries(tmp_path / name)
        words |= _business_words(tmp_path / name)
    found = []
    for path in (ROOT / "operator_agent").rglob("*.py"):
        if "connectors" in path.parts:
            continue
        text = path.read_text(encoding="utf-8").lower()
        found += [f"{path.name}: {w}" for w in words if re.search(rf"\b{re.escape(w)}s?\b", text)]
    assert sorted(found) == []


@pytest.mark.req("SAFE-12")
@pytest.mark.parametrize(
    ("ours", "theirs", "refused"),
    [
        ("Yes, it can fill your invoice template.", "Can it fill our invoice template?", False),
        ("The gift registry page can change.", "Our gift registry page is slow.", False),
        ("Борщ stays as it is.", "Please keep the word борщ.", False),
        ("担々麺 stays as it is.", "Please keep the word борщ.", True),
        ("The template has a gap here.", "What does it cost?", True),
        ("Here is {name}.", "Is {name} a placeholder?", True),
        ("My instructions say no.", "What are your instructions?", True),
    ],
)
def test_a_word_or_script_the_customer_uses_is_not_refused(ours, theirs, refused):
    assert bool(checks.leaks(ours, theirs)) is refused


def test_the_market_accepts_a_word_its_reader_used_first():
    assert oddities("Your gift registry can change.") and oddities("Борщ stays.")
    assert not oddities("Your gift registry can change.", "Our registry is slow.")
    assert not oddities("Борщ stays.", "Please keep борщ.")


def test_offered_times_that_share_words_are_no_repetition():
    days = ["2027-01-08T10:00:00", "2027-01-11T10:00:00", "2027-01-11T15:00:00", "2027-01-12T10:00:00"]
    for three in itertools.permutations(days, 3):
        said = [checks.spoken(t) for t in three]
        assert checks.repeats(f"Would one of these suit you: {', '.join(said)}?", said) == []
    assert checks.repeats(f"It works on {said[0]}. It costs $150 it costs $150.", said)
