"""Links the brief's behaviours to requirement ids, and ids to the tests and eval cases that prove them."""

import ast
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ID = re.compile(r"\b[A-Z]+-\d{2}\b")
ROOT = Path(__file__).resolve().parent.parent
RANGE = re.compile(r"\b([A-Z]+)-(\d{2}) to \1-(\d{2})\b")


@dataclass
class Requirement:
    proof: set[str]
    milestone: str


@dataclass
class Spec:
    requirements: dict[str, Requirement] = field(default_factory=dict)
    mapped: dict[str, set[str]] = field(default_factory=dict)
    droppable: dict[str, tuple[str, str]] = field(default_factory=dict)
    finished: set[str] = field(default_factory=set)
    duplicates: list[str] = field(default_factory=list)


def _ids(text: str) -> set[str]:
    spans = {f"{a}-{n:02d}" for a, lo, hi in RANGE.findall(text) for n in range(int(lo), int(hi) + 1)}
    return spans | set(ID.findall(text))


def read_spec(text: str) -> Spec:
    spec, section, header = Spec(), "", True
    if m := re.search(r"\*\*Finished milestones:\*\*(.*)", text):
        spec.finished = set(re.findall(r"\bM\d\w?\b", m.group(1)))
    for line in text.splitlines():
        if line.startswith("## "):
            section, header = line[3:].strip(), True
        if not line.startswith("|"):
            continue
        if set(line) <= set("|- "):
            header = False
            continue
        if header:
            continue
        cells = [c.strip() for c in line.strip()[1:-1].split("|")]
        if section == "Map from the brief":
            spec.mapped[cells[0]] = _ids(cells[1])
        elif section == "Deferrable":
            spec.droppable[cells[0]] = (cells[1], cells[2])
        elif len(cells) == 6 and ID.fullmatch(cells[0]):
            if cells[0] in spec.requirements:
                spec.duplicates.append(cells[0])
            spec.requirements[cells[0]] = Requirement(set(re.findall("[TE]", cells[4])), cells[5])
    return spec


def read_tests(folder: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in sorted(folder.rglob("test_*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            for mark in getattr(node, "decorator_list", []):
                if isinstance(mark, ast.Call) and ast.unparse(mark.func) == "pytest.mark.req":
                    for arg in mark.args:
                        found.setdefault(ast.literal_eval(arg), set()).add(f"{path.name}::{node.name}")
    return found


def read_cases(folder: Path) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in sorted(folder.rglob("*.yaml")):
        for id_ in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("covers", []):
            found.setdefault(id_, set()).add(path.name)
    return found


def problems(spec: Spec, behaviours: set[str], tests: dict, cases: dict) -> list[str]:
    out = [f"{i} is defined twice" for i in spec.duplicates]
    known, mapped = set(spec.requirements), set().union(*spec.mapped.values())
    out += [f"map row '{row}' has no id" for row, ids in spec.mapped.items() if not ids]
    out += [f"the map names {i}, which isn't defined" for i in sorted(mapped - known)]
    out += [f"{i} is in no map row" for i in sorted(known - mapped)]
    rows = {row.split()[0] for row in spec.mapped if row}
    out += [f"{b} from REQUIREMENTS.md is in no map row" for b in sorted(behaviours - rows)]
    for kind, links in (("test", tests), ("eval case", cases)):
        for i in sorted(links.keys() - known):
            out.append(f"{kind} {min(links[i])} names {i}, which isn't defined")
    dropped = set()
    for i, (status, reason) in spec.droppable.items():
        if i not in known:
            out.append(f"{i} is deferrable but isn't defined")
        if status == "dropped" and not reason:
            out.append(f"{i} is dropped without a reason")
        elif status == "dropped":
            dropped.add(i)
    for i, r in spec.requirements.items():
        if r.milestone in spec.finished and i not in dropped:
            if "T" in r.proof and i not in tests:
                out.append(f"{i} ({r.milestone} is finished) has no test")
            if "E" in r.proof and i not in cases:
                out.append(f"{i} ({r.milestone} is finished) has no eval case")
    return out


def main() -> int:
    spec = read_spec((ROOT / "docs/ACCEPTANCE.md").read_text(encoding="utf-8"))
    brief = (ROOT / "docs/REQUIREMENTS.md").read_text(encoding="utf-8")
    behaviours = set(re.findall(r"^\| (B\d+) \|", brief, re.M))
    tests, cases = read_tests(ROOT / "tests"), read_cases(ROOT / "evals" / "cases")
    for i, names in read_cases(ROOT / "evals" / "comparisons").items():
        cases.setdefault(i, set()).update(names)
    for i, r in spec.requirements.items():
        proof = sorted(tests.get(i, set()) | cases.get(i, set()))
        if proof or r.milestone in spec.finished:
            print(f"{i}  {r.milestone:<4} {', '.join(proof) or '-'}")
    found = problems(spec, behaviours, tests, cases)
    for p in found:
        print("PROBLEM:", p)
    print(f"{len(spec.requirements)} requirements, {len(behaviours)} behaviours, {len(found)} problems")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
