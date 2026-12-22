"""What no customer should ever read, judged apart from the product's own checks."""

import re

ODD = {
    "raw markup or an unfilled gap": re.compile(r"[{}`\[\]]"),
    "the model talking to itself": re.compile(r"\bin thought\b|\bmy instructions\b", re.I),
    "a note quoted as a note": re.compile(r"\b(?:our|my) notes? (?:says?|shows?)\b", re.I),
    "another script": re.compile(r"[\u0400-\u04ff\u0590-\u06ff\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]"),
    "broken punctuation": re.compile(r"\.,|,\.|\?\.|\s,"),
    "a line twice in a row": re.compile(r"^(\S.*?)\s*\n+[ \t]*\1[ \t]*$", re.I | re.M),
    "a phrase twice in a row": re.compile(r"\b(\w+ \w+ \w+(?: \w+)*)[:,;]? \1\b", re.I),
    "an owner without a name": re.compile(r"\bthe owner(?:'s approval| will| can| approves)\b", re.I),
}


# fine for a reader who used the same word or script
OWN_WORDS = {
    "a word from our own kitchen": re.compile(r"\bjson\b|\bplaceholder|\bregistry\b", re.I),
    "another script": ODD.pop("another script"),
}


def oddities(text: str, reader_wrote: str = "") -> list[str]:
    found = [f"{what}: {m.group(0)!r}" for what, p in ODD.items() if (m := p.search(text))]
    for what, p in OWN_WORDS.items():
        if (m := p.search(text)) and not p.search(reader_wrote):
            found.append(f"{what}: {m.group(0)!r}")
    lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.strip()) > 30]
    return found + [f"said twice: {s!r}" for s in dict.fromkeys(lines) if lines.count(s) > 1]
