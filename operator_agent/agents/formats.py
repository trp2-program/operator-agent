"""The JSON each agent must answer with."""

from operator_agent.core import vocab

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


def reading(facts: list[str], times: list[str], offered: bool = False) -> dict:
    offer = {"accepted_offer": MAYBE} if offered else {}
    return _object(
        **offer,
        intent={"type": "string", "enum": list(vocab.INTENTS)},
        intent_quote=TEXT,
        topics={"type": "array", "items": {"type": "string", "enum": list(TOPICS)}},
        questions={"type": "array", "items": TEXT},
        facts=_object(**{f: MAYBE for f in facts}),
        accepted_time={"type": ["string", "null"], "enum": [*times, None]},
        leave_out={"type": "array", "items": TEXT},
        instruction_to_assistant=MAYBE,
    )


def _keeps(open_promises: list[int]) -> dict:
    numbers = {"type": "array", "items": {"type": "integer", "enum": open_promises}}
    return {"keeps": numbers} if open_promises else {}


def reply(open_promises: list[int]) -> dict:
    return _object(text=TEXT, **_keeps(open_promises))


def brief() -> dict:
    return _object(brief=TEXT)


def outreach(slots: list[str], open_promises: list[int]) -> dict:
    return _object(**{s: TEXT for s in slots}, **_keeps(open_promises))


def fit(signs: int) -> dict:
    one = _object(
        n={"type": "integer", "enum": list(range(1, signs + 1))},
        verdict={"type": "string", "enum": ["yes", "no", "unknown"]},
        quote=MAYBE,
    )
    return _object(signs={"type": "array", "items": one}, angle=MAYBE)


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
