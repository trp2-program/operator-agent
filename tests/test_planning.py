import json
import sqlite3

import pytest

from market.engine import read_prospects
from market.robot import Robot
from operator_agent.agents.run import CUT, ContextError, context, tokens_in
from operator_agent.connectors.ours import sandbox
from operator_agent.core import memory
from operator_agent.core.engine import Engine
from operator_agent.core.errors import MAX_ATTEMPTS
from operator_agent.core.store import Store
from operator_agent.graph import MessagePath
from operator_agent.models.pool import AllDown, NoModel, Refused, SomeDown
from operator_agent.models.transport import Reply, Usage
from operator_agent.planning import candidates
from operator_agent.registry.loader import load
from tests.test_registry import ROOT

REG = load(ROOT / "registries")
NAMES = [f"co-{n}" for n in range(12)]


def call(name, **args) -> Reply:
    made = {"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return Reply("", "fake/lead", Usage(10, 5, 0, 0.0001, "fake"), [made])


class Lead(Robot):
    """The robot, with the lead's turns scripted."""

    def __init__(self, *turns):
        super().__init__()
        self.turns = list(turns)

    def _lead(self, messages):
        turn = self.turns.pop(0) if self.turns else Reply("Done.", "fake/lead", Usage())
        if isinstance(turn, Exception):
            raise turn
        return turn


def world(tmp_path, pool, companies=NAMES):
    store = Store(tmp_path / "records.db", "run-1")
    store.start_clock("2027-01-04T09:00:00")
    for n, cid in enumerate(companies):
        weekly = "every week from GitHub" if n % 2 else "once a year"
        store.add_company(
            cid, cid.title(), "small-software-team", {"team": "4 engineers", "releases": weekly}
        )
        store.add_person(f"p{n}", cid, f"Pat {n}", f"p{n}@{cid}.example", "CTO")
    services = sandbox(tmp_path / "services.db")
    engine = Engine(store, lambda: REG, services, MessagePath(pool, services), holder="test")
    return store, engine


def forecasts(store):
    return store.db.execute("SELECT * FROM forecasts ORDER BY id").fetchall()


@pytest.mark.req("AGENT-03", "LEARN-01")
async def test_the_lead_researches_plans_and_forecasts_before_the_campaign(tmp_path):
    store, engine = world(tmp_path, Robot())
    await engine.tick()
    [f] = forecasts(store)
    assert f["author"] == "lead" and (f["expected_replies"], f["expected_wins"]) == (9, 3)
    chosen = json.loads(f["companies"])
    assert len(chosen) == 10 and {c for c in NAMES if int(c[3:]) % 2} <= set(chosen)
    opened = store.db.execute("SELECT subject, stage FROM cases").fetchall()
    assert {(c["subject"], c["stage"]) for c in opened} == {(c, "researched") for c in chosen}
    first = store.db.execute("SELECT MIN(id) FROM log WHERE kind='effect.requested'").fetchone()[0]
    planned = store.db.execute("SELECT MAX(id) FROM log WHERE body LIKE '%propose_plan%'").fetchone()[0]
    assert planned < first
    with pytest.raises(sqlite3.IntegrityError, match="can not be changed"):
        store.db.execute("UPDATE forecasts SET expected_replies=1")


@pytest.mark.req("CTX-01", "CTX-03", "AGENT-03")
async def test_each_agent_sees_only_its_recipe_and_the_lead_no_prospect_text(tmp_path):
    pool = Robot()
    store, engine = world(tmp_path, pool)
    await engine.tick()
    row = store.case_for("co-1")
    body = {
        "case": row["id"],
        "person": "p1",
        "text": "Our zebra budget is 700 dollars and I decide. What does it cost?",
    }
    store.record_event("m1", "message.in", body)
    await engine.tick()
    store.advance("2027-01-11T09:00:00")
    await engine.tick()
    assert len(forecasts(store)) == 2
    seen = {}
    for s in store.logged("step"):
        agent = REG.agents.get(s["agent"].split("@")[0])
        if agent:
            seen.setdefault(agent.id, []).append(s)
            assert tokens_in(s["context"]) <= agent.context_tokens
            tags = [
                ln[1:-1]
                for ln in s["context"][1]["content"].splitlines()
                if ln.startswith("<") and ln[1] != "/"
            ]
            assert set(tags) <= set(agent.context), (agent.id, tags)
    assert {"lead", "research", "conversation", "reader"} <= seen.keys()
    assert len({s["context"][0]["content"] for a in seen for s in seen[a][:1]}) == len(seen)
    assert "zebra" in json.dumps([s["context"] for s in seen["reader"]])
    assert "zebra" not in json.dumps([s["context"] for s in seen["lead"]])
    tools = {"ask_specialist", "propose_plan", "propose_change"}
    assert {t for s in seen["lead"] for t in s["tools"]} == tools <= set(REG.agents["lead"].tools)


@pytest.mark.req("LEARN-01")
async def test_a_plan_that_breaks_a_rule_is_refused_and_code_plans_instead(tmp_path):
    wrong = [
        call("propose_plan", company_ids=["co-1", "who"], expected_replies=1, expected_wins=0, why="x"),
        call("propose_plan", company_ids=NAMES[:3], expected_replies=1, expected_wins=0, why="x"),
        call("propose_plan", company_ids=NAMES[:10], expected_replies=2, expected_wins=9, why="x"),
    ]
    store, engine = world(tmp_path, Lead(*wrong))
    await engine.tick()
    [f] = forecasts(store)
    assert f["author"] == "code" and json.loads(f["companies"]) == NAMES[:10]


async def test_an_outage_during_planning_waits_and_nothing_is_planned_blind(tmp_path):
    pool = Lead(AllDown("no model answers"))
    store, engine = world(tmp_path, pool)
    await engine.tick()
    assert forecasts(store) == [] and len(store.pending_events()) == 1
    pool.turns = [call("propose_plan", company_ids=NAMES[:10], expected_replies=3, expected_wins=1, why="x")]
    await engine.tick()
    assert [f["author"] for f in forecasts(store)] == ["lead"]


async def test_a_batch_is_scored_after_its_week_and_every_company_gets_a_turn(tmp_path):
    store, engine = world(tmp_path, Robot())
    await engine.tick()
    row = store.case_for("co-1")
    store.record_event("m1", "message.in", {"case": row["id"], "person": "p1", "text": "Not interested."})
    await engine.tick()
    for day in ("11", "18", "25"):
        store.advance(f"2027-01-{day}T09:00:00")
        await engine.tick()
    first, second = forecasts(store)
    assert (first["actual_replies"], first["actual_wins"]) == (1, 0) and second["scored_at"]
    assert len(json.loads(second["companies"])) == 2
    assert store.db.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == len(NAMES)


@pytest.mark.req("WORK-05")
async def test_a_verdict_without_a_quote_from_the_facts_stays_unknown(tmp_path):
    class Guesser(Robot):
        def _research(self, prompt, schema):
            quotes = ((1, "ships daily"), (2, None), (3, "GitHub"))
            made_up = {f"sign_{n}": {"verdict": "yes", "quote": q} for n, q in quotes}
            return {"fit": made_up, "angle": "a huge backlog"}

    store, engine = world(tmp_path, Guesser(), ["co-0", "co-1"])
    await engine.tick()
    assert memory.entry(store, "work", "co-0", "fit") == "0 yes, 0 no, 3 unknown"
    assert memory.entry(store, "work", "co-1", "fit") == "1 yes, 0 no, 2 unknown"
    assert memory.entry(store, "work", "co-1", "angle") is None


@pytest.mark.req("CTX-01")
def test_a_long_message_is_cut_in_the_middle_and_our_own_rules_never():
    shown = context(
        REG, "reader", {"message": "start " + "x" * 50_000 + " end", "field_list": "Facts: budget."}
    )
    assert tokens_in(shown) <= REG.agents["reader"].context_tokens
    assert (
        "start" in shown[1]["content"] and "end" in shown[1]["content"] and CUT.strip() in shown[1]["content"]
    )
    with pytest.raises(ContextError, match="over the budget"):
        context(REG, "conversation", {"rules": "r" * 50_000})


def test_each_job_plans_its_own_kind_of_company_and_never_one_that_has_a_case(tmp_path):
    store, engine = world(tmp_path, Robot())
    sales = engine.reg.jobs["sales"]
    store.add_company("agency", "Agency", "agency", {})
    agencies = sales.planning.model_copy(update={"segments": ["agency"]})
    other = sales.model_copy(update={"id": "other", "planning": agencies})
    mine = [c["id"] for c in candidates(store, sales)]
    assert "agency" not in mine and [c["id"] for c in candidates(store, other)] == ["agency"]
    store.open_case("other:agency", "other", "agency", "new", "harness-changes")
    store.open_case(f"other:{mine[0]}", "other", mine[0], "new", "harness-changes")
    assert candidates(store, other) == [] and [c["id"] for c in candidates(store, sales)] == mine[1:]


async def test_the_owner_hears_once_of_companies_that_no_job_is_for(tmp_path):
    store, engine = world(tmp_path, Robot())
    store.add_company("bakery", "Bakery", "bakery", {})
    for _ in range(2):
        await engine.tick()
    told = [n["text"] for n in engine.connectors["owner"].all() if "No job is for" in n["text"]]
    assert told == ["No job is for companies of kind 'bakery', so I write to none (1)."]


def test_every_company_of_our_market_has_a_job():
    served = {s for j in REG.jobs.values() if j.planning for s in j.planning.segments}
    assert {p.segment for p in read_prospects()} <= served


async def test_the_lead_may_ask_only_a_specialist_we_have_about_a_company_that_waits(tmp_path):
    pool = Lead(
        call("ask_specialist", specialist="oracle", company_ids=["co-1"]),
        call("ask_specialist", specialist="research", company_ids=["co-1", "nobody"]),
    )
    store, engine = world(tmp_path, pool)
    await engine.tick()
    shown = [m[-1]["content"] for role, m in pool.calls if role == "lead"][1:3]
    assert "refused: the specialists are research" in shown[0]
    assert "nobody: not a company waiting to be planned" in shown[1] and "co-1: " in shown[1]
    assert len(forecasts(store)) == 1


# one thing that can't be done doesn't stop the others
class Broken(Robot):
    """Research fails for some companies, each known by a word in its facts."""

    def __init__(self, error, *words):
        super().__init__()
        self.error, self.words = error, words

    def _research(self, prompt, schema):
        if any(w in prompt for w in self.words):
            raise self.error
        return super()._research(prompt, schema)

    def asked(self, word) -> int:
        return sum(word in m[1]["content"] for role, m in self.calls if role == "research")


def told(store) -> list[str]:
    rows = store.db.execute("SELECT payload FROM outbox WHERE effect='notify-owner'")
    return [json.loads(r["payload"])["params"]["text"] for r in rows]


def with_a_strange_one(tmp_path, pool):
    store, engine = world(tmp_path, pool, NAMES[:4])
    store.add_company("odd", "Odd Ones", "small-software-team", {"team": "4 engineers", "says": "zebra"})
    return store, engine


@pytest.mark.req("AGENT-07")
@pytest.mark.parametrize("error", [NoModel("no usable answer"), RuntimeError("a bug"), SomeDown("one down")])
async def test_one_company_nobody_can_research_does_not_hold_up_the_others(tmp_path, error):
    store, engine = with_a_strange_one(tmp_path, Broken(error, "zebra"))
    await engine.tick()
    [f] = forecasts(store)
    assert f["author"] == "lead" and sorted(json.loads(f["companies"])) == [*NAMES[:4], "odd"]
    stages = dict(store.db.execute("SELECT subject, stage FROM cases").fetchall())
    assert stages.pop("odd") == "new" and set(stages.values()) == {"researched"}
    assert all(memory.entry(store, "work", c, "fit") for c in NAMES[:4])
    [line] = [t for t in told(store) if "Odd Ones" in t]
    assert "research" in line and "without it" in line
    failed = [s for s in store.logged("step") if s["action"] == "failed"]
    assert {(s["agent"], s["company"]) for s in failed} == {("code:research", "odd")}


@pytest.mark.req("AGENT-07")
async def test_research_that_fails_for_all_is_tried_again_and_then_done_without(tmp_path):
    store, engine = world(tmp_path, Broken(NoModel("no usable answer"), "engineers"), NAMES[:3])
    for _ in range(MAX_ATTEMPTS - 1):
        await engine.tick()
        assert forecasts(store) == [], "that is the service and not one company, so it may pass"
    await engine.tick()
    [f] = forecasts(store)
    assert sorted(json.loads(f["companies"])) == NAMES[:3]
    assert store.event(f["event"])["status"] == "done" and sum("without it" in t for t in told(store)) == 1


@pytest.mark.req("AGENT-07", "ONCE-06")
async def test_an_outage_at_one_company_waits_and_the_others_are_not_asked_twice(tmp_path):
    pool = Broken(AllDown("no model answers"), "zebra")
    store, engine = with_a_strange_one(tmp_path, pool)
    for _ in range(MAX_ATTEMPTS + 1):
        await engine.tick()
        assert forecasts(store) == [] and len(store.pending_events()) == 1
    pool.words = ()
    await engine.tick()
    assert len(forecasts(store)) == 1 and not any("without it" in t for t in told(store))
    assert pool.asked("every week") == 2, "two companies have those words, and each was asked about once"


@pytest.mark.req("AGENT-07")
async def test_what_a_provider_refused_is_not_sent_again(tmp_path):
    pool = Broken(Refused("stopped by a filter"), "zebra")
    store, engine = with_a_strange_one(tmp_path, pool)
    await engine.tick()
    assert len(forecasts(store)) == 1 and pool.asked("zebra") == 1
