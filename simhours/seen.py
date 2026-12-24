"""Keeps the shape of what Sim Hours sends, without anything that could open something."""

import json
import re
from pathlib import Path

HIDDEN = re.compile(r"token|authorization|secret|password|credential|api_?key|cookie", re.I)
BEARER = re.compile(r"\bBearer\s+\S+|\bsw[a-z]+\.v\d\.\S+|\beyJ[\w-]+\.[\w.-]+", re.I)


def hide(value, name: str = ""):
    """Keeps every field name and hides whatever could open something."""
    if isinstance(value, dict):
        # tokens may be grouped by service, so the outer name counts for everything inside
        return {k: hide(v, name if HIDDEN.search(name) else k) for k, v in value.items()}
    if isinstance(value, list):
        return [hide(v, name) for v in value]
    if isinstance(value, str) and HIDDEN.search(name) and not name.endswith("_at"):
        return f"<hidden, {len(value)} characters>"
    return BEARER.sub("<hidden>", value) if isinstance(value, str) else value


def shape(value):
    """Only the fields and what kind of value each holds."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(v) for v in value[:1]]
    return f"<text, {len(value)} characters>" if isinstance(value, str) else type(value).__name__


def keep(folder: Path, name: str, what, *, whole: bool):
    """whole: every call with its values. Else the shape of the first of each kind, so nobody's words stay."""
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^a-z_.]", "", name)[:60]
    file = folder / f"{name}.json"
    if whole:
        file = folder / f"{len(list(folder.glob('*.json'))) + 1:04d}-{name}.json"
    elif file.exists():
        return
    text = json.dumps(hide(what if whole else shape(what)), indent=1, ensure_ascii=False) + "\n"
    file.write_text(text, encoding="utf-8", newline="\n")
