"""The scripted owner: answers approvals, edits one, refuses one, changes a price and a rule, stops once."""

import json
from pathlib import Path

import yaml

from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.effects.gate import later
from operator_agent.registry.loader import load

HERE = Path(__file__).resolve().parent
LEAVE_OUT = "Leave out whatever the product entry and our rules don't say."


class ScriptedOwner:
    def __init__(self, store: Store, registries: Path, script: Path = HERE / "owner.yaml", read=None):
        self.store, self.registries = store, registries
        self.load = read or (lambda: load(registries))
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
        times += [c["at"] for c in self._changes()]
        times += [at for name, at, _ in self._once() if name not in self._made()]
        return min(times, default=None)

    def _made(self) -> set[str]:
        return {d["what"] for d in self.store.logged("owner.did")}

    def _once(self) -> list[tuple]:
        """Things the owner does one time each: what, when, how."""
        stop, rule = self.script["stop"], self.script["rule"]
        return [
            ("rule", rule["at"], lambda: self._new_rule(rule)),
            ("stop", stop["at"], lambda: owner.kill(self.store)),
            ("resume", stop["until"], lambda: owner.resume(self.store)),
        ]

    def _new_rule(self, new: dict):
        path = self.registries / "rules.yaml"
        rules = yaml.safe_load(path.read_text(encoding="utf-8"))
        old = next(r for r in rules["rules"] if r["id"] == new["replaces"])
        fresh = {**old, "id": f"{old['id']}b", "number": len(rules["rules"]) + 1, "supersedes": old["id"]}
        fresh |= {"text": new["text"], "source_quote": new["quote"], "effective_at": new["at"]}
        old["status"] = "replaced"
        rules["rules"].append(fresh)
        path.write_text(yaml.safe_dump(rules, sort_keys=False), encoding="utf-8")
        path = self.registries / "jobs" / f"{new['job']}.yaml"
        job = yaml.safe_load(path.read_text(encoding="utf-8"))
        job |= {"limits": new["limits"], "version": job["version"] + 1}
        path.write_text(yaml.safe_dump(job, sort_keys=False), encoding="utf-8")

    def act(self):
        now = self.store.now()
        for name, at, do in self._once():
            if at <= now and name not in self._made():
                do()
                self.store.log("owner.did", {"what": name})
        for change in self._changes():
            if change["at"] <= now:
                self._change(change)
        for a in self.store.approvals(open_only=True):
            if self._due(a) > now:
                continue
            if note := self._refusal(a):
                owner.reject(self.store, a["id"], note)
            else:
                owner.approve(self.store, self.load(), a["id"], text=self._edit(a))

    def _change(self, change: dict):
        path = self.registries / "products" / f"{change['product']}.yaml"
        entry = yaml.safe_load(path.read_text(encoding="utf-8"))
        entry |= {"price_cents": change["price_cents"], "version": entry["version"] + 1}
        path.write_text(yaml.safe_dump(entry, sort_keys=False), encoding="utf-8")
        self.store.log("owner.changed", change)

    def _nth(self, approval, effect: str) -> int | None:
        """Which approval of this effect it is, or None for another effect."""
        asked = [a["id"] for a in self.store.approvals() if self.store.item(a["key"])["effect"] == effect]
        return asked.index(approval["id"]) + 1 if approval["id"] in asked else None

    def _refusal(self, approval) -> str | None:
        found = (r["note"] for r in self.script["rejects"] if self._nth(approval, r["effect"]) == r["nth"])
        if note := next(found, None):
            return note
        before = any(a["decision"] == "rejected" for a in self.store.approvals(approval["key"]))
        doubted = self._doubts(approval)
        return LEAVE_OUT if doubted and (not before or not self._kept(approval)) else None

    def _doubts(self, approval) -> list[str]:
        """What the checker couldn't back. A question states nothing, so that isn't the owner's worry."""
        payload = json.loads(self.store.item(approval["key"])["payload"])
        doubts, text = payload.get("about", {}).get("doubts", []), payload["params"].get("text", "")
        return [d for d in doubts if d in text and not d.endswith("?")]

    def _edit(self, approval) -> str | None:
        item = self.store.item(approval["key"])
        text = json.loads(item["payload"])["params"].get("text")
        for edit in self.script["edits"]:
            if self._nth(approval, edit["effect"]) == edit["nth"]:
                changed = text.replace(*edit["replace"], 1)
                return changed if changed != text else None
        return self._kept(approval) if self._doubts(approval) else None

    def _kept(self, approval) -> str:
        text = json.loads(self.store.item(approval["key"])["payload"])["params"]["text"]
        for doubt in self._doubts(approval):
            text = text.replace(doubt, "", 1)
        return text.strip()
