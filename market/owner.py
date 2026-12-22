"""The scripted owner. Answers approvals after a while, edits one, and changes a price mid-run."""

import json
from pathlib import Path

import yaml

from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.effects.gate import later
from operator_agent.registry.loader import load

HERE = Path(__file__).resolve().parent


class ScriptedOwner:
    def __init__(self, store: Store, registries: Path, script: Path = HERE / "owner.yaml"):
        self.store, self.registries = store, registries
        self.script = yaml.safe_load(script.read_text(encoding="utf-8"))

    def _due(self, approval) -> str:
        late = self.script["late"]
        wait = late["after_h"] if approval["id"] in late["approvals"] else self.script["answers_after_h"]
        return later(approval["asked_at"], hours=wait)

    def _changes(self) -> list[dict]:
        made = {c["at"] for c in self.store.logged("owner.changed")}
        return [c for c in self.script["changes"] if c["at"] not in made]

    def next_at(self) -> str | None:
        times = [self._due(a) for a in self.store.approvals(open_only=True)]
        return min(times + [c["at"] for c in self._changes()], default=None)

    def act(self):
        now = self.store.now()
        for change in self._changes():
            if change["at"] <= now:
                self._change(change)
        for a in self.store.approvals(open_only=True):
            if self._due(a) <= now:
                owner.approve(self.store, load(self.registries), a["id"], text=self._edit(a))

    def _change(self, change: dict):
        path = self.registries / "products" / f"{change['product']}.yaml"
        entry = yaml.safe_load(path.read_text(encoding="utf-8"))
        entry |= {"price_cents": change["price_cents"], "version": entry["version"] + 1}
        path.write_text(yaml.safe_dump(entry, sort_keys=False), encoding="utf-8")
        self.store.log("owner.changed", change)

    def _edit(self, approval) -> str | None:
        item = self.store.item(approval["key"])
        text = json.loads(item["payload"])["params"].get("text")
        for edit in self.script["edits"]:
            asked = [
                a for a in self.store.approvals() if self.store.item(a["key"])["effect"] == edit["effect"]
            ]
            if item["effect"] == edit["effect"] and asked.index(approval) + 1 == edit["nth"]:
                changed = text.replace(*edit["replace"], 1)
                return changed if changed != text else None
        return None
