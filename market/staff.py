"""The owner's people, played by a script: they answer what they are asked, and say when they don't know."""

import re
from pathlib import Path

import yaml

from operator_agent.connectors.base import CallUnknown

STAFF = Path(__file__).with_name("staff.yaml")


class ScriptedStaff:
    operations: dict = {}

    def __init__(self, script: Path = STAFF):
        self.script = {p["id"]: p for p in yaml.safe_load(script.read_text(encoding="utf-8"))["people"]}
        self.asked: list[tuple[str, str]] = []
        self.away: set[str] = set()

    async def people(self) -> list[dict]:
        return [{k: p[k] for k in ("id", "name", "role")} for p in self.script.values()]

    async def ask(self, person: str, question: str) -> str:
        if person in self.away:
            raise CallUnknown(f"{person} can't be reached")
        first = not any(who == person for who, _ in self.asked)
        self.asked.append((person, question))
        p = self.script[person]
        told = [k["text"] for k in p["knows"] if re.search(k["about"], question, re.I)]
        return " ".join([*([p["says"]] if first else []), *(told or [p["else"]])])

    def close(self):
        pass
