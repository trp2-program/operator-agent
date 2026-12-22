"""Rebuilds RESULTS.md from the records in evals/results. Nothing in it is typed by hand."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results"
NOT_YET = (
    "The sales week, messages, claims, opt-outs, restarts, pilots and forecasts are added when they have run."
)


def records(folder: Path = RESULTS) -> list[dict]:
    found = [json.loads(p.read_text(encoding="utf-8")) | {"file": p.name} for p in folder.glob("*.json")]
    return sorted(found, key=lambda r: (r["name"] != "trial-1", r["name"] != "trial-2", r["name"]))


def row(*cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def by_case(record: dict) -> dict[str, list[bool]]:
    found: dict[str, list[bool]] = {}
    for r in sorted(record["results"], key=lambda r: (r["case"], r["run"])):
        found.setdefault(r["case"], []).append(r["passed"])
    return found


def build(recs: list[dict]) -> str:
    out = ["# Results", "", "Built by `make results` from `evals/results/`. " + NOT_YET, ""]
    out += [
        "## Evals per version",
        "",
        "A dirty commit means the code had changes that weren't committed yet.",
        "",
    ]
    out += [
        row(
            "Version",
            "Commit",
            "Runs passed",
            "Cases that passed every run",
            "Runs per case",
            "Charged",
            "Record",
        )
    ]
    out += [row(*["---"] * 7)]
    for r in recs:
        cases = by_case(r)
        runs = [p for ps in cases.values() for p in ps]
        every = sum(all(ps) for ps in cases.values())
        cost, link = f"${r['charged_usd']:.4f}", f"[{r['file']}](evals/results/{r['file']})"
        score, each = f"{sum(runs)} of {len(runs)}", len(runs) // len(cases)
        out.append(row(r["name"], r["commit"], score, f"{every} of {len(cases)}", each, cost, link))
    last = recs[-1]
    out += ["", f"## Latest version: {last['name']}", "", row("Case", "Covers", "Passed", "What went wrong")]
    out += [row(*["---"] * 4)]
    for case, passed in by_case(last).items():
        mine = [r for r in last["results"] if r["case"] == case]
        wrong = "; ".join(sorted({p.replace("|", "\\|") for r in mine for p in r["problems"]}))
        out.append(row(case, ", ".join(mine[0]["covers"]), f"{sum(passed)} of {len(passed)}", wrong))
    cost: dict[str, float] = {}
    for r in last["results"]:
        for agent, usd in r["usd"].items():
            cost[agent] = cost.get(agent, 0) + usd
    n = len(last["results"])
    out += ["", "## Cost per agent", "", row("Agent", "Total", "Per prospect played"), row(*["---"] * 3)]
    out += [row(a, f"${usd:.4f}", f"${usd / n:.5f}") for a, usd in sorted(cost.items())]
    total = sum(cost.values())
    out += [row("All", f"${total:.4f}", f"${total / n:.5f}")]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    (ROOT / "RESULTS.md").write_text(build(records()), encoding="utf-8", newline="\n")
    print("RESULTS.md rebuilt")
