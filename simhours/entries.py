"""The registry of one session: our agents and effects, with the entries of the business it sells for."""

import hashlib
import json
import re
import shutil
from pathlib import Path

import yaml

from operator_agent.claims import Unreadable
from operator_agent.registry.schemas import Topic

BUSINESS = Path(__file__).with_name("business")
WHOLE = ("products", "jobs", "templates")  # a business brings all of its own, so none of ours stays


def lay(ours: Path, business: Path | None, to: Path):
    """Written beside its place first, so a crash never leaves half of it."""
    if to.exists():
        return
    new = to.with_name(f"{to.name}.new")
    shutil.rmtree(new, ignore_errors=True)
    shutil.copytree(ours, new)
    if business:
        for folder in WHOLE:
            shutil.rmtree(new / folder)
        shutil.copytree(business, new, dirs_exist_ok=True)
        _drop_foreign(new)
    new.rename(to)


def _drop_foreign(root: Path):
    """Effects that call a web service this owner never allowed."""
    allowed = _read(root / "owner.yaml").get("allowed_hosts", [])
    for path in (root / "effects").glob("*.yaml"):
        host = _read(path).get("host")
        if host and host not in allowed:
            path.unlink()


def _read(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _write(path: Path, data: dict):
    new = path.with_suffix(".new")
    new.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000), encoding="utf-8")
    new.replace(path)


def name_owner(root: Path, name: str):
    path = root / "owner.yaml"
    entry = _read(path)
    if (old := entry["name"]) != name:
        entry["disclosure"] = entry["disclosure"].replace(old, name)
        _write(path, entry | {"name": name})


def add_questions(root: Path, job: str, questions: list[str]):
    """What the owner's people can be asked about, beside the questions the job has already."""
    path = root / "jobs" / f"{job}.yaml"
    entry = _read(path)
    asked = {t["ask"] for t in entry.get("interview", [])}
    new = [q for q in dict.fromkeys(questions) if q not in asked]
    topics = [Topic(id=f"offered-{n}", ask=q).model_dump(exclude_none=True) for n, q in enumerate(new, 1)]
    if topics:
        _write(path, entry | {"interview": [*topics, *entry.get("interview", [])]})


def price(root: Path, product: str) -> int:
    return _read(root / "products" / f"{product}.yaml")["offer"]["price_cents"]


def reprice(root: Path, product: str, cents: int, *, offer: bool):
    path = root / "products" / f"{product}.yaml"
    entry = _read(path)
    place = entry["offer"] if offer else entry
    if place["price_cents"] != cents:
        place["price_cents"] = cents
        _write(path, entry | {"version": entry["version"] + 1})


def add_rule(root: Path, rule_id: str, text: str, at: str):
    path = root / "rules.yaml"
    rules = _read(path)["rules"]
    if any(r["id"] == rule_id for r in rules):
        return
    number = max(r["number"] for r in rules) + 1
    new = {"id": rule_id, "number": number, "topic": f"owner.{rule_id}", "scope": "business"}
    new |= {"status": "active", "effective_at": at, "text": text, "source_quote": text, "inside": True}
    _write(path, {"rules": [*rules, new]})


def ask_first(root: Path, rule_id: str, actions: tuple[str, ...], fact: str, below: int):
    """From now on code itself asks the owner before these actions for a company below that number."""
    path = root / "rules.yaml"
    rules, asks = _read(path)["rules"], {"actions": [*actions], "fact": fact, "below": below}
    if any(r["id"] == rule_id and r.get("asks_first") != asks for r in rules):
        _write(path, {"rules": [r | {"asks_first": asks} if r["id"] == rule_id else r for r in rules]})


class Pages:
    """Says whether a claim's line in the world's evidence page still reads as it did."""

    def __init__(self, file: Path):
        self.file = file

    def changed(self, repo: str, tested: str, depends: list[str]) -> list[str]:
        try:
            page = json.loads(self.file.read_text(encoding="utf-8"))[repo]
        except (OSError, ValueError, KeyError) as e:
            raise Unreadable(f"the page {repo} wasn't read yet") from e
        return [d for d in depends if not _reads(page, d).startswith(tested)]


def _reads(page: str, evidence: str) -> str:
    line = re.search(rf"^\s*(- {re.escape(evidence)}:.*?)\s*$", page, re.M)
    return hashlib.sha256(line[1].encode()).hexdigest() if line else ""
