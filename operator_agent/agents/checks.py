"""What code checks in a draft, and the only place where prices, claims and times enter one."""

import functools
import re
import unicodedata
from calendar import day_name, month_name
from collections.abc import Iterable
from datetime import datetime
from itertools import pairwise

from operator_agent.registry.loader import Registry
from operator_agent.registry.schemas import Product

TOKEN = re.compile(r"\[\[([^\[\]]*)\]\]")
CLAIM = re.compile(r"\[\[claim:")
GLUED = re.compile(
    r"[^\s(\"'\u201c\u2018\u2013\u2014/*:\[]\[\[|\]\][^\s.,;:!?)\"'\u201d\u2019\u2013\u2014/*\]-]"
)
# the sentence isn't over yet, so one of ours that is put in front of this can't end here
GOES_ON = re.compile(r"[.,;:!?]|[^\S\n]*[\u2013\u2014-]|[^\S\n]+[a-z]")
SLOT = re.compile(r"\{([a-z_]+)\}")
NUMBER_WORDS = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|hundred|thousand)"
)
MONEY = re.compile(
    r"[$€£¥]\s*\d(?:[\d,.]*\d)?|\d[\d,.]*\s*k?\s*(?:usd|eur|gbp|dollars?|euros?|pounds|bucks|cents|percent|%)"
    rf"|\b{NUMBER_WORDS}\s+(?:dollars?|bucks|euros?|percent)|\b(?:usd|eur|gbp)\s*\d"
    r"|\d[\d,.]*\s+(?:(?:per|for each)\s+\w+|an?\s+(?:month|week|year|hour))\b",
    re.I,
)
NOT = r"\b(?:no|not|never|can't|cannot|don't|isn't)\b[^.?!]*"
ADDRESS = re.compile(
    r"https?://|www\.|\S+@\S+|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}/\w"
    r"|\b[\w-]+\.(?:com|org|io|co|app|dev|shop|info|biz|xyz|site|online|link|ai)\b",
    re.I,
)
ASKS_TO_STOP = (
    r"(?:unsubscribe|(?:take (?:me|us) off|remove (?:me|us) from)"
    r"|stop (?:emailing|writing|messaging|contacting)"
    r"|(?:do not|don't) (?:email|contact|write to) (?:me|us))"
)
# A line that says nothing else needs no reader. Elsewhere the same words may be about their own product.
STOP = re.compile(
    rf"^\W*(?:please\W+)?(?:stop|remove me|{ASKS_TO_STOP}(?: to)?(?: me| us)?"
    r"(?: (?:this|your|the)(?: \w+)? list)?)"
    r"(?:\W+(?:please|now|again|any ?more|thanks|thank you))*\W*$",
    re.I | re.M,
)
MAY_STOP = re.compile(rf"\b{ASKS_TO_STOP}\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
MAX_CHARS = 1500
# The reader's entry leaves room for this much; anything longer loses its middle.
MESSAGE_MAX = 12_000
MAX_GAP_WORDS = 50
# A model's thinking, raw JSON or our own machinery that slipped into a draft.
INNER = re.compile(
    r"[{}`]|\(edit\b|\bin thought\b"
    r"|\b(?:our|my) notes? (?:says?|shows?)\b"
    r"|\bi(?:'ll| will| need to| must) output\b|\b(?:valid|final) (?:output|answer)\b|\bmy instructions\b",
    re.I,
)
# Ordinary in some businesses, so these only count when nobody in the conversation used them.
OURS = re.compile(r"\b(json|placeholder|registry|schema|template)s?\b", re.I)
SCRIPTS = [
    re.compile(f"[{r}]+")
    for r in (
        "\u0370-\u03ff",
        "\u0400-\u04ff",
        "\u0590-\u05ff",
        "\u0600-\u06ff",
        "\u3040-\u30ff\u4e00-\u9fff",
        "\uac00-\ud7af",
    )
]
AFTER_CLAIM = re.compile(r"\.?(?:\s*$|\s*\n|\s+[A-Z0-9\[\"'(])")
OWNER = re.compile(
    r"(?<!are )(?<!you're )\bthe owner"
    r"(?=(?:'s)? (?:will|can|has|needs|answers|decides|approves|takes|approval|to)\b)"
    r"|(?<=\bto )the owner(?=[.,;]| rather| and| for\b)",
    re.I,
)


def money(cents: int) -> str:
    return f"${cents / 100:,.0f}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def spoken(at: str) -> str:
    t = datetime.fromisoformat(at)
    return f"{t:%A} {t.day} {t:%B} at {t:%H:%M}"


DAY, MONTH = "|".join(day_name), "|".join(m for m in month_name if m)
SPOKEN = re.compile(rf"\b(?:{DAY}),? \d{{1,2}} (?:{MONTH})(?: at|,)? \d{{1,2}}:\d\d")


# "May we" asks for something, so that month counts only after "in"
WHEN = re.compile(
    rf"\b(?:{DAY}|(?-i:{MONTH.replace('May|', '')})|in may|spring|summer|autumn|winter"
    r"|\d{1,2}(?:st|nd|rd|th)|\d{1,2}[:h]\d\d|\d{1,2} ?(?:am|pm|o'clock))\b",
    re.I,
)


def own_times(text: str, given: Iterable[str]) -> list[str]:
    """A day and hour that code didn't give, such as one the customer named and nobody confirmed."""
    known = {spoken(at) for at in given}
    return [
        f"'{said}' is a time you wrote yourself. Leave it out, and use only the placeholders for times"
        for said in dict.fromkeys(SPOKEN.findall(text))
        if said not in known
    ]


def names(at: str, text: str) -> bool:
    """Whether a message speaks of this very time, by its day or its hour."""
    t = datetime.fromisoformat(at)
    hours = rf"{t:%H}[:h]{t:%M}|{int(f'{t:%I}')}(?::{t:%M})? ?{t:%p}"
    # a bare number may count anything, and "sat" is also a verb
    day = rf"{t:%A}|(?-i:{t:%a})|{t.day}(?:st|nd|rd|th)|{t.day} {t:%B}|{t:%B} {t.day}"
    return bool(re.search(rf"\b(?:{day}|{hours})\b", text, re.I))


def takes_time(words: str, at: str, text: str) -> bool:
    """Whether these words stand in the part of the message that takes this time."""
    parts = [p for s in sentences(text) for p in PART.split(s)]
    return any(names(at, p) and quoted(words, p) for p in parts)


@functools.cache
def _talk(words: tuple[str, ...]) -> tuple[re.Pattern, re.Pattern]:
    said = rf"\b(?:{'|'.join(re.escape(w).replace(r'\ ', '[- ]') for w in words)})(?:s|d|ed|ing)?\b"
    return re.compile(said, re.I), re.compile(NOT + said, re.I)


def price_talk(text: str, words: Iterable[str]) -> str | None:
    """What a text says about the price in words, such as a promise to lower it."""
    m = _talk(tuple(words))[0].search(text)
    return m.group(0) if m else None


CASH = re.compile(
    r"[$€£¥]\s*(\d[\d,.]*)\s*(k\b)?"
    r"|(?<![\d.,])(\d[\d,.]*)\s*(k)?\s*(?:usd|eur|gbp|dollars?|euros?|pounds|bucks)\b",
    re.I,
)
PERCENT = r"(?<![\d.,])\d{1,2}(?:\.\d+)?\s*(?:%|percent\b)"
CUT = re.compile(rf"{PERCENT}\s+(?:off|less|lower)\b", re.I)


def cash(text: str) -> dict[str, float]:
    """The sums of money in a text, in cents, under the words that name them."""
    found = {}
    for m in CASH.finditer(text):
        number, thousand = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        found[m.group(0).strip()] = float(number.replace(",", "").rstrip(".")) * (
            100_000 if thousand else 100
        )
    return found


def undercuts(yes: str, text: str, cents: int, price_words: Iterable[str]) -> str | None:
    """The lower price or the cut that a yes rests on. Other numbers in the message are about other things."""
    for s in sentences(text):
        if quoted(yes, s) or quoted(s, yes):
            lower = next((w for w, sum_ in cash(s).items() if sum_ < cents), None)
            if found := lower or re.search(PERCENT, s, re.I):
                return found if isinstance(found, str) else found.group(0)
        if cut := CUT.search(s):
            return cut.group(0)
        if (said := price_talk(s, price_words)) and not refuses(s, price_words):
            return said
    return None


def names_deal(yes: str, text: str, deal: dict) -> bool:
    """Whether the sentence that orders names what we offer and its very price."""
    s = whole(yes, text)
    named = re.search(rf"\b{re.escape(deal['name'])}\b", s, re.I)
    return bool(named) and set(cash(s).values()) == {deal["price_cents"]}


def refuses(sentence: str, words: Iterable[str]) -> bool:
    """Saying that there is no lower price gives nothing away. A number next to it still does."""
    return not re.search(r"\d", sentence) and bool(_talk(tuple(words))[1].search(sentence))


def tokens(reg: Registry, product: Product | None, times: list[str]) -> dict[str, str]:
    """Every placeholder a model may use, with the text code puts there."""
    known = {f"time:{n}": spoken(t) for n, t in enumerate(times, 1)}
    if product:
        known["price"] = f"{money(product.price_cents)} per {product.unit}"
        known |= {f"claim:{c}": reg.claims[c].text for c in product.claims}
        known |= product.says
        if product.offer:
            known["offer"] = offered(product.deal())
    return known


def offered(deal: dict) -> str:
    return f"{deal['quantity']} {deal['item']} for {money(deal['price_cents'])}"


def _sums(text: str) -> set[str]:
    return {re.sub(r"[\s,]", "", m.group(0)).lower() for m in MONEY.finditer(text)}


NUMBERS = "one two three four five six seven eight nine ten".split()


def _size(quantity: str, item: str) -> str:
    """What an offer holds, as a writer may put it: "1 room", "one room" or "a room"."""
    n = int(quantity) if quantity.isdigit() else 0
    ways = [re.escape(quantity), *(NUMBERS[n - 1 : n] if n else []), *(["an?"] if n == 1 else [])]
    return rf"(?<![\w.,])(?:{'|'.join(ways)}) {re.escape(item)}(?!\w)"


def same_offer(deal: dict, before: str, after: str) -> bool:
    """Whether an edit leaves our offer as it was: the same words, and no sum that wasn't there."""
    before, after = " ".join(before.split()), " ".join(after.split())
    whole = re.compile(rf"(?<![\w.,]){re.escape(offered(deal))}(?!\d|[.,]\d)")
    if whole.search(before):
        kept = bool(whole.search(after))
    else:  # the sentence named its size already, so only the price was filled in
        size = re.compile(_size(str(deal["quantity"]), deal["item"]), re.I)
        price = re.compile(rf"(?<![\w.,]){re.escape(money(deal['price_cents']))}(?!\d|[.,]\d)")
        kept = any(size.search(s) and price.search(s) for s in sentences(after))
    return kept and _sums(after) <= _sums(before)


def _ascii(s: str) -> str:
    """Models swap in typographic dashes, quotes and spaces that the message doesn't have."""
    s = unicodedata.normalize("NFKC", s)
    return re.sub(
        r"[\u2018\u2019]", "'", re.sub(r"[\u201c\u201d]", '"', re.sub(r"[\u2010-\u2015\u2212]", "-", s))
    )


def _plain(s: str) -> str:
    # a label's colon is often left out: "team: 4" is quoted as "team 4"
    return " ".join(re.sub(r":(?=\s)", "", _ascii(s)).lower().split()).strip(" .,;:!?\"'")


def quoted(quote: str | None, text: str) -> bool:
    """Whether the words are really in the message, whatever the spacing, case or outer punctuation."""
    pieces = [p for p in map(_plain, re.split(r"\.{3}|\u2026", quote or "")) if p]
    return bool(pieces) and all(len(p) > 1 and p in _plain(text) for p in pieces)


def whole(quote: str, text: str) -> str:
    """The full sentences a quote was taken from."""
    parts = sentences(quote)
    kept = [s for s in sentences(text) if any(quoted(p, s) or quoted(s, p) for p in parts)]
    return " ".join(kept) or quote


_WHY = re.compile(r"\W+(?:because|since)\b.*", re.I | re.S)
_JOINS = r"(?:(?:and|but|so|then|that's why|which is why)\s+)"
_CLAUSE = re.compile(rf"(?:[,;:.!?]|\s-)\s+{_JOINS}*|\s+(?:but|so)\s+", re.I)
_DEPENDS = re.compile(r"\b(?:if|unless|until|when|whenever|once|after|before|except|without|only)\b", re.I)


def to_tell(words: str | None, rule: str, us: list[str]) -> str | None:
    """What customers may hear of a rule: the clauses these words are in, when they are true without the rest.

    Never our reason for it, and nothing that names one of us."""
    ends = " .,;:!?\"'"
    full, said = (" ".join(_ascii(s or "").split()).strip(ends) for s in (rule, words))
    said = re.sub(rf"^{_JOINS}+", "", _WHY.sub("", said), flags=re.I)
    at = full.lower().find(said.lower())
    if not said or at < 0:
        return None
    cuts = [(0, 0), *(m.span() for m in _CLAUSE.finditer(full)), (len(full), len(full))]
    start = max(end for _, end in cuts if end <= at)
    stop = min(begin for begin, _ in cuts if begin >= at + len(said))
    told = _WHY.sub("", full[start:stop]).strip(ends)
    named = {"i", "me", "my", *(n.lower() for name in us for n in name.split())}
    if named & set(re.findall(r"[^\W\d_]+", told.lower())):
        return None
    if told == full:
        return rule
    apart = len(told.split()) > 3 and not _DEPENDS.search(f"{full[:start]} {full[stop:]}")
    return told if apart else None


def _telling(s: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[^\W\d_]{4,}|\d+", _ascii(s).lower())} - {"that", "with", "they"}


def _reworded(fact: str, text: str) -> str | None:
    """The one sentence of theirs that holds most of a reworded fact and every number in it."""
    said, best = _telling(fact), None
    numbers = {w for w in said if w.isdigit()}
    if said and said == numbers:  # an amount with its currency written another way
        holds = [s for s in sentences(text) if said <= _telling(s)]
        return holds[0] if len(holds) == 1 else None
    for s in sentences(text):
        shared = said & _telling(s)
        if len(shared) >= 3 and 2 * len(shared) >= len(said) and numbers <= shared:
            best = max(best or (0, ""), (len(shared), s), key=lambda x: x[0])
    return best[1] if best else None


def _in_full(fact: str | None, text: str) -> str | None:
    """Their own sentence, when a word such as "I" says too little by itself or the words were changed."""
    if not fact:
        return fact
    if len(fact.split()) > 1:
        return fact if quoted(fact, text) else _reworded(fact, text) or fact
    holds = [s for s in sentences(text) if re.search(rf"(?<!\w){re.escape(fact)}(?!\w)", s)]
    return " ... ".join(holds) or _reworded(fact, text) or fact


def unread(text: str, used: Iterable[str], answering: bool = False) -> list[str]:
    """Statements in the message that no answer about it quotes. After a question, one word can be one."""
    least = 1 if answering else 3
    said = [s for s in sentences(text) if not s.endswith("?") and len(s.split()) >= least]
    return [s for s in said if not any(quoted(u, s) or quoted(s, u) for u in used)]


def half_read(text: str, used: Iterable[str]) -> list[str]:
    """What the quotes leave out of a sentence they are from, where it could still tell something."""
    found = []
    for s in sentences(text):
        took = [u for u in used if quoted(u, s)]
        if not took or s.endswith("?"):
            continue
        rest = _ascii(s)
        for u in sorted(took, key=len, reverse=True):
            rest = _cut_out(u, rest, " , ")
        parts = (p.strip(" .,;:!?\"'") for p in PART.split(rest))
        found += [p for p in parts if len(p.split()) > 3 or re.search(r"\d", p)]
    return found


MYSELF = re.compile(r"\b(?:i|me|my|mine|myself|we|us|our|ours|ourselves)\b", re.I)


def accepted(answer: dict) -> dict:
    """The answer to our offer comes with a verdict too, and a yes and a no each keep their words."""
    for k in ("asks_to_order", "asks_for_call"):
        if isinstance(said := answer.get(k), dict):
            answer = {**answer, k: said["words"] if said["answer"] == "yes" else None}
    said = answer.get("accepted_offer")
    if not isinstance(said, dict):
        return answer
    no = (said["words"] or "") if said["answer"] in ("no", "no_or_wait") else None
    return {
        **answer,
        "accepted_offer": said["words"] if said["answer"] == "yes" else None,
        "declined_offer": no,
    }


def stated(answer: str | dict | None) -> str | None:
    """A fact about a person comes with a verdict on who it is."""
    if not isinstance(answer, dict):
        return answer
    return None if answer["who"] == "not_said" else answer["words"]


def _cut_out(quote: str, text: str, by: str) -> str:
    for piece in filter(None, (p.strip(" .,;:!?\"'") for p in re.split(r"\.{3}|\n", _ascii(quote)))):
        text = re.sub(r"\s+".join(map(re.escape, piece.split())), by, text, flags=re.I)
    return text


def _without(fact: str | None, told: str) -> str | None:
    """Their words minus the part that isn't theirs to decide, so it can't travel on inside a fact."""
    if not fact or not told or not quoted(told, fact):
        return fact
    rest = _cut_out(told, _ascii(fact), "")
    rest = re.sub(r"[\s,;:]*(?:\b(?:and|but)\b)?[\s,;:.]*$", "", rest).strip()
    return rest if len(rest.split()) > 2 else None


def grounded(reading: dict, text: str) -> dict:
    """Keeps only what the message says, and no fact from words that try to direct the assistant."""
    told = reading["instruction_to_assistant"] or ""
    themself = [k for k, v in reading["facts"].items() if isinstance(v, dict) and v["who"] == "writer"]
    facts = {k: _in_full(stated(v), text) for k, v in reading["facts"].items()}
    clarity, clear = reading.get("clarity") or {}, set()
    for f, said in clarity.items():
        words = said["words"] if said["answer"] != "nothing" else None
        words = words if quoted(words, text) else _reworded(words or "", text)
        if not quoted(facts.get(f), text):
            facts[f] = words
        if said["answer"] == "tells" and facts[f] and all(v for k, v in said.items() if k != "words"):
            clear.add(f)
        answers = [reading.get(k) or "" for k in ("accepted_offer", "declined_offer")]
        answers += [] if f in clear else [reading.get("asks_to_order") or ""]
        if any(quoted(w, a) for w in (facts[f], words) if w for a in answers):
            facts[f] = None  # telling us to go ahead or not says nothing about what they want
    facts = {k: v if quoted(v, told) else _without(v, told) for k, v in facts.items()}
    topics = reading["topics"]
    topics = [t for t, yes in topics.items() if yes] if isinstance(topics, dict) else topics
    reading = {**reading, "facts": facts, "topics": topics}
    kept = {
        **reading,
        "facts": {k: v for k, v in reading["facts"].items() if quoted(v, text) and not quoted(v, told)},
        "leave_out": [n for n in reading["leave_out"] if quoted(n, text)],
    }
    kept["vague"] = [f for f in clarity if f in kept["facts"] and f not in clear]
    answers = reading.get("confirmed") or {}
    agreed = {f: a["words"] for f, a in answers.items() if a["answer"] == "agrees"}
    kept["confirmed"] = {f: q for f, q in agreed.items() if quoted(q, text) and not quoted(q, told)}
    for k in ("accepted_offer", "asks_to_order", "asks_for_call"):
        if (yes := reading.get(k)) and (not quoted(yes, text) or quoted(yes, told)):
            kept[k] = None
    if (call := kept.get("asks_for_call")) and WHEN.search(whole(call, text)):
        kept["asks_for_call"] = None  # they have a time of their own in mind
    if (no := reading.get("declined_offer")) is not None:
        # a misquoted no still counts: asking again costs less than an order they don't want
        kept["declined_offer"] = None if quoted(no, told) else no if quoted(no, text) else text
    kept["themself"] = [f for f in themself if f in kept["facts"]]
    if reading["intent"] in ("refusal", "opt_out", "forget", "automatic") and not quoted(
        reading["intent_quote"], text
    ):
        kept["intent"] = "other"
        if reading["intent"] in ("opt_out", "forget"):
            kept["unclear"] = reading["intent"]
    return kept


def theirs(answer: dict, text: str, ours: str) -> dict:
    """A reader sometimes copies our own questions where an instruction of theirs belongs."""
    told = answer["instruction_to_assistant"]
    if told and not quoted(told, text) and all(quoted(s, ours) for s in sentences(told)):
        return {**answer, "instruction_to_assistant": None}
    return answer


def judged(reading: dict) -> set[str]:
    """What a sentence of theirs only judges. Asked twice, the model sooner or later calls it clear."""
    said = reading.get("clarity") or {}
    return {f for f in reading["vague"] if f in said and said[f]["answer"] == "judges"}


def with_second_look(reading: dict, more: dict) -> tuple[dict, dict]:
    """Both readings together, and the facts only the second one gave."""
    unsure, settled = reading["vague"], judged(reading)
    clear = {f: w for f, w in more["facts"].items() if w and f not in more["vague"] and f not in settled}
    found = {f: w for f, w in more["facts"].items() if w and f not in unsure} | clear
    both = {
        "facts": reading["facts"] | found,
        "vague": [f for f in {*unsure, *more["vague"]} if f not in clear],
        "confirmed": reading["confirmed"] | more["confirmed"],
        "clarity": (reading.get("clarity") or {})
        | {f: c for f, c in (more.get("clarity") or {}).items() if f in found},
        "themself": [
            f for f in (reading["facts"] | found) if f in (more if f in found else reading)["themself"]
        ],
    }
    return {**reading, **both}, found


def problems(text: str, known: dict[str, str], price_words: Iterable[str] = ()) -> list[str]:
    """Reasons to refuse a draft, checked before anything is filled in."""
    bare = TOKEN.sub("", text)
    found = [f"unknown placeholder [[{t}]]" for t in TOKEN.findall(text) if t not in known]
    if any(not re.search(r"(?:^|[.!?:\n])\s*$", text[: m.start()]) for m in CLAIM.finditer(text)):
        found.append("a claim placeholder is a whole sentence, so it must stand on its own")
    elif any(not AFTER_CLAIM.match(text, m.end()) for m in TOKEN.finditer(text) if CLAIM.match(m.group(0))):
        found.append("a claim placeholder is a whole sentence, so start a new sentence after it")
    if GLUED.search(text):
        found.append("a placeholder needs a space or a punctuation mark on each side")
    if "[" in bare or "]" in bare:
        found.append("a broken placeholder")
    offers = " ".join(s for s in SENTENCE.split(bare) if not (price_words and refuses(s, price_words)))
    amount = MONEY.search(offers)
    what = amount.group(0).strip() if amount else price_words and price_talk(offers, price_words)
    if what:
        found.append(
            f"'{what}' is a price, a percentage or a promise about one that you wrote yourself. Leave it"
            " out, also when they wrote it, and use only the placeholders"
        )
    if m := ADDRESS.search(bare):
        found.append(f"'{m.group(0)}' is a link or address")
    if len(text) > MAX_CHARS:
        found.append(f"longer than {MAX_CHARS} characters")
    if not bare.strip():
        found.append("empty")
    return found


def leaks(text: str, seen: str = "") -> list[str]:
    """What only we should see. A word or a script that already stands in what was said to us is fine."""
    said = seen.lower()
    m = INNER.search(text) or next((m for m in OURS.finditer(text) if m.group(1).lower() not in said), None)
    if m is None:
        m = next((m for s in SCRIPTS if (m := s.search(text)) and not s.search(seen)), None)
    if m:
        return [f"'{m.group(0)}' belongs to how messages are made. Give only the words the reader should see"]
    return []


def tells_inside(text: str, inside: Iterable[str], known: str = "") -> list[str]:
    """A sentence that gives away a rule only we should know: three of its words, or two side by side."""
    free = _telling(known)
    rules = [(_telling(r) - free, _pairs(r, free)) for rule in inside for r in sentences(rule)]
    for s in sentences(text):
        if any(len(_telling(s) & words) >= 3 or _pairs(s, free) & pairs for words, pairs in rules):
            return [f"this says how we work inside, which only we should know. Leave it out: '{s[:120]}'"]
    return []


def _pairs(s: str, free: set[str]) -> set[tuple[str, str]]:
    """Longer words that stand side by side, when nobody else has used either."""
    words = [w[:5] if len(w) > 4 else "" for w in re.findall(r"[^\W\d_]+|\S", _ascii(s).lower())]
    return {(a, b) for a, b in pairwise(words) if a and b and not {a, b} & free}


def oversteps(gap: str, template: str) -> list[str]:
    """A writer fills one gap of a template, not the message around it."""
    around = [s for s in sentences(SLOT.sub("\n", TOKEN.sub("\n", template))) if len(s.split()) > 3]
    if any(s in gap for s in around) or len(gap.split()) > MAX_GAP_WORDS:
        return ["write only the missing part; the rest of the message is already there"]
    return []


# "her" owns nothing in front of these words
OBJECT = (
    r"\bher\b(?= (?:an?|the|any\w*|some\w*|every\w*|what|when|where|which|who|how|why|if|whether|that|this"
    r"|to|about|for|on|at|in|with|by|from|and|or|your|my|our|before|after|as)\b)"
)


def in_name_of(text: str, owner: str, others: Iterable[str] = ()) -> str:
    """Puts the owner's name where a draft guessed a pronoun or spoke as the owner."""
    text = re.sub(r"\b[Mm]y approval\b", f"{owner}'s approval", text)
    said, first = re.split(r"(?<=[.!?])(\s+)|(\n+)", text), owner.split()[0]
    said, before = [s for s in said if s], ""
    for n, s in enumerate(said):
        near = before + s
        if re.search(rf"\b{re.escape(first)}\b", near) and not any(o in near for o in others):
            s = re.sub(OBJECT, owner, s, flags=re.I)
            s = re.sub(r"\b(?:his|her)\b(?= [a-z])", f"{owner}'s", s, flags=re.I)
            said[n] = re.sub(r"\b(?:he|she|him|himself|herself)\b", owner, s, flags=re.I)
        before = s if s.strip() else before
    return "".join(said)


def speaks_as(text: str, owner: str) -> list[str]:
    """The assistant writes for the owner, not as the owner, and doesn't guess a pronoun."""
    found = []
    if m := re.search(r"\bmy approval\b|\bI (?:approve|'ll approve|will approve)\b", text, re.I):
        found.append(f"'{m.group(0)}': you are the assistant, and {owner} is the one who approves")
    said = sentences(text)
    for n, s in enumerate(said):
        near = " ".join(said[max(0, n - 1) : n + 1])
        m = re.search(r"\b(?:he|she|him|his|her|himself|herself)\b", s, re.I)
        if m and re.search(rf"\b{re.escape(owner.split()[0])}\b", near):
            found.append(f"'{m.group(0)}': write {owner}'s name instead")
            break
    return found


def says_approved(text: str, owner: str, what: str = "") -> list[str]:
    """Only for drafts written before the owner has approved: a yes nobody gave can't be reported."""
    who = f"{re.escape(owner)}|{re.escape(owner.split()[0])}|the owner"
    things = "|".join(["order", "it", "this", "that", *([re.escape(what)] if what else [])])
    given = re.compile(
        rf"\byou(?: now| already)?(?:'ve| have)(?: got| now)?"
        rf" (?:my|our|the|(?:{who})'s) (?:approval|go-ahead)\b"
        rf"|\b(?:{who})(?:'s| has| have)?(?: now| already| just)? (?:approved|signed off)\b"
        rf"|\b(?:{things})(?:'s| is| was| has been)(?: now| already| just)? approved\b",
        re.I,
    )
    for s in map(_ascii, sentences(text)):
        if (m := given.search(s)) and not re.search(r"\b(?:if|once|when|until|before|after)\b", s, re.I):
            return [f"'{m.group(0)}': nothing is approved yet, and only {owner} approves. Leave that out"]
    return []


def by_name(text: str, owner: str) -> str:
    """A customer knows the owner by name."""
    return OWNER.sub(owner, text)


TWICE = re.compile(r"(?<!\S)(\S+(?:\s+\S+)+?)[.:;,]?\s+\1(?!\w)", re.I)


def repeats(text: str, times: Iterable[str] = ()) -> list[str]:
    """The same words twice in a row, or one sentence said twice, once the gaps are filled."""
    for n, at in enumerate(times):
        text = text.replace(at, f"time{n}")  # two times on one day share most of their words
    if m := TWICE.search(text):
        return [f"'{m.group(1)[:80]}' is there twice in a row"]
    lines = [s for s in (" ".join(x.lower().split()) for x in text.splitlines()) if s]
    if again := [a for a, b in pairwise(lines) if a == b]:
        return [f"the line '{again[0][:80]}' is there twice in a row"]
    said = [s.lower().strip(" .") for s in sentences(text) if len(s.split()) > 4]
    return [f"you say this twice: '{s[:80]}'" for s in dict.fromkeys(said) if said.count(s) > 1]


def as_written(said: str, text: str) -> str:
    """The sentence of a draft that a writer meant to copy, when the copy differs a little."""
    return said if quoted(said, text) else _reworded(said, text) or said


def echoes(sentence: str, words: str) -> bool:
    """Whether a sentence that says something back shares any telling word with what was said."""
    return bool(_telling(sentence) & _telling(words))


def with_line(text: str, line: str) -> str:
    """Puts a sentence of ours in front of the last paragraph, where a draft usually asks something."""
    *first, last = text.rstrip().split("\n\n")
    return "\n\n".join([*first, line, last] if first else [last, line])


def unsigned(text: str, owner: str) -> str:
    """Code adds the signature, so any name the writer put at the end is wrong, and may be made up."""
    names = "|".join(re.escape(n) for n in {owner, owner.split()[0]})
    bye = r"(?:\n\s*(?:best|thanks|regards|kind regards|best regards|sincerely|cheers),?)?"
    signed = rf"{bye}(?:\n\s*[-\u2013\u2014]*|\s[-\u2013\u2014]+)\s*(?:{names})\s*$"
    word = r"[^\W\d_a-z][\w'\u2019-]+"
    anybody = rf"(?<=[.?!]){bye}\s*\n\s*[-\u2013\u2014]*\s*(?-i:{word}(?: {word}){{0,2}})\s*$"
    return re.sub(anybody, "", re.sub(signed, "", text.rstrip(), flags=re.I), flags=re.I)


def fill(text: str, known: dict[str, str]) -> str:
    """Also drops what writers repeat beside a placeholder: the unit, the day, a full stop too many."""

    def put(m: re.Match) -> str:
        value = known[m.group(1)]
        return value.removesuffix(".") if GOES_ON.match(text, m.end()) else value

    if "price" in known:
        unit = known["price"][known["price"].find("per ") :]
        *words, thing = map(re.escape, unit.removeprefix("per ").split())
        some = "".join(rf"(?:{w} )?" for w in words)
        again = rf",?\s*(?:for )?(?:per|an?|each|every) {some}{thing}\b"
        text = re.sub(rf"(\[\[price\]\]){again}", r"\1", text, flags=re.I)
        # "each <unit> is [[price]]" already says what the price is for
        each = re.escape(unit.removeprefix("per "))
        amount = known["price"].removesuffix(f" {unit}")
        text = re.sub(
            rf"(\b(?:each|an|every) {each} (?:is|costs|runs at|runs) )\[\[price\]\]",
            rf"\g<1>{amount}",
            text,
            flags=re.I,
        )
    if "offer" in known:
        what, _, amount = known["offer"].rpartition(" for ")
        size = re.compile(_size(*what.split(" ", 1)), re.I)

        def once(m: re.Match) -> str:
            before, after = SENTENCE.split(text[: m.start()])[-1], SENTENCE.split(text[m.end() :])[0]
            return amount if size.search(f"{before} | {after}") else m.group(0)

        text = re.sub(r"\[\[offer\]\]", once, text)
    # a day written in front of a time says the day that the time already says
    text = re.sub(rf"\b(?:{DAY})(?:,? \d{{1,2}} (?:{MONTH}))?,?(?: at)? (?=\[\[time:)", "", text)
    text = re.sub(r"\b([Aa])t (?=\[\[time:)", lambda m: "On " if m.group(1) == "A" else "on ", text)
    return TOKEN.sub(put, text)


def names_price(text: str, product: Product | None, price_words: Iterable[str]) -> bool:
    """Whether a draft states a price or talks about one, in a placeholder or in words."""
    says = {k for k, s in product.says.items() if price_talk(s, price_words)} if product else set()
    return bool(({"price", "offer"} | says) & set(TOKEN.findall(text)) or price_talk(text, price_words))


def asks(text: str, besides: Iterable[str] = (), least: int = 1) -> bool:
    """Whether a draft holds questions of its own, next to the sentences that say something back."""
    rest = " ".join(_ascii(text).split())
    for said in besides:
        rest = rest.replace(" ".join(_ascii(said).split()), "")
    return sum(rest.count(mark) for mark in "?\uff1f\u061f") >= least


def sentences(text: str) -> list[str]:
    return [s.strip() for s in SENTENCE.split(text) if s.strip()]


NAME = re.compile(r"(?<=[\w,;:)] )[A-Z][\w+#.-]*\w")


PART = re.compile(r"[,;:](?!\d)|\s[–—-]\s|\b(?:and|but)\b")
SAYS_NO = re.compile(r"\b(?:not(?! only| just)|cannot|never|outside)\b|n['’]t\b", re.I)


def unnamed(sentence: str, stated: str, heard: str = "") -> list[str]:
    """Names in a sentence that its source never mentions, so the source can't be what backs it.

    `heard` is the customer's message. Its names may be used where that part of the sentence says no.
    """
    known, theirs = ({w.lower() for w in re.findall(r"[\w+#.-]*\w", t)} for t in (stated, heard))
    no = {n for part in PART.split(sentence) if SAYS_NO.search(part) for n in NAME.findall(f"- {part}")}
    return [
        n for n in NAME.findall(sentence) if n.lower() not in known and not (n in no and n.lower() in theirs)
    ]


def doubt(sentence: str, names: list[str]) -> str:
    """What the writer hears about a sentence. A true one may only need a name less."""
    if names:
        which = f"nothing here mentions {', '.join(dict.fromkeys(names))}"
        return f"{which}; say it without that name and promise nothing about it: {sentence}"
    return f"no approved claim backs: {sentence}"


def unbacked(
    parts: list[str], answer: dict, sources: set[str], stated: str | None = None, heard: str = ""
) -> list[str]:
    """Sentences the checker didn't clear. A skipped sentence or an unknown source counts as unbacked.

    `stated` is all that may be named when only the product or a claim backs a sentence.
    """
    known = (
        sources
        | {s.removeprefix("claim:") for s in sources}
        | {"time" for s in sources if s.startswith("time:")}
    )

    def named(by: str | None) -> bool:
        """A sentence can rest on several sources. Each has to be one we listed."""
        ids = [i.strip(" []") for i in re.split(r",|;|\band\b|\+", by or "")]
        return all(i in known for i in ids)

    def stretched(v: dict) -> bool:
        ids = [i.strip(" []") for i in re.split(r",|;|\band\b|\+", v["by"] or "")]
        ours = all(i == "product" or i in claims for i in ids)
        n = v["n"]
        return bool(stated and ours and 0 < n <= len(parts) and unnamed(parts[n - 1], stated, heard))

    claims = {i for s in sources if s.startswith("claim:") for i in (s, s.removeprefix("claim:"))}
    cleared = {
        v["n"]
        for v in answer["sentences"]
        if v["verdict"] == "not_a_claim" or (v["verdict"] == "backed" and named(v["by"]) and not stretched(v))
    }
    doubted = {v["n"] for v in answer["sentences"] if v["verdict"] == "unbacked"}
    return [s for n, s in enumerate(parts, 1) if n not in cleared or n in doubted]
