import pytest

from operator_agent.registry.loader import load
from scripts.build_pages import ROOT, offer, pages, rules
from tests.test_discovery import ASK, tasks, world
from tests.test_path import folder, read  # noqa: F401
from tests.test_registry import change, refused, reg  # noqa: F401


@pytest.mark.req("JOB-10")
async def test_the_writer_and_the_claim_check_see_what_the_product_does_not_do(folder):  # noqa: F811
    limit = "It never waters the plants."
    change(folder / "registries/products/harness-changes.yaml", lambda d: d.update(does_not=[limit]))
    w = world(folder, [read(topics=["product"])], [ASK])
    await w.hear("Could it also look after our garden?")
    [task] = tasks(w)
    [check] = [m[1]["content"] for role, m in w.pool.calls if role == "checker"]
    assert limit in task and limit in check


@pytest.mark.req("JOB-11")
def test_the_offer_and_the_rules_are_the_ones_in_the_entries():
    for name, text in pages().items():
        assert (ROOT / name).read_text(encoding="utf-8") == text, f"{name} is old: run make pages"


@pytest.mark.req("JOB-11")
def test_the_pages_say_all_the_brief_asks_for():
    known = load(ROOT / "registries")
    page, ruled = offer(known), rules(known, {})
    for p in known.products.values():
        part = page.split(f"## {p.name}\n")[1].split("\n## ")[0]
        assert p.does_not and all(s in part for s in [p.summary, *p.fit_signs, *p.conditions])
        for c in (known.claims[i] for i in p.claims):
            assert all(
                f"{p.home}/" in part and f"/{e.commit}/{e.file.rstrip('/')})" in part for e in c.evidence
            )
            assert c.text in part and (c.limits or "") in part
    rows = [line for line in ruled.splitlines() if line.startswith("| ") and line[2].isdigit()]
    assert len(rows) >= 10 and all(
        known.owner.name in r and ("whole business" in r or "One " in r) for r in rows
    )


@pytest.mark.req("CTX-01")
def test_the_context_page_says_where_every_part_comes_from():
    page = (ROOT / "CONTEXT.md").read_text(encoding="utf-8")
    listed = {line.split("`")[1] for line in page.splitlines() if line.startswith("| `")}
    assert listed == {c for a in load(ROOT / "registries").agents.values() for c in a.context}


@pytest.mark.req("JOB-11")
def test_a_new_price_changes_the_page(reg):  # noqa: F811
    change(reg / "products/backlog-review.yaml", lambda d: d.update(price_cents=7550))
    assert "$75.50 per review" in offer(load(reg)) and "$50 per review" not in offer(load(reg))


@pytest.mark.req("JOB-11")
@pytest.mark.parametrize(
    ("scope", "target", "why"),
    [
        ("product", None, "is for one product, and None"),
        ("product", "old-thing", "is for one product, and old-thing"),
        ("agent", "harness-changes", "is for one agent, and harness-changes"),
        ("business", "harness-changes", "whole business"),
    ],
)
def test_a_rule_names_the_one_thing_it_is_for(reg, scope, target, why):  # noqa: F811
    change(reg / "rules.yaml", lambda d: d["rules"][0].update(scope=scope, applies_to=target))
    refused(reg, why)
