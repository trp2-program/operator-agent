import json
import subprocess

import pytest

from operator_agent import claims, cli
from operator_agent.registry.loader import RegistryError, load
from tests.test_learning import prompt
from tests.test_path import ScriptedPool, World, folder, read  # noqa: F401

CLAIM = "The last build took 40 seconds."
ENTRY = """# the owner's own note
claims:
  - id: build-time
    text: {text}
    evidence:
      - {{file: times.txt, commit: "{commit}"}}
    tested: "{commit}"
    depends: [src/, times.txt]
    measured: "2026-12-01"
    check: [python, check.py]
  - id: other
    text: It was built in week two.
    kept_as: week two
    evidence:
      - {{file: times.txt, commit: "{commit}"}}
    tested: "{commit}"
    depends: [src/]
    measured: "2026-12-01"
"""


def git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@t.example", "-c", "commit.gpgsign=false"]
    out = subprocess.run(["git", "-C", str(repo), *who, *args], capture_output=True, text=True, check=True)
    return out.stdout.strip()


def commit(repo, **files):
    for name, text in files.items():
        path = repo / name.replace("__", "/")
        path = path.with_suffix(".py") if path.suffix == "" else path
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    return git(repo, "rev-parse", "--short=7", "HEAD")


@pytest.fixture
def product(folder):  # noqa: F811
    """A product with its own history, two claims about it, and the registries that make them."""
    repo = folder / "product"
    (repo / "src").mkdir(parents=True)
    git(folder, "init", "-q", "product")
    (repo / "times.txt").write_text("40", encoding="utf-8")
    says = "print('noise')\nprint(f\"The last build took {open('times.txt').read()} seconds.\")\n"
    first = commit(repo, src__build="a = 1", check=says, README="hello")
    (folder / "registries/claims.yaml").write_text(ENTRY.format(text=CLAIM, commit=first), encoding="utf-8")
    entry = folder / "registries/products/harness-changes.yaml"
    lines = entry.read_text(encoding="utf-8").splitlines()
    lines = [x for x in lines if not x.startswith(("repo:", "claims:"))]
    entry.write_text("\n".join([*lines, "repo: product", "claims: [build-time, other]\n"]), encoding="utf-8")
    return repo


def offered(folder, source=None):  # noqa: F811
    return (
        claims.loader(folder / "registries", source or claims.Git(folder))()
        .products["harness-changes"]
        .claims
    )


@pytest.mark.req("CLAIM-01")
@pytest.mark.parametrize("missing", ["tested", "depends"])
def test_a_claim_without_its_version_or_its_files_is_refused(folder, product, missing):  # noqa: F811
    path = folder / "registries/claims.yaml"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(x for x in lines if f" {missing}:" not in x), encoding="utf-8")
    with pytest.raises(RegistryError, match=missing):
        load(folder / "registries")


def test_an_old_result_kept_as_history_names_its_version(folder, product):  # noqa: F811
    path = folder / "registries/claims.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("in week two", "quickly"), encoding="utf-8")
    with pytest.raises(RegistryError, match="must say 'week two'"):
        load(folder / "registries")


@pytest.mark.req("CLAIM-02")
def test_only_a_change_to_the_claims_own_files_makes_it_stale(folder, product):  # noqa: F811
    source = claims.Git(folder)
    assert offered(folder, source) == ["build-time", "other"]
    commit(product, README="new words")
    assert offered(folder, source) == ["build-time", "other"]
    commit(product, src__build="a = 2")
    assert offered(folder, source) == ["other"]
    commit(product, src__build="a = 1")
    assert offered(folder, source) == ["build-time", "other"], "the same files are the same product"
    commit(product, src__new="b = 1")
    assert offered(folder, source) == ["other"], "a new file counts as well"


@pytest.mark.req("CLAIM-02")
@pytest.mark.parametrize("broken", ["never checked", "no product folder", "a file that never existed"])
def test_a_claim_nobody_can_check_is_stale(folder, product, broken):  # noqa: F811
    source = claims.Git(folder)
    if broken == "never checked":
        reg = claims.current(load(folder / "registries"), None)
        assert reg.products["harness-changes"].claims == ["other"]
        return
    if broken == "no product folder":
        source = claims.Git(folder / "elsewhere")
    else:
        path = folder / "registries/claims.yaml"
        path.write_text(path.read_text(encoding="utf-8").replace("[src/, t", "[scr/, t"), encoding="utf-8")
    assert offered(folder, source) == ["other"]


def at_work(folder, **scripts):  # noqa: F811
    w = World(folder, ScriptedPool(**scripts))
    w.engine.load = claims.loader(folder / "registries", claims.Git(folder))
    return w


@pytest.mark.req("CLAIM-02")
async def test_no_agent_sees_a_stale_claim_and_the_owner_hears_it_once(folder, product):  # noqa: F811
    commit(product, src__build="a = 2")
    draft = {"text": "[[claim:build-time]]"}
    w = at_work(folder, reader=[read()] * 2, conversation=[draft, {"text": "It was a good week."}] * 2)
    await w.hear("How fast is a build?")
    assert CLAIM not in prompt(w.pool) and "[[claim:build-time]]" in w.pool.calls[2][1][1]["content"]
    await w.approve_all()
    await w.hear("And?")
    assert CLAIM not in " ".join(m["text"] for m in w.mail())
    commit(product, src__build="a = 3")
    await w.engine.tick()
    [note] = [t for t in w.told() if "stopped using" in t]
    assert "build-time" in note and "src/build.py changed" in note and "other" not in note.split("Run ")[0]


@pytest.mark.req("CLAIM-03")
@pytest.mark.parametrize("approved", [False, True])
async def test_a_message_that_waits_is_written_again_without_the_claim(folder, product, approved):  # noqa: F811
    drafts = [{"text": "[[claim:build-time]] It costs [[price]]."}, {"text": "It costs [[price]]."}]
    w = at_work(folder, reader=[read(topics=["price"])] * 2, conversation=drafts)
    await w.hear("What does it cost, and how fast is it?")
    [a] = w.store.approvals(open_only=True)
    assert CLAIM in json.loads(w.store.item(a["key"])["payload"])["params"]["text"]
    if approved:
        cli.owner.approve(w.store, w.engine.load(), a["id"])
    commit(product, src__build="a = 2")
    if not approved:
        assert cli.owner.approve(w.store, w.engine.load(), a["id"]) == "void"
    await w.engine.tick()
    assert w.mail() == []
    await w.approve_all()
    [sent] = w.mail()
    assert CLAIM not in sent["text"] and "$150" in sent["text"]


@pytest.mark.req("CLAIM-04")
def test_testing_it_again_makes_it_usable_and_a_new_result_waits_for_the_owner(folder, product):  # noqa: F811
    root, source = folder / "registries", claims.Git(folder)
    second = commit(product, src__build="a = 2")
    assert claims.recheck(root, "build-time", source)[0]
    entry = load(root).claims["build-time"]
    assert (entry.tested, entry.evidence[0].commit, entry.text) == (second, second, CLAIM)
    assert offered(folder, source) == ["build-time", "other"]

    (product / "times.txt").write_text("55", encoding="utf-8")
    usable, why = claims.recheck(root, "build-time", source)
    assert not usable and "committed" in why
    third = commit(product, src__build="a = 3")
    before = (root / "claims.yaml").read_text(encoding="utf-8")
    usable, why = claims.recheck(root, "build-time", source)
    assert not usable and "55 seconds" in why and CLAIM in why
    assert (root / "claims.yaml").read_text(encoding="utf-8") == before
    assert offered(folder, source) == ["other"]
    assert claims.recheck(root, "build-time", source, accept=True)[0]
    entry = load(root).claims["build-time"]
    assert (entry.tested, entry.text) == (third, "The last build took 55 seconds.")
    after = (root / "claims.yaml").read_text(encoding="utf-8")
    assert after.startswith("# the owner's own note") and after.count(third) == 2


@pytest.mark.req("CLAIM-04")
def test_a_test_that_fails_changes_nothing(folder, product):  # noqa: F811
    root = folder / "registries"
    before = (root / "claims.yaml").read_text(encoding="utf-8")
    commit(product, src__build="a = 2", check="raise SystemExit('broken')")
    usable, why = claims.recheck(root, "build-time", claims.Git(folder))
    assert not usable and "broken" in why and (root / "claims.yaml").read_text(encoding="utf-8") == before
    assert not claims.recheck(root, "other", claims.Git(folder))[0], "it has no test of its own"
