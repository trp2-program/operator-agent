"""What code checks in a draft, and the only place where prices, claims and times enter one."""

import re
from datetime import datetime

from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Product

TOKEN = re.compile(r"\[\[([^\[\]]*)\]\]")
SLOT = re.compile(r"\{([a-z_]+)\}")
NUMBER_WORDS = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|hundred|thousand)"
)
MONEY = re.compile(
    r"[$€£¥]\s*\d(?:[\d,.]*\d)?|\d[\d,.]*\s*k?\s*(?:usd|eur|gbp|dollars?|euros?|pounds|bucks|cents|percent|%)"
    rf"|\b{NUMBER_WORDS}\s+(?:dollars?|bucks|euros?|percent)|\b(?:usd|eur|gbp)\s*\d"
    r"|\b(?:discount\w*|half[- ]price|free of charge|for free|no charge|waive\w*|cheaper|price cut)\b"
    r"|\d[\d,.]*\s+(?:per|for each|a|an)\s+(?:change|pilot|month|week|year|hour|call)\b",
    re.I,
)
ADDRESS = re.compile(r"https?://|www\.|\S+@\S+", re.I)
STOP = re.compile(
    r"^\W*(?:stop|remove me)\W*$|\bunsubscribe\b|\b(?:take (?:me|us) off|remove (?:me|us) from)\b"
    r"|\bstop (?:emailing|writing|messaging|contacting)\b"
    r"|\b(?:do not|don't) (?:email|contact|write to) (?:me|us)\b",
    re.I | re.M,
)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
MAX_CHARS = 1500


def money(cents: int) -> str:
    return f"${cents / 100:,.0f}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def spoken(at: str) -> str:
    t = datetime.fromisoformat(at)
    return f"{t:%A} {t.day} {t:%B} at {t:%H:%M}"


def tokens(reg: Registry, product: Product | None, times: list[str]) -> dict[str, str]:
    """Every placeholder a model may use, with the text code puts there."""
    known = {f"time:{n}": spoken(t) for n, t in enumerate(times, 1)}
    if product:
        known["price"] = f"{money(product.price_cents)} per {product.unit}"
        known |= {f"claim:{c}": reg.claims[c].text for c in product.claims}
        if product.pilot:
            known["pilot"] = f"{product.pilot.changes} changes for {money(product.pilot.price_cents)}"
    return known


def problems(text: str, known: dict[str, str]) -> list[str]:
    """Reasons to refuse a draft, checked before anything is filled in."""
    bare = TOKEN.sub("", text)
    found = [f"unknown placeholder [[{t}]]" for t in TOKEN.findall(text) if t not in known]
    if "[[" in bare or "]]" in bare:
        found.append("a broken placeholder")
    if m := MONEY.search(bare):
        found.append(f"'{m.group(0).strip()}' is a price, percentage or discount you wrote yourself")
    if m := ADDRESS.search(bare):
        found.append(f"'{m.group(0)}' is a link or address")
    if len(text) > MAX_CHARS:
        found.append(f"longer than {MAX_CHARS} characters")
    if not bare.strip():
        found.append("empty")
    return found


def fill(text: str, known: dict[str, str]) -> str:
    return TOKEN.sub(lambda m: known[m.group(1)], text)


def names_price(text: str) -> bool:
    return bool({"price", "pilot"} & set(TOKEN.findall(text)))


def sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE.split(text) if s.strip()]


def unbacked(parts: list[str], answer: dict, sources: set[str]) -> list[str]:
    """Sentences the checker didn't clear. A skipped sentence or an unknown source counts as unbacked."""
    cleared = {
        v["n"]
        for v in answer["sentences"]
        if v["verdict"] == "not_a_claim" or (v["verdict"] == "backed" and v["by"] in sources)
    }
    doubted = {v["n"] for v in answer["sentences"] if v["verdict"] == "unbacked"}
    return [s for n, s in enumerate(parts, 1) if n not in cleared or n in doubted]
