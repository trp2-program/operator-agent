"""The JSON each agent must answer with."""

from collections.abc import Iterable

from operator_agent.core import vocab
from operator_agent.registry.schemas import Fact, Finding


def _object(**properties) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


TEXT = {"type": "string"}
MAYBE = {"type": ["string", "null"]}
# asked for words alone, the model often passed over "I do" because it names nobody
PERSON = _object(who={"type": "string", "enum": ["writer", "someone_else", "not_said"]}, words=MAYBE)

TELLS = {"type": "string", "enum": ["tells", "judges", "nothing"]}
ACCEPTED = _object(answer={"type": "string", "enum": ["yes", "no_or_wait", "not_said"]}, words=MAYBE)
ASKED = _object(answer={"type": "string", "enum": ["yes", "not_said"]}, words=MAYBE)


def _found(facts: list[Fact]) -> dict:
    # a fixed place for every answer: a free list let the model repeat an entry, or leave one out
    # neither the verdict nor the quotes are enough alone: each lets other vague needs through
    parts = {
        f.id: _object(words=MAYBE, **dict.fromkeys(f.clear, MAYBE), answer=TELLS) for f in facts if f.clear
    }
    judged = {"clarity": _object(**parts)} if parts else {}
    return {"facts": _object(**{f.id: PERSON if f.kind == "person" else MAYBE for f in facts}), **judged}


def _agreed(said_back: Iterable[str]) -> dict:
    # asked for a quote alone, the model often copied our sentence or left out their yes
    one = _object(answer={"type": "string", "enum": ["agrees", "changes", "silent"]}, words=MAYBE)
    return {"confirmed": _object(**dict.fromkeys(said_back, one))} if said_back else {}


def telling(facts: list[Fact], said_back: Iterable[str] = ()) -> dict:
    """What a message tells us. Asked apart from what it is: one call for both missed a third of it."""
    return _object(**_found(facts), **_agreed(said_back))


def reading(times: list[str], offered: bool = False, unpriced: bool = False, call: bool = False) -> dict:
    offer = {"accepted_offer": ACCEPTED} if offered else {"asks_to_order": ASKED} if unpriced else {}
    return _object(
        **offer,
        **({"asks_for_call": ASKED} if call else {}),
        intent={"type": "string", "enum": list(vocab.INTENTS)},
        intent_quote=TEXT,
        topics=_object(**{t: {"type": "boolean"} for t in vocab.TOPICS}),
        questions={"type": "array", "items": TEXT},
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


def command(names: list[str], fields: list[str]) -> dict:
    which = {"type": ["string", "null"], "enum": [*names, None]}
    return _object(command=which, fields=_object(**dict.fromkeys(fields, MAYBE)))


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
        # a place for each sign, because in a list some were left out
        return _object(**{f"sign_{n}": _object(**proven) for n in range(1, signs + 1)})

    return _object(**{name: one(f) for name, f in returns.items()})


def marks(answer: dict) -> dict[int, dict]:
    return {int(k.removeprefix("sign_")): v for k, v in answer.items()}


def several(one: dict, ids: list[str]) -> dict:
    """The same answer for each of several things."""
    each = _object(company={"type": "string", "enum": ids}, **one["properties"])
    return _object(companies={"type": "array", "items": each})


def unwritten(people: list[str], follow_up: bool = False) -> dict:
    who = {"type": "string", "enum": people}
    one = _object(who=who, rule=TEXT, quote=TEXT, customers_may_hear={"type": "boolean"})
    rules = {"type": "array", "items": one}
    if not follow_up:
        return _object(rules=rules)
    return _object(rules=rules, follow_up={"anyOf": [_object(who=who, question=TEXT), {"type": "null"}]})


def verdicts() -> dict:
    one = _object(
        n={"type": "integer"},
        verdict={"type": "string", "enum": ["backed", "not_a_claim", "unbacked"]},
        by=MAYBE,
    )
    return _object(sentences={"type": "array", "items": one})
