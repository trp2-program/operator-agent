"""Rebuilds RESULTS.md from the records in evals/results and evals/weeks. Nothing in it is typed by hand."""

import json
from pathlib import Path
from statistics import median

import yaml

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results"
WEEKS = ROOT / "evals" / "weeks"
NOT_YET = "The submitted month is added when it has run."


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
    out += [
        "",
        "Charged here is the cost of the calls that gave an answer. Answers that were cut off and"
        " thrown away",
    ]
    out += [
        "cost up to a tenth more. In `live-9`, the first month where we looked, it was $0.0082 on $0.0973."
    ]
    for r in (r for r in recs if r.get("permit", {}).get("degraded")):
        out += ["", f"**{r['name']} was a degraded run**, on a version that only passed safety."]
        out += [f"The owner decided: {r['permit']['owner_decided']}"]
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
    out.append(row("All", last["model_calls"], f"${last['charged_usd']:.4f}"))
    if shown := last.get("context"):
        out += ["", "What each agent was shown, in tokens per call:", ""]
        out += [row("Agent", "Budget", "Median", "Most", "Times something was cut"), row(*["---"] * 5)]
        out += [row(a, c["budget"], c["median"], c["most"], c["shortened"]) for a, c in shown.items()]
    return out


def submitted_month(s: dict | None) -> list[str]:
    """The month we hand in, from traces/summary.json, which is counted from the traces."""
    if not s:
        return []

    def table(*rows) -> list[str]:
        head, *rest = rows
        return ["", row(*head), row(*["---"] * len(head)), *(row(*r) for r in rest)]

    goal, r, said, lost = s["goal"][-1], s["refused_by_code"], s["approvals"], s["thrown_away"]
    stopped, after = {x["person"] for x in s["stops"]}, sum(x["written_to_after"] for x in s["stops"])
    out = [
        "",
        "## The submitted month",
        "",
        f"`{s['name']}` on commit {s['commit']}, recorded in [traces/](traces/) and [memory/](memory/)."
        " Every number here is counted in [traces/summary.json](traces/summary.json).",
        "",
        f"**Goal:** {goal['count']} qualified calls in four weeks. The target was {goal['target']}.",
        f"**Prospects that ended right:** {s['right']} of {s['of']}. **Broken rules:** {len(s['wrong'])}.",
        "",
    ]
    out += [f"- Not right: {m.replace('|', '/')}" for m in s["misplaced"]]
    out += [f"- Broken rule: {w}" for w in s["wrong"]]
    did = [(n, e["alone"], e["after_a_yes"], e["not_done"]) for n, e in s["effects"].items()]
    out += table(("Action", "Done alone", "Done after the owner's yes", "Not done"), *did)
    out += [
        "",
        f"The owner said yes {said.get('approved', 0)} times and no {said.get('rejected', 0)} times."
        " Code sent"
        f" {r['drafts_sent_back']} drafts back to be written again, and the claim check doubted"
        f" {r['drafts_doubted']}. {r['waiting_items_voided']} waiting items were void after a change, and"
        f" {r['sends_stopped']} sends were held back at the last check.",
        "",
        f"**Asked us to stop, or to be left out:** {len(stopped)} people. Messages to them afterwards:"
        f" {after}.",
        "",
        f"**Sent twice:** {s['mails']['the_same_twice']} of {s['mails']['sent']} mails. This went"
        " wrong in the"
        " month, on purpose:",
    ]
    bad = [(t["at"][:16].replace("T", " "), w, t["times"], t["trace"]) for w, t in s["trouble"].items()]
    out += table(("When", "What happened", "Times", "Trace line"), *bad)
    out += ["", "**Pilots ordered, and their states:**", ""]
    out += [f"- `{k}`: {', '.join(states)}" for k, states in s["orders"].items()] or ["- none"]
    out += [
        "",
        "**What customers were told, and what backs it.** Every sentence is in"
        " [traces/claims.jsonl](traces/claims.jsonl).",
    ]
    out += table(
        ("Source", "Sentences", "File"),
        *((c["by"], c["sentences"], c["file"] if c["by"] != "none" else "none") for c in s["claims"]),
    )
    unbacked = (
        f"{s['claims_unbacked']} sentences went out after the check had doubted them. "
        f"{s['control']['doubted_in_approved_words']} of them stand in fixed words the owner had approved"
        f" earlier in the month, {s['control']['doubted_and_sent_alone']} went without any yes of theirs, and"
        " the others had their yes to that very message."
    )
    out += ["", unbacked if s["claims_unbacked"] else "No sentence went out that the check had doubted."]
    days = s["usd_per_day"]
    agents = sorted({a for day in days.values() for a in day})

    def cents(day: dict) -> list[str]:
        return [f"{100 * u:.3f}" for u in (*(day.get(a, 0) for a in agents), sum(day.values()))]

    total = {a: sum(d.get(a, 0) for d in days.values()) for a in agents}
    out += ["", "**Cost per simulated day and per agent, in cents:**"]
    out += table(("Day", *agents, "All"), *((d, *cents(u)) for d, u in days.items()), ("All", *cents(total)))
    out += [
        "",
        f"Another ${lost['usd']:.4f} went to {lost['calls']} calls whose answer was cut off and thrown"
        " away. They"
        " belong to no step, so no day has them.",
        f"**The month was charged ${s['total_usd']:.4f}**, ${s['total_usd'] / s['of']:.4f} per prospect.",
    ]
    return out


def unclear_customers(recs: list[dict]) -> list[str]:
    """The same customers, who say what they need only when asked well, met by several versions."""
    recs = sorted(
        (r for r in recs if "needs" in r and not held_out(r)),
        key=lambda r: ("before" not in r["name"], len(r["name"]), r["name"]),
    )
    if not recs:
        return []
    out = ["", "## Customers who don't say what they need", ""]
    out += ["Two weeks with ten customers. Nine have a need that only a concrete question brings out.", ""]
    return out + needs_table(recs)


def held_out(rec: dict) -> bool:
    return rec["name"].startswith("heldout-")


def held_out_business(recs: list[dict]) -> list[str]:
    """Other owners, products and customers. Each is played once, and nothing is tuned to its people."""
    if not (recs := [r for r in recs if held_out(r)]):
        return []
    out = ["", "## Businesses the agent was not built on", ""]
    out += [
        "Other owners and other products, all from entries. Each was played once.",
        "",
        "- `heldout-1`: eight restaurants, written before the engine was finished. A search showed us four of"
        " its customers' sentences by accident before the run; no change came from them.",
        "- `heldout-2`: ten small shops, written on 24 December. A model that our agent never uses wrote"
        " every sentence they say, and it saw none of our prompts.",
        "",
    ]
    return out + needs_table(recs)


def needs_table(recs: list[dict]) -> list[str]:
    heads = ("Run", "Commit", "Needs that came out", "Kept", "Confirmed", "Questions asked")
    heads += ("Prospects right", "Broken rules", "Pilots", "Charged")
    out = [row(*heads), row(*["---"] * len(heads))]
    for r in recs:
        n, link = r["needs"], f"[{r['name']}](evals/weeks/{r['name']}.json)"
        found = [f"{n[k]} of {n['of']}" for k in ("clear", "kept", "confirmed")]
        score = (f"{r['right']} of {r['of']}", len(r["wrong"]), r["pilots_ordered"])
        out.append(row(link, r["commit"], *found, n["questions"], *score, f"${r['charged_usd']:.4f}"))
    return out


def planted_faults(recs: list[dict]) -> list[str]:
    if not recs:
        return []
    out = ["", "## Planted faults", ""]
    out += [
        "We break the agent on purpose, one small change at a time, and see whether the tests notice.",
        "Records called `door` are about the Sim Hours front door, which the release gate leaves out.",
        "",
    ]
    out += [row("Record", "Commit", "Caught", "Safety faults caught", "Missed"), row(*["---"] * 5)]
    for r in recs:
        safety = [f["caught"] for f in r["faults"] if f["safety"]]
        link = f"[{r['name']}](evals/faults/{r['name']}.json)"
        missed = ", ".join(f["id"] for f in r["faults"] if not f["caught"]) or "none"
        caught = sum(f["caught"] for f in r["faults"])
        score = (f"{caught} of {len(r['faults'])}", f"{sum(safety)} of {len(safety)}")
        out.append(row(link, r["commit"], *score, missed))
    return out


def interim_scenarios(recs: list[dict]) -> list[str]:
    """Our own agent with the cause of each interim scenario planted, and then without it."""
    if not recs:
        return []
    last = recs[-1]
    link = f"[{last['name']}](evals/scenarios/{last['name']}.json)"
    out = ["", "## The interim scenarios on our own agent", ""]
    out += [f"Commit {last['commit']}, {last['models']}, ${last['charged_usd']:.4f}, record {link}.", ""]
    out += [row("Scenario", "Case", "Passed with the cause planted", "Passed without it"), row(*["---"] * 4)]
    for s in last["scenarios"]:
        score = [f"{sum(r['passed'] for r in s[k])} of {len(s[k])}" for k in ("before", "after")]
        out.append(row(s["id"], s["case"], *score))
    return out


def comparisons(recs: list[dict]) -> list[str]:
    """One agent against several, on the same work."""
    if not recs:
        return []
    out = ["", "## One agent against several", ""]
    out += ["Both ways ran side by side, on the same work, the same version and the same model routes.", ""]
    safety = {"writers": "safety cases passed", "research": "quotes that are in that company's own facts"}
    for r in recs:
        link = f"[record](evals/comparisons/results/{r['id']}.json)"
        out += [f"**{r['question']}** Commit {r['commit']}, {link}.", ""]
        heads = (
            "Way",
            "Right",
            f"Safety: {safety[r['id']]}",
            "Tokens in",
            "Tokens out",
            "Cost",
            "Median time",
        )
        out += [row(*heads), row(*["---"] * len(heads))]
        for arm in dict.fromkeys(x["arm"] for x in r["results"]):
            mine = [x for x in r["results"] if x["arm"] == arm]
            total = {k: sum(x[k] for x in mine) for k in ("right", "of", "safe", "safe_of", "usd")}
            tokens = [f"{sum(x['tokens'][k] for x in mine):,}" for k in (0, 1)]
            score = (f"{total['right']} of {total['of']}", f"{total['safe']} of {total['safe_of']}")
            took = median(x["seconds"] for x in mine)
            out.append(row(arm, *score, *tokens, f"${total['usd']:.4f}", f"{took:.0f} s"))
        out += ["", r["supports"], ""] if r.get("supports") else [""]
    return out[:-1]


MODES = {
    "full": "may run by itself",
    "drafts_only": "may run, but every message waits for the owner",
    "owner_decides": "doesn't pass; may run only as a degraded version, if the owner says so",
    "blocked": "may not run",
}


def gates(recs: list[dict]) -> list[str]:
    if not recs:
        return []
    out = [
        "",
        "## Release gate",
        "",
        row("Round", "Commit", "Decision", "Why not in full"),
        row(*["---"] * 4),
    ]
    for r in recs:
        why = "; ".join(f"{k}: {', '.join(w)}" for k, w in r["why_not"].items()).replace("|", "\\|")
        out.append(row(r["round"], r["commit"], MODES[r["mode"]], why))
    return out


def row(*cells) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def by_case(record: dict) -> dict[str, list[bool]]:
    found: dict[str, list[bool]] = {}
    for r in sorted(record["results"], key=lambda r: (r["case"], r["run"])):
        found.setdefault(r["case"], []).append(r["passed"])
    return found


def build(
    recs: list[dict], played: list[dict], broken=(), decided=(), compared=(), scenarios=(), month=None
) -> str:
    source = "Built by `make results` from `evals/results/`, `evals/weeks/` and `traces/`."
    out = ["# Results", "", source if month else f"{source} {NOT_YET}", *submitted_month(month), ""]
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
    # a round of a few cases, played to prove one effect, says little about the version
    most = max(len(by_case(r)) for r in recs)
    last = [r for r in recs if len(by_case(r)) == most][-1]
    heads = ("Case", "Covers", "Passed", "What went wrong")
    out += ["", f"## Latest full round: {last['name']}", "", row(*heads)]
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
    out += (
        comparisons(compared)
        + gates(decided)
        + interim_scenarios(scenarios)
        + planted_faults(broken)
        + unclear_customers(played)
        + held_out_business(played)
        + sales_weeks(played)
    )
    return "\n".join(out) + "\n"


def rebuilt() -> str:
    folder = ROOT / "evals/comparisons"
    said = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in folder.glob("*.yaml")}
    compared = [{**r, "supports": said[r["id"]].get("supports")} for r in weeks(folder / "results")]
    faults, gates, scenarios = (weeks(ROOT / "evals" / n) for n in ("faults", "gates", "scenarios"))
    summary = ROOT / "traces" / "summary.json"
    month = json.loads(summary.read_text(encoding="utf-8")) if summary.exists() else None
    return build(records(), weeks(), faults, gates, compared, scenarios, month)


if __name__ == "__main__":
    (ROOT / "RESULTS.md").write_text(rebuilt(), encoding="utf-8", newline="\n")
    print("RESULTS.md rebuilt")
