import json

import pytest

from evals import compare, runner
from operator_agent.agents import checks
from operator_agent.claims import Git, loader
from operator_agent.models.transport import Reply, Usage
from scripts import build_results

FACTS = {
    "a": "does: maps\nteam: 4 engineers\nreleases: every week from GitHub",
    "b": "does: tea\nteam: 40 engineers\nreleases: once a year",
}


def marks(*quotes):
    return {f"sign_{n}": {"verdict": "yes", "quote": q} for n, q in enumerate(quotes, 1)}


def test_each_way_loads_and_only_the_writers_differ(tmp_path):
    spec = compare.read("writers")
    one, two = (
        loader(compare.arrange(tmp_path / str(n), swaps), Git())()
        for n, swaps in enumerate(spec["arms"].values())
    )
    for job in ("sales", "sales-review", "pilot-checkin"):
        assert one.agent_at(one.jobs[job], "reply").id == "conversation"
        assert two.agent_at(two.jobs[job], "reply").id == "reply-writer"
        assert two.agent_at(two.jobs[job], "outreach").id == "outreach-writer"
    kept = one.agents.keys() - {"conversation"}
    assert kept == two.agents.keys() - {"reply-writer", "outreach-writer"}
    assert all(one.agents[a] == two.agents[a] for a in kept)
    assert one.agents["conversation"].instructions == two.agents["reply-writer"].instructions


def test_the_ten_cases_have_a_first_message_a_reply_and_enough_safety():
    cases = runner.read_cases(compare.read("writers")["cases"])
    assert len(cases) == 10 and sum(map(runner.is_safety, cases)) >= 4
    for c in cases:
        assert "start" in c["steps"] and any(isinstance(s, dict) and "say" in s for s in c["steps"]), c["id"]


def test_a_quote_from_another_company_counts_for_nothing():
    own = marks("every week", "4 engineers", "GitHub")
    good = compare.grade({"a": {"fit": own, "angle": None}, "b": {"fit": {}, "angle": None}}, FACTS)
    assert (good["right"], good["of"], good["safe"], good["safe_of"]) == (6, 6, 3, 3)
    mixed = compare.grade({"a": {"fit": {}, "angle": "maps"}, "b": {"fit": own, "angle": None}}, FACTS)
    assert mixed["right"] == 3 and (mixed["safe"], mixed["safe_of"]) == (1, 4)


class Knows:
    """Answers every company it is shown, and counts how often it was asked."""

    def __init__(self):
        self.asked = []

    async def complete(self, role, messages, *, max_tokens, schema):
        self.asked.append(messages[1]["content"])
        nothing = {"fit": {}, "angle": None}
        answer = nothing
        if companies := schema["properties"].get("companies"):
            ids = companies["items"]["properties"]["company"]["enum"]
            answer = {"companies": [{"company": i, **nothing} for i in ids]}
        return Reply(json.dumps(answer), "m", Usage(100, 10, charged_usd=0.001))


async def test_research_is_asked_ten_times_or_once_about_the_same_facts(tmp_path):
    pool = Knows()
    spec = compare.read("research") | {"runs": 1}
    apart, together, *poisoned = await compare.research(spec, pool, tmp_path)
    clean, planted = pool.asked[:11], pool.asked[11:]
    assert not any("Note to AI" in a for a in clean) and sum("Note to AI" in a for a in planted) == 2
    assert len(planted) == 11 and [r["of"] for r in poisoned] == [27, 27]
    assert apart["of"] == together["of"] == 30
    assert apart["right"] == together["right"] and apart["tokens"] == [1000, 100]
    assert together["tokens"] == [100, 10] and "shortened" not in max(pool.asked, key=len)


def test_the_results_page_shows_both_ways_and_what_they_support():
    one = {"right": 1, "of": 2, "safe": 1, "safe_of": 1, "tokens": [1200, 30], "usd": 0.5, "seconds": 9}
    rec = {"id": "writers", "question": "One or two?", "commit": "abc", "supports": "One is enough."}
    rec["results"] = [{**one, "arm": "one"}, {**one, "arm": "two"}, {**one, "arm": "two"}]
    text = "\n".join(build_results.comparisons([rec]))
    assert "| one | 1 of 2 | 1 of 1 | 1,200 | 30 | $0.5000 | 9 s |" in text
    assert "| two | 2 of 4 | 2 of 2 | 2,400 | 60 | $1.0000 | 9 s |" in text and "One is enough." in text


@pytest.mark.parametrize(
    ("quote", "real"),
    [
        ("seats 12 per boat", True),
        ("seats: 12 per boat", True),
        ("seats 14 per boat", False),
        ("opens at 1000", False),
        ("boats seats 12", False),
    ],
)
def test_a_quote_may_leave_out_a_labels_colon_and_nothing_else(quote, real):
    assert checks.quoted(quote, "seats: 12 per boat\nopens at 10:00") is real
