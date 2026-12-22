import pytest

from operator_agent.registry.loader import RegistryError, load
from tests.test_agents import root  # noqa: F401
from tests.test_discovery import ASK, KNOWN, TOLD, tasks, vague, world
from tests.test_path import folder, read  # noqa: F401

ADVICE = {
    "price-question": "Give the price once",
    "vague-need": "Offer two readings",
    "security-question": "Never say yes or no for the owner",
}


@pytest.mark.req("JOB-07")
@pytest.mark.parametrize(
    ("reading", "text", "needed"),
    [
        (read(topics=["price"]), "What does it cost?", {"price-question"}),
        (vague("it should be better", **KNOWN), f"{TOLD} Overall it should be better.", {"vague-need"}),
        (
            read(topics=["price", "legal_or_security"]),
            "What does it cost, and do you sign an agreement?",
            {"price-question", "security-question"},
        ),
        (read(topics=["product"]), "Which languages do you know?", set()),
    ],
)
async def test_only_the_needed_skills_text_is_shown_and_every_name(folder, reading, text, needed):  # noqa: F811
    w = world(folder, [reading], [ASK])
    await w.hear(text)
    [task] = tasks(w)
    assert all(f"\n{name}: " in task for name in ADVICE)
    assert {name for name, advice in ADVICE.items() if advice in task} == needed


@pytest.mark.req("JOB-07")
async def test_a_first_message_needs_no_skill(folder):  # noqa: F811
    w = world(folder, [], [{"opening": "You release a booking app every week."}])
    await w.start()
    [task] = tasks(w)
    assert "price-question: " in task and not any(advice in task for advice in ADVICE.values())


@pytest.mark.req("JOB-03")
@pytest.mark.parametrize(
    ("head", "body", "why"),
    [
        (
            "name: haggle\ndescription: Price talk\nwhen: [full moon]",
            "Be nice.",
            "needed for unknown full moon",
        ),
        ("name: other\ndescription: Price talk\nwhen: [vague]", "Be nice.", "its folder must have its name"),
        ("name: haggle\ndescription: Price talk\nwhen: [vague]", "", "at least 1 character"),
        ("name: haggle\ndescription: Price talk\nwhen: [vague]", "x" * 1201, "at most 1200 characters"),
    ],
)
def test_a_skill_that_cannot_be_used_is_refused(root, head, body, why):  # noqa: F811
    skill = root / "skills" / "haggle"
    skill.mkdir()
    skill.joinpath("SKILL.md").write_text(f"---\n{head}\n---\n{body}\n", encoding="utf-8")
    with pytest.raises(RegistryError, match=why):
        load(root)
