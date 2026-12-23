"""What makes an order one to look at twice. Code decides here; the reader's word is only one of the signs."""

from typing import NamedTuple

from operator_agent.agents.checks import ADDRESS
from operator_agent.core import memory
from operator_agent.core.store import Store

SAYS = {
    "instruction_found": "tried to give me instructions",
    "link_in_the_work": "wants work with a link or an address in it",
}


class Doubt(NamedTuple):
    flag: str
    who: str | None
    words: str

    def __str__(self):
        return f"{self.who or 'Somebody'} {SAYS[self.flag]}: {self.words!r}"


def doubts(store: Store, case_id: str, about: dict) -> list[Doubt]:
    """Each reason to look twice at this order, with the words that gave it."""
    who, rows = about.get("person"), memory.entries(store, "work", case_id, "current")
    found = [Doubt("instruction_found", r["person"], r["text"]) for r in rows if r["key"] == memory.TOLD_US]
    found += [Doubt("link_in_the_work", who, w) for w in about.get("work", []) if ADDRESS.search(w)]
    return found


def remarks(about: dict) -> str:
    """What else stood in the yes and no field holds. Often harmless, so it is shown and not a warning."""
    return " ".join(f"They also wrote: {s!r}." for s in about.get("unread", []))
