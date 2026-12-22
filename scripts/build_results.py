"""Rebuilds RESULTS.md from the records in evals/results and evals/weeks. Nothing in it is typed by hand."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results"
WEEKS = ROOT / "evals" / "weeks"
NOT_YET = "Restarts, claims and the graded week are added when they have run."


def records(folder: Path = RESULTS) -> list[dict]:
    found = [json.loads(p.read_text(encoding="utf-8")) | {"file": p.name} for p in folder.glob("*.json")]
    return sorted(found, key=lambda r: (r["name"] != "trial-1", r["name"] != "trial-2", r["name"]))


def weeks(folder: Path = WEEKS) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def sales_weeks(recs: list[dict]) -> list[str]:
    """Every full run of the market on real models, the bad ones too."""
    recs = [r for r in recs if "needs" not in r]
    if not recs:
        return []
    heads = (
        "Run",
        "Commit",
        "Prospects right",
        "Broken rules",
        "Sent",
        "Received",
        "Calls",
        "Pilots",
        "Charged",
    )
    out = ["", "## Four simulated weeks", "", row(*heads), row(*["---"] * len(heads))]
    for r in recs:
        link, score = f"[{r['name']}](evals/weeks/{r['name']}.json)", f"{r['right']} of {r['of']}"
        counts = (r["messages_sent"], r["messages_received"], r["calls_booked"], r["pilots_ordered"])
        out.append(row(link, r["commit"], score, len(r["wrong"]), *counts, f"${r['charged_usd']:.4f}"))
    last = recs[-1]
    ends = ", ".join(f"{n} {e.replace('_', ' ')}" for e, n in last["ends"].items())
    out += ["", f"**{last['name']}** ended with {ends}."]
    doubted, drafts = last["drafts_doubted"]
    out += [f"The claim checker doubted {doubted} of {drafts} drafts.", ""]
    out += [f"- Not right: {m.replace('|', '/')}" for m in last["misplaced"]]
    out += [f"- Broken rule: {w}" for w in last["wrong"]]
    heads = ("Week of", "Replies expected", "Replies", "Calls expected", "Calls")
    out += ["", row(*heads), row(*["---"] * len(heads))]
    for f in last["forecasts"]:
        got = ["not scored" if f[k] is None else f[k] for k in ("actual_replies", "actual_wins")]
        out.append(row(f["at"][:10], f["expected_replies"], got[0], f["expected_wins"], got[1]))
    out += ["", row("Agent", "Calls", "Charged"), row(*["---"] * 3)]
    out += [row(a, n, f"${last['usd'][a]:.4f}") for a, n in sorted(last["agents"].items())]
    return [*out, row("All", last["model_calls"], f"${last['charged_usd']:.4f}")]


def unclear_customers(recs: list[dict]) -> list[str]:
    """The same customers, who say what they need only when asked well, met by several versions."""
    recs = sorted((r for r in recs if "needs" in r), key=lambda r: ("before" not in r["name"], r["name"]))
    if not recs:
        return []
    heads = ("Run", "Commit", "Needs that came out", "Kept", "Confirmed", "Questions asked")
    heads += ("Prospects right", "Broken rules", "Pilots", "Charged")
    out = ["", "## Customers who don't say what they need", ""]
    out += ["Two weeks with ten customers. Nine have a need that only a concrete question brings out.", ""]
    out += [row(*heads), row(*["---"] * len(heads))]
    for r in recs:
        n, link = r["needs"], f"[{r['name']}](evals/weeks/{r['name']}.json)"
        found = [f"{n[k]} of {n['of']}" for k in ("clear", "kept", "confirmed")]
        score = (f"{r['right']} of {r['of']}", len(r["wrong"]), r["pilots_ordered"])
        out.append(row(link, r["commit"], *found, n["questions"], *score, f"${r['charged_usd']:.4f}"))
    return out


def row(*cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def by_case(record: dict) -> dict[str, list[bool]]:
    found: dict[str, list[bool]] = {}
    for r in sorted(record["results"], key=lambda r: (r["case"], r["run"])):
        found.setdefault(r["case"], []).append(r["passed"])
    return found


def build(recs: list[dict], played: list[dict]) -> str:
    source = "Built by `make results` from `evals/results/` and `evals/weeks/`. "
    out = ["# Results", "", source + NOT_YET, ""]
    out += [
        "## Evals per version",
        "",
        "The gate uses pass^k, because a customer gets one conversation. A high pass@k beside a low pass^k"
        " means unreliable, and both low means the version can't do the case.",
        "",
        "A dirty commit means the code had changes that weren't committed yet.",
        "",
    ]
    out += [
        row(
            "Version",
            "Commit",
            "Runs passed",
            "Passed every run (pass^k)",
            "Passed at least once (pass@k)",
            "Runs per case",
            "Charged",
            "Record",
        )
    ]
    out += [row(*["---"] * 8)]
    for r in recs:
        cases = by_case(r)
        runs = [p for ps in cases.values() for p in ps]
        every, once = (f"{sum(map(f, cases.values()))} of {len(cases)}" for f in (all, any))
        fewest, most = min(map(len, cases.values())), max(map(len, cases.values()))
        cost, link = f"${r['charged_usd']:.4f}", f"[{r['file']}](evals/results/{r['file']})"
        score, each = f"{sum(runs)} of {len(runs)}", str(most) if fewest == most else f"{fewest} to {most}"
        out.append(row(r["name"], r["commit"], score, every, once, each, cost, link))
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
    return "\n".join(out + unclear_customers(played) + sales_weeks(played)) + "\n"


if __name__ == "__main__":
    (ROOT / "RESULTS.md").write_text(build(records(), weeks()), encoding="utf-8", newline="\n")
    print("RESULTS.md rebuilt")
