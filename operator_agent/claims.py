"""Whether what we say about a product still holds: a claim counts for the version it was tested on."""

import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Protocol

import yaml

from operator_agent.core.store import Store, digest
from operator_agent.effects.request import notify
from operator_agent.registry.loader import Registry, load, versions_of
from operator_agent.registry.schemas import Claim

ROOT = Path(__file__).resolve().parent.parent
CHECK_TIMEOUT_S = 600
HIDDEN = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.I)


class Unreadable(Exception):
    """The product's files or history can't be read, so nothing can be said about its claims."""


class Source(Protocol):
    def changed(self, repo: str, tested: str, depends: list[str]) -> list[str]:
        """The files under `depends` that differ between the tested commit and the current one."""


class Git:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self._heads: dict[Path, tuple] = {}
        self._seen: dict[tuple, list[str]] = {}

    def folder(self, repo: str) -> Path:
        return (self.root / repo).resolve()

    def git(self, repo: str, *args: str) -> str:
        folder = self.folder(repo)
        try:
            out = subprocess.run(
                ["git", "--literal-pathspecs", "-C", str(folder), *args],
                capture_output=True,
                encoding="utf-8",
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unreadable(f"git doesn't answer in {folder.name}") from e
        if out.returncode:
            raise Unreadable(f"{folder.name}: {out.stderr.strip()[:200]}")
        return out.stdout

    def head(self, repo: str) -> str:
        # git appends to this file whenever the current commit moves, so an unchanged one needs no new look
        moves = self.folder(repo) / ".git" / "logs" / "HEAD"
        stamp = (moves.stat().st_mtime_ns, moves.stat().st_size) if moves.is_file() else None
        if stamp and (known := self._heads.get(moves)) and known[0] == stamp:
            return known[1]
        commit = self.git(repo, "rev-parse", "HEAD").strip()
        self._heads[moves] = (stamp, commit)
        return commit

    def changed(self, repo: str, tested: str, depends: list[str]) -> list[str]:
        key = (repo, self.head(repo), tested, *depends)
        if key not in self._seen:
            for path in depends:
                self.git(repo, "cat-file", "-e", f"{tested}:{path.rstrip('/')}")
            names = self.git(repo, "diff", "--name-only", "--no-renames", tested, key[1], "--", *depends)
            self._seen[key] = names.splitlines()
        return self._seen[key]


def _why_stale(claim: Claim, repo: str | None, source: Source | None) -> str | None:
    if claim.kept_as:
        return None
    if source is None or repo is None:
        return "it was never checked against the current version"
    try:
        changed = source.changed(repo, claim.tested, claim.depends)
    except Unreadable as e:
        return f"it can't be checked: {e}"
    if not changed:
        return None
    more = f" and {len(changed) - 3} more" if len(changed) > 3 else ""
    return f"{', '.join(changed[:3])}{more} changed since {claim.tested}, the version it was tested on"


def current(reg: Registry, source: Source | None) -> Registry:
    """The registry without its stale claims, so no agent, draft or approval can meet one."""
    stale: dict[str, str] = {}
    products = {}
    for p in reg.products.values():
        for c in p.claims:
            if why := _why_stale(reg.claims[c], p.repo, source):
                stale[c] = why
        products[p.id] = p.model_copy(update={"claims": [c for c in p.claims if c not in stale]})
    if not stale:
        return reg
    claims = {i: c for i, c in reg.claims.items() if i not in stale}
    versions = {**reg.versions, "claims": versions_of(claims.values())}
    return replace(reg, products=products, claims=claims, versions=versions, stale=stale)


def loader(root: Path, source: Source | None, **kw) -> Callable[[], Registry]:
    return lambda: current(load(root, **kw), source)


def tell(store: Store, reg: Registry):
    """Records every new result, and tells the owner once about each claim that went stale."""
    before = store.logged("claims.checked")
    result = {"usable": sorted(reg.claims), "stale": reg.stale}
    if not (before or reg.stale) or (before and {k: before[-1][k] for k in result} == result):
        return
    told = {c for b in before for c in b["stale"]}
    with store.tx():
        store.log("claims.checked", result)
        if new := {c: why for c, why in reg.stale.items() if c not in told}:
            each = "; ".join(f"{c}, because {why}" for c, why in new.items())
            text = f"I stopped using these claims: {each}. Run recheck-claim to test one again, "
            text += "or keep it with its version in the sentence."
            notify(store, reg, f"stale claims {digest(new)[:12]}", text)


# testing a claim again
def _block(text: str, claim_id: str) -> tuple[int, int]:
    start = re.search(rf"^( *)- id: {re.escape(claim_id)} *$", text, re.M)
    after = re.compile(rf"^{start[1]}- ", re.M).search(text, start.end())
    return start.start(), after.start() if after else len(text)


def _rewritten(text: str, claim: Claim, commit: str, sentence: str) -> str:
    """Only this claim's own lines change, so the owner's comments and other claims stay as they are."""
    i, j = _block(text, claim.id)
    block = re.sub(r"(\btested: ).*", rf'\g<1>"{commit}"', text[i:j])
    block = re.sub(r"""(\bcommit: )["']?\w+["']?""", rf'\g<1>"{commit}"', block)
    block = re.sub(r"(\bmeasured: ).*", rf'\g<1>"{date.today().isoformat()}"', block)
    if sentence != claim.text:
        line = "text: " + yaml.safe_dump(sentence, width=10_000, allow_unicode=True).removesuffix("...\n")
        block = re.sub(r"\btext: .*\n", lambda _: line, block, count=1)
    return text[:i] + block + text[j:]


def recheck(root: Path, claim_id: str, git: Git, *, accept: bool = False) -> tuple[bool, str]:
    """Runs the claim's own test on the current version. A changed sentence waits for the owner's yes."""
    reg = load(root)
    claim = reg.claims.get(claim_id)
    product = next((p for p in reg.products.values() if claim_id in p.claims), None)
    if claim is None or product is None or product.repo is None:
        return False, f"No live product with files of its own makes the claim {claim_id}."
    if not claim.check:
        return False, "This claim has no test of its own. Test it by hand, or keep it with its version."
    files = [*claim.depends, *(e.file for e in claim.evidence)]
    if git.git(product.repo, "status", "--porcelain", "--", *files).strip():
        return False, "Its files have uncommitted changes, so the result would belong to no version."
    commit = git.head(product.repo)[:7]
    command = [sys.executable if claim.check[0] == "python" else claim.check[0], *claim.check[1:]]
    env = {k: v for k, v in os.environ.items() if not HIDDEN.search(k)} | {"PYTHONIOENCODING": "utf-8"}
    where = git.folder(product.repo)
    ran = subprocess.run(
        command, cwd=where, env=env, capture_output=True, encoding="utf-8", timeout=CHECK_TIMEOUT_S
    )
    lines = ran.stdout.strip().splitlines()
    if ran.returncode or not lines:
        return False, f"Its test failed, so the claim stays as it was: {ran.stderr.strip()[-300:]}"
    sentence = lines[-1].strip()
    if sentence != claim.text and not accept:
        was = f"The result changed.\nBefore: {claim.text}\nNow: {sentence}"
        return False, f"{was}\nTake over the new sentence with --accept."
    path = root / "claims.yaml"
    old = path.read_text(encoding="utf-8")
    path.write_text(_rewritten(old, claim, commit, sentence), encoding="utf-8", newline="\n")
    try:
        after = load(root).claims[claim_id]
        assert (after.text, after.tested) == (sentence, commit)
    except Exception:
        path.write_text(old, encoding="utf-8", newline="\n")
        raise
    return True, f"Usable again, tested on {commit}: {sentence}"
