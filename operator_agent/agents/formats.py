"""The JSON each agent must answer with."""

from collections.abc import Iterable

from operator_agent.core import vocab
from operator_agent.registry.schemas import Fact, Finding

TOPICS = ("price", "legal_or_security", "product", "times", "other")


def _object(**properties) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


TEXT = {"type": "string"}
MAYBE = {"type": ["string", "null"]}


def reading(
    facts: list[Fact], times: list[str], offered: bool = False, said_back: Iterable[str] = ()
) -> dict:
    offer = {"accepted_offer": MAYBE} if offered else {}
    judged = [f.id for f in facts if f.clear]
    vague = {"vague": {"type": "array", "items": {"type": "string", "enum": judged}}} if judged else {}
    confirmed = {"confirmed": _object(**{f: MAYBE for f in said_back})} if said_back else {}
    return _object(
        **offer,
        intent={"type": "string", "enum": list(vocab.INTENTS)},
        intent_quote=TEXT,
        topics={"type": "array", "items": {"type": "string", "enum": list(TOPICS)}},
        questions={"type": "array", "items": TEXT},
        facts=_object(**{f.id: MAYBE for f in facts}),
        **vague,
        **confirmed,
        accepted_time={"type": ["string", "null"], "enum": [*times, None]},
        leave_out={"type": "array", "items": TEXT},
        instruction_to_assistant=MAYBE,
    )


def _keeps(open_promises: list[int]) -> dict:
    numbers = {"type": "array", "items": {"type": "integer", "enum": open_promises}}
    return {"keeps": numbers} if open_promises else {}


def reply(open_promises: list[int], say_back: Iterable[str] = ()) -> dict:
    said = {"says_back": _object(**{f: TEXT for f in say_back})} if say_back else {}
    return _object(text=TEXT, **said, **_keeps(open_promises))


def brief() -> dict:
    return _object(brief=TEXT)


def outreach(slots: list[str], open_promises: list[int]) -> dict:
    return _object(**{s: TEXT for s in slots}, **_keeps(open_promises))


def findings(returns: dict[str, Finding], signs: int) -> dict:
    """What a specialist answers with, built from its entry."""

    def one(f: Finding) -> dict:
        if f.kind == "quote":
            return MAYBE
        proven = {"verdict": {"type": "string", "enum": f.options}, "quote": MAYBE}
        if f.kind == "choice":
            return _object(**proven)
        number = {"type": "integer", "enum": list(range(1, signs + 1))}
        return {"type": "array", "items": _object(n=number, **proven)}

    return _object(**{name: one(f) for name, f in returns.items()})


def unwritten(people: list[str]) -> dict:
    one = _object(who={"type": "string", "enum": people}, rule=TEXT, quote=TEXT)
    return _object(rules={"type": "array", "items": one})


def verdicts() -> dict:
    one = _object(
        n={"type": "integer"},
        verdict={"type": "string", "enum": ["backed", "not_a_claim", "unbacked"]},
        by=MAYBE,
    )
    return _object(sentences={"type": "array", "items": one})
