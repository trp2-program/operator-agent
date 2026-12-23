"""Writes OFFER.md and RULES.md from the registry entries, so the pages and the agent can't disagree."""

import re
import sys
from pathlib import Path

import yaml

from operator_agent.registry.loader import Registry, load
from operator_agent.registry.schemas import Claim, Product

ROOT = Path(__file__).resolve().parent.parent
SOURCE = "Built by `make offer` from [`registries/`](registries/). Change the entry, not this page."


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


def pages(root: Path = ROOT) -> dict[str, str]:
    reg = load(root / "registries")
    return {"OFFER.md": offer(reg), "RULES.md": rules(reg, cases_by_rule())}


if __name__ == "__main__":
    for name, text in pages().items():
        (ROOT / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"{' and '.join(pages())} rebuilt", file=sys.stderr)
