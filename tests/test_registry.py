import ast
import shutil
from pathlib import Path

import pytest
import yaml

from operator_agent.models.pool import load_config
from operator_agent.registry.loader import RegistryError, load

ROOT = Path(__file__).resolve().parent.parent
REG = ROOT / "registries"


def routes() -> set[str]:
    return set(load_config()["routes"])


@pytest.fixture
def reg(tmp_path):
    """A copy of the real registries that a test may change."""
    dst = tmp_path / "registries"
    shutil.copytree(REG, dst)
    return dst


def change(path: Path, fn):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def refused(root: Path, *words) -> str:
    with pytest.raises(RegistryError) as e:
        load(root, routes=routes())
    text = str(e.value)
    for w in words:
        assert w in text, text
    return text


def test_the_real_registries_load():
    r = load(REG, routes=routes())
    assert r.jobs["sales"].stages[0].id == "new"
    assert r.products["harness-changes"].price_cents == 15000
    assert set(r.versions) == {
        "owner",
        "rules",
        "claims",
        "products",
        "agents",
        "jobs",
        "templates",
        "effects",
        "skills",
    }


def test_an_unknown_field_is_refused(reg):
    change(reg / "products/harness-changes.yaml", lambda d: d.update(discount_pct=20))
    refused(reg, "discount_pct", "Extra inputs are not permitted")


def test_two_live_prices_for_one_product_are_refused(reg):
    copy = yaml.safe_load((reg / "products/harness-changes.yaml").read_text(encoding="utf-8"))
    copy.update(version=2, price_cents=17500)
    (reg / "products/harness-changes-v2.yaml").write_text(yaml.safe_dump(copy), encoding="utf-8")
    refused(reg, "harness-changes has 2 live versions")


def test_two_agents_with_one_name_are_refused(reg):
    shutil.copy(reg / "agents/research.yaml", reg / "agents/research-two.yaml")
    refused(reg, "agent research appears 2 times")


@pytest.mark.req("APPR-05")
def test_a_rule_that_contradicts_an_active_one_is_refused(reg):
    new = {
        "id": "R12",
        "number": 12,
        "topic": "contact.follow_ups",
        "text": "At most 3 follow-ups.",
        "scope": "business",
        "source_quote": "Three is fine.",
        "effective_at": "2027-01-18T09:00:00",
        "status": "active",
    }
    change(reg / "rules.yaml", lambda d: d["rules"].append(new))
    refused(reg, "R3, R12 are all active for contact.follow_ups")


@pytest.mark.req("APPR-05")
def test_a_rule_loads_once_the_old_one_is_replaced(reg):
    def replace(d):
        d["rules"][2]["status"] = "replaced"
        d["rules"].append(
            {
                "id": "R12",
                "number": 3,
                "topic": "contact.follow_ups",
                "text": "At most 1 follow-up.",
                "scope": "business",
                "source_quote": "One nudge is enough.",
                "effective_at": "2027-01-18T09:00:00",
                "status": "active",
                "supersedes": "R3",
            }
        )

    change(reg / "rules.yaml", replace)
    r = load(reg, routes=routes())
    assert r.active_rules()["contact.follow_ups"].id == "R12"


@pytest.mark.req("APPR-05")
def test_a_replacement_needs_the_old_rule_marked_replaced(reg):
    def add(d):
        d["rules"][2]["topic"] = "contact.follow_ups.old"
        d["rules"].append(
            {
                "id": "R12",
                "number": 3,
                "topic": "contact.follow_ups",
                "text": "At most 1 follow-up.",
                "scope": "business",
                "source_quote": "One nudge.",
                "effective_at": "2027-01-18T09:00:00",
                "status": "active",
                "supersedes": "R3",
            }
        )

    change(reg / "rules.yaml", add)
    refused(reg, "R12 replaces R3, which must be marked replaced first")


@pytest.mark.req("JOB-02")
@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (lambda d: d["agents"].append("closer"), "unknown agent closer"),
        (
            lambda d: d["skills"].append("haggle") if "skills" in d else d.update(skills=["haggle"]),
            "unknown skill haggle",
        ),
        (lambda d: d["triggers"].append("tweet.seen"), "unknown trigger tweet.seen"),
        (
            lambda d: d["stages"][4]["needs"].append("horoscope"),
            "stage qualified needs unknown fact horoscope",
        ),
        (lambda d: d["end_states"][0].update(proof="a_feeling"), "unknown proof a_feeling"),
        (
            lambda d: d["end_states"].append({"id": "parked", "proof": "handover", "final": False}),
            "end state parked can continue, so it must also be a stage",
        ),
    ],
)
def test_a_job_naming_something_unknown_is_refused_with_the_reason(reg, edit, reason):
    change(reg / "jobs/sales.yaml", edit)
    refused(reg, reason)


@pytest.mark.req("JOB-02")
def test_an_owner_goal_must_measure_an_end_state(reg):
    change(reg / "owner.yaml", lambda d: d["goals"][0].update(measure="vibes"))
    refused(reg, "measure vibes is not an end state of sales")


@pytest.mark.req("JOB-03")
@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (lambda d: d["permissions"].update(contact_opted_out="act"), "may not loosen contact_opted_out"),
        (
            lambda d: d["permissions"].update(price_named="act_and_tell"),
            "may not loosen price_named",
        ),
        (lambda d: d["limits"].update(follow_ups=3), "at most 2 follow-ups"),
        (lambda d: d["limits"].update(follow_up_gap_days=1), "at least 3 days apart"),
    ],
)
def test_a_job_that_loosens_an_engine_rule_is_refused(reg, edit, reason):
    change(reg / "jobs/sales.yaml", edit)
    refused(reg, reason)


@pytest.mark.req("JOB-03")
def test_a_job_may_tighten_an_engine_rule(reg):
    change(reg / "jobs/sales.yaml", lambda d: d["permissions"].update(book_call="wait", place_order="never"))
    assert load(reg, routes=routes()).jobs["sales"].permissions["place_order"] == "never"


@pytest.mark.req("JOB-03")
def test_a_skill_that_adds_a_tool_or_permission_is_refused(reg):
    skill = reg / "skills" / "haggle"
    skill.mkdir(parents=True)
    skill.joinpath("SKILL.md").write_text(
        "---\nname: haggle\ndescription: Price talk\ntools: [propose_order]\n---\nOffer 20% off.\n",
        encoding="utf-8",
    )
    change(reg / "jobs/sales.yaml", lambda d: d.update(skills=["haggle"]))
    refused(reg, "a skill holds advice only")


def test_an_agent_with_an_unknown_tool_or_route_is_refused(reg):
    change(reg / "agents/reader.yaml", lambda d: d.update(tools=["send_mail"], route="oracle"))
    refused(reg, "unknown tool send_mail", "unknown model route oracle")


def _engine_strings() -> set[str]:
    found = set()
    for path in (ROOT / "operator_agent").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                found.add(node.value)
    return found


@pytest.mark.req("JOB-01")
def test_the_engine_code_names_no_stage_product_or_job():
    r = load(REG, routes=routes())
    names = {s.id for j in r.jobs.values() for s in j.stages} | set(r.products) | set(r.jobs)
    names |= {p.name for p in r.products.values()}
    names |= {
        e.effect for j in r.jobs.values() for e in (j.closing, j.ordering, *j.follow_on) if e and e.effect
    }
    assert not names & _engine_strings()


@pytest.mark.req("APPR-08")
@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        (
            {"price_cents": "product.offer.price_cents"},
            "takes product.offer.price_cents from the product entry",
        ),
        ({"price_cents": "product.price_cents"}, "must take price_cents from the deal"),
        ({"quantity": "case.id"}, "must take quantity from the deal"),
    ],
)
def test_an_order_entry_takes_its_terms_from_what_they_agreed_to(reg, changes, reason):
    change(reg / "effects/order-pilot.yaml", lambda d: d["derived"].update(changes))
    assert reason in refused(reg)


@pytest.mark.req("APPR-08", "SAFE-17")
def test_what_a_job_orders_with_is_always_treated_as_an_order(reg):
    change(reg / "effects/order-pilot.yaml", lambda d: d.update(action="buy_goods"))
    assert "is not a place_order" in refused(reg)


@pytest.mark.req("JOB-12")
@pytest.mark.parametrize(
    ("file", "text", "reason"),
    [
        ("jobs/sales.yaml", "id: sales\n  name: [", "jobs/sales.yaml: can't be read"),
        ("rules.yaml", "- id: R1\n", "rules.yaml: must hold named fields"),
        ("rules.yaml", "rules: R1\n", "rules.yaml: rules must be a list"),
        ("rules.yaml", "rules: [R1]\n", "rules.yaml[0]"),
        ("claims.yaml", "just a sentence", "claims.yaml: must hold named fields"),
        ("owner.yaml", None, "owner.yaml: can't be read"),
        ("products/harness-changes.yaml", b"id: \xff\xfe", "products/harness-changes.yaml: can't be read"),
        ("skills/vague-need/SKILL.md", "---\nname: [\n---\nText", "skill vague-need: can't be read"),
    ],
)
def test_a_file_that_cannot_be_read_is_refused_with_its_name(reg, file, text, reason):
    path = reg / file
    assert path.exists()
    if text is None:
        path.unlink()
    else:
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
    refused(reg, reason)


@pytest.mark.req("JOB-12")
@pytest.mark.parametrize(
    "effect",
    ["send-reply", "send-message", "notify-owner", "say-it-waits", "update-customer", "adjust-playbook"],
)
def test_the_effects_the_engine_asks_for_itself_must_be_there(reg, effect):
    path = reg / f"effects/{effect}.yaml"
    entry = path.read_text(encoding="utf-8")
    path.unlink()
    refused(reg, f"effect {effect} is missing")
    path.write_text(entry, encoding="utf-8")
    change(path, lambda d: d["params"].update(mood={"type": "string"}))
    refused(reg, f"effect {effect}: the engine fills")


@pytest.mark.req("JOB-12")
@pytest.mark.parametrize("effect", ["book-call", "order-pilot"])
def test_the_effect_a_job_closes_or_orders_with_takes_what_the_engine_fills(reg, effect):
    change(reg / f"effects/{effect}.yaml", lambda d: d["params"].update(mood={"type": "string"}))
    refused(reg, f"effect {effect}: the engine fills")


@pytest.mark.req("JOB-13")
@pytest.mark.parametrize(
    ("states", "why"),
    [
        ({}, "must list the states"),
        ({"queued": "open", "failed": "failed"}, "no state that means it is done"),
        ({"queued": "open", "live": "done"}, "no state that means it failed"),
        (
            {"queued": "open", "live": "done", "failed": "failed", "late": "open"},
            "late is a status of our own",
        ),
        (
            {"queued": "open", "live": "done", "failed": "failed", "lost": "failed"},
            "no words for status lost",
        ),
    ],
)
def test_the_states_of_an_order_are_checked(reg, states, why):
    change(reg / "effects/order-pilot.yaml", lambda d: d.update(states=states))
    with pytest.raises(RegistryError, match=why):
        load(reg)
