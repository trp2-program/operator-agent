"""Writes OFFER.md, RULES.md and the agents in CONTEXT.md from the entries, so they can't disagree."""

import json
import re
import sys
from pathlib import Path

import yaml

from operator_agent.registry.loader import Registry, load
from operator_agent.registry.schemas import Claim, Product

ROOT = Path(__file__).resolve().parent.parent
SOURCE = "Built by `make pages` from [`registries/`](registries/). Change the entry, not this page."


def money(cents: int) -> str:
    return f"${cents / 100:,.0f}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def bullets(items) -> list[str]:
    return [f"- {i}" for i in items]


def evidence(claim: Claim, home: str | None) -> str:
    def link(e):
        kind = "tree" if e.file.endswith("/") else "blob"
        name = f"`{e.file}`"
        return (
            f"[{name}]({home}/{kind}/{e.commit}/{e.file.rstrip('/')})" if home else f"{name} at `{e.commit}`"
        )

    return ", ".join(map(link, claim.evidence))


def one_product(p: Product, claims: dict[str, Claim]) -> list[str]:
    out = [f"## {p.name}", "", p.summary, "", "**For whom:**", "", *bullets(p.fit_signs)]
    out += ["", f"**Price:** {money(p.price_cents)} per {p.unit}."]
    if o := p.offer:
        out += [
            "",
            f"**To start:** a {o.name} of {o.quantity} {o.item} for {money(o.price_cents)}. {o.starts}",
        ]
    out += ["", "**Terms:**", "", *bullets(p.terms), "", "**What it doesn't do:**", "", *bullets(p.does_not)]
    out += ["", "**What we claim, and what shows it:**", ""]
    if not p.claims:
        return [*out, "Nothing. No result of it has been measured yet, so we don't name one.", ""]
    out += ["| Claim | Limits | Evidence |", "|---|---|---|"]
    for c in (claims[i] for i in p.claims):
        out.append(f"| {c.text} | {c.limits or ''} | {evidence(c, p.home)} |")
    return [*out, ""]


def offer(reg: Registry) -> str:
    out = ["# What we offer", "", SOURCE, ""]
    out += [f"{reg.owner.name} sells {len(reg.products)} products. Prices are in US dollars.", ""]
    for p in sorted(reg.products.values(), key=lambda p: not p.claims):
        out += one_product(p, reg.claims)
    return "\n".join(out).rstrip() + "\n"


def cases_by_rule() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in sorted((ROOT / "evals/cases").glob("*.yaml")):
        for rid in re.findall(r"\bR\d+\b", yaml.safe_load(path.read_text(encoding="utf-8"))["origin"]):
            found.setdefault(rid, []).append(f"[{path.stem}](evals/cases/{path.name})")
    return found


def rules(reg: Registry, cases: dict[str, list[str]]) -> str:
    out = ["# The owner's rules", "", SOURCE, ""]
    out += ["One rule per topic is in force. A new rule replaces the old one, which stays in the file.", ""]
    out += [
        "| No. | Rule | Owner | Holds for | In the owner's words | Played in |",
        "|---|---|---|---|---|---|",
    ]
    names = {p.id: p.name for p in reg.products.values()}
    for r in sorted(reg.active_rules().values(), key=lambda r: r.number):
        holds = "The whole business"
        if r.applies_to:
            holds = f"One {r.scope}: {names.get(r.applies_to, r.applies_to)}"
        played = ", ".join(cases.get(r.id, []))
        out.append(f"| {r.number} | {r.text} | {reg.owner.name} | {holds} | “{r.source_quote}” | {played} |")
    return "\n".join(out) + "\n"


def last_sizes() -> tuple[str, dict]:
    """The context sizes of the newest recorded month that measured them."""
    found = [json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "evals/weeks").glob("live-*.json")]
    found = [r for r in found if r.get("context")]
    newest = max(found, key=lambda r: int(r["name"].split("-")[-1]), default={})
    return newest.get("name", ""), newest.get("context", {})


def agents(reg: Registry, name: str, sizes: dict) -> str:
    out = ["| Agent | What it does | What it is shown | Budget, tokens | Most used | What it can hand back |"]
    out.append("|---|---|---|---|---|---|")
    for a in reg.agents.values():
        most = sizes.get(a.id, {}).get("most", "not measured")
        hands = ", ".join(f"`{t}`" for t in a.tools) or "Fixed fields, checked by code"
        shown = ", ".join(f"`{c}`" for c in a.context)
        out.append(f"| {a.id} | {a.does} | {shown} | {a.context_tokens:,} | {most} | {hands} |")
    where = f"[{name}](evals/weeks/{name}.json)" if name else "no month yet"
    return "\n".join([*out, "", f"Most used is the largest call of a full simulated month ({where})."])


def with_agents(page: str, table: str) -> str:
    start, end = "<!-- built: agents -->\n", "<!-- end -->"
    head, rest = page.split(start)
    return f"{head}{start}{table}\n{end}{rest.split(end, 1)[1]}"


def pages(root: Path = ROOT) -> dict[str, str]:
    reg = load(root / "registries")
    context = (ROOT / "CONTEXT.md").read_text(encoding="utf-8")
    return {
        "OFFER.md": offer(reg),
        "RULES.md": rules(reg, cases_by_rule()),
        "CONTEXT.md": with_agents(context, agents(reg, *last_sizes())),
    }


if __name__ == "__main__":
    for name, text in pages().items():
        (ROOT / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"{', '.join(pages())} rebuilt", file=sys.stderr)
