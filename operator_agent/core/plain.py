"""Takes out what a person can't see: control characters, and marks that hide text or turn it around."""

import re
import unicodedata

# joiners that change how some scripts and emoji are written
JOINERS = "\u200c\u200d"
BREAK = re.compile("\r\n|[\r\u2028\u2029]")


def _shown(c: str) -> bool:
    if c in "\n\t" or c in JOINERS:
        return True
    return unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co") and not 0xE0000 <= ord(c) <= 0xE0FFF


def plain(value):
    """The same value with every text in it cleaned."""
    if isinstance(value, str):
        if value.isascii() and value.isprintable():
            return value
        return "".join(c for c in BREAK.sub("\n", value) if _shown(c))
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    return value
