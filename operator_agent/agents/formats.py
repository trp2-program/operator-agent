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


def reading(facts: list[str], times: list[str]) -> dict:
    return _object(
        intent={"type": "string", "enum": list(vocab.INTENTS)},
        intent_quote=TEXT,
        topics={"type": "array", "items": {"type": "string", "enum": list(TOPICS)}},
        questions={"type": "array", "items": TEXT},
        facts=_object(**{f: MAYBE for f in facts}),
        accepted_time={"type": ["string", "null"], "enum": [*times, None]},
        leave_out={"type": "array", "items": TEXT},
        instruction_to_assistant=MAYBE,
    )


def reply() -> dict:
    return _object(text=TEXT)


def outreach(slots: list[str]) -> dict:
    return _object(**{s: TEXT for s in slots})


def verdicts() -> dict:
    one = _object(
        n={"type": "integer"},
        verdict={"type": "string", "enum": ["backed", "not_a_claim", "unbacked"]},
        by=MAYBE,
    )
    return _object(sentences={"type": "array", "items": one})
