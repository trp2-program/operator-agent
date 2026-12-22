import asyncio
import json
import shutil

import pytest
import yaml

from market.robot import Robot
from operator_agent.connectors.ours import sandbox
from operator_agent.core import memory
from operator_agent.core.engine import Engine
from operator_agent.core.store import Store
from operator_agent.effects import owner
from operator_agent.graph import MessagePath
from operator_agent.registry.loader import RegistryError, load
from tests.test_path import ROOT
from tests.test_registry import _engine_strings

SPECIALIST = {
    "id": "timing",
    "version": 1,
    "route": "research",
    "does": "Finds out whether this is a good month to write",
    "runs": ["company"],
    "instructions": "season: is this a busy month for them? moment: the words that say why now.",
    "tools": ["propose_finding"],
    "returns": {
        "season": {
            "kind": "choice",
            "options": ["quiet", "busy", "unknown"],
            "means": "how busy they are now",
            "lead_sees": True,
        },
        "moment": {"kind": "quote", "means": "why this is a good moment", "writer_sees": True},
    },
    "context": ["public_facts"],
    "max_output_tokens": 500,
    "context_tokens": 1000,
}


@pytest.fixture
def root(tmp_path):
    shutil.copytree(ROOT / "registries", tmp_path / "registries")
    return tmp_path / "registries"


def change(path, edit):
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    edit(data)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def add_specialist(root, job="sales", **extra):
    change(root / "agents/timing.yaml", lambda d: d.update(SPECIALIST | extra))
    change(root / f"jobs/{job}.yaml", lambda d: d["agents"].append("timing"))


class Team(Robot):
    """The robot with one more specialist, whom only the entries know."""

    def complete(self, role, messages, **kw):
        if kw.get("schema") and "season" in kw["schema"]["properties"]:
            self._research = self._timing
        else:
            self.__dict__.pop("_research", None)
        return super().complete(role, messages, **kw)

    def _timing(self, prompt, schema):
        self.schema = schema
        invented = "co-1" in prompt
        quote = "launch in March" if invented else "releases: every week"
        return {"season": {"verdict": "quiet", "quote": quote}, "moment": quote}


class Asks(Team):
    def _lead(self, messages):
        turn = sum(m["role"] == "assistant" for m in messages)
        if turn == 0:
            made = {"name": "ask_specialist", "arguments": json.dumps(self.first)}
            call = {"id": "c1", "type": "function", "function": made}
            reply = super()._lead(messages)
            reply.tool_calls[:] = [call]
            return reply
        return super()._lead(messages)


def world(tmp_path, root, pool, n=3):
    store = Store(tmp_path / "records.db", "run-1")
    store.start_clock("2027-01-04T09:00:00")
    for i in range(n):
        name = f"co-{i}"
        store.add_company(name, name, "small-software-team", {"id": name, "releases": "every week, GitHub"})
        store.add_person(f"p{i}", name, f"Pat {i}", f"p{i}@{name}.example", "CTO")
    services = sandbox(tmp_path / "services.db")
    path = MessagePath(pool, services)
    return store, services, Engine(store, lambda: load(root), services, path, holder="t")


@pytest.mark.req("JOB-08", "AGENT-04")
async def test_a_new_specialist_needs_an_entry_and_no_code(tmp_path, root):
    add_specialist(root)
    pool = Asks()
    pool.first = {"specialist": "timing", "company_ids": ["co-0", "co-1"]}
    store, _, engine = world(tmp_path, root, pool)
    await engine.tick()
    steps = [s for s in store.logged("step") if s["agent"] == "timing@1"]
    assert sorted(s["company"] for s in steps) == ["co-0", "co-1", "co-2"], "each company once"
    assert steps[0]["tools"] == ["propose_finding"] and steps[0]["moment"] == "company"
    assert set(pool.schema["properties"]) == {"season", "moment"}
    assert memory.entry(store, "work", "co-0", "season") == "quiet"
    assert memory.entry(store, "work", "co-1", "season") == "unknown", "its quote was made up"
    assert memory.entry(store, "work", "co-1", "moment") is None
    lead = json.dumps([m for r, m in pool.calls if r == "lead"])
    assert "timing (Finds out whether" in lead and "co-0: quiet" in lead and "co-1: unknown" in lead
    writer = [m[1]["content"] for r, m in pool.calls if r == "conversation"]
    assert sum("why this is a good moment" in w for w in writer) == 2


@pytest.mark.req("AGENT-04")
async def test_the_entry_decides_who_works_at_a_moment_and_with_which_tools(tmp_path, root):
    change(root / "agents/conversation.yaml", lambda d: d.update(runs=["reply"]))
    first = yaml.safe_load((root / "agents/conversation.yaml").read_text(encoding="utf-8"))
    change(root / "agents/opener.yaml", lambda d: d.update(first | {"id": "opener", "runs": ["outreach"]}))
    for job in (root / "jobs").glob("*.yaml"):
        change(job, lambda d: d["agents"].append("opener"))
    change(root / "agents/lead.yaml", lambda d: d.update(tools=["propose_plan"]))
    store, _, engine = world(tmp_path, root, Robot())
    await engine.tick()
    row = store.case_for("co-1")
    store.record_event("m1", "message.in", {"case": row["id"], "person": "p1", "text": "What does it cost?"})
    await engine.tick()
    at = {(s["moment"], s["agent"].split("@")[0]) for s in store.logged("step") if "moment" in s}
    assert {("outreach", "opener"), ("reply", "conversation")} <= at
    assert not {("outreach", "conversation"), ("reply", "opener")} & at
    assert {t for s in store.logged("step") if s.get("moment") == "plan" for t in s["tools"]} == {
        "propose_plan"
    }


REFUSED = [
    ("agents/research.yaml", {"tools": ["propose_finding", "send_message"]}, "unknown tool send_message"),
    ("agents/research.yaml", {"tools": ["approve"]}, "send or approve nothing"),
    ("agents/research.yaml", {"tools": ["propose_finding", "propose_order"]}, "may not use propose_order"),
    ("agents/research.yaml", {"tools": []}, "can't do its work without propose_finding"),
    ("agents/research.yaml", {"returns": {}}, "says what it returns"),
    ("agents/research.yaml", {"context": ["public_facts"]}, "must see fit_signs"),
    ("agents/lead.yaml", {"context": ["case_lines", "goals", "last_messages"]}, "may not see last_messages"),
    ("agents/checker.yaml", {"context": ["message", "limits"]}, "must see claims"),
    ("agents/reader.yaml", {"runs": ["nap"]}, "unknown moment nap"),
    ("agents/reader.yaml", {"runs": ["reply"]}, "no agent for read"),
    ("agents/reader.yaml", {"runs": ["read", "check"]}, "both run at check"),
]


@pytest.mark.req("AGENT-05")
@pytest.mark.parametrize("file, values, why", REFUSED)
def test_an_entry_that_would_weaken_the_path_is_refused(root, file, values, why):
    change(root / file, lambda d: d.update(values))
    with pytest.raises(RegistryError, match=why):
        load(root)


@pytest.mark.req("AGENT-05")
@pytest.mark.parametrize("safety, moment", [("reader", "read"), ("checker", "check")])
def test_no_job_leaves_out_reading_or_checking(root, safety, moment):
    change(root / "jobs/sales.yaml", lambda d: d["agents"].remove(safety))
    with pytest.raises(RegistryError, match=f"no agent for {moment}"):
        load(root)


@pytest.mark.req("AGENT-04")
def test_no_engine_code_names_an_agent():
    agents = load(ROOT / "registries").agents
    named = {s for s in _engine_strings() if s in agents}
    # the delivery service, and who made a plan: the lead or code
    assert named == {"delivery", "lead"}


@pytest.mark.req("AGENT-04")
def test_two_specialists_may_not_return_the_same_finding(root):
    add_specialist(root, returns={"angle": SPECIALIST["returns"]["moment"]})
    with pytest.raises(RegistryError, match="finding angle appears 2 times"):
        load(root)


async def _month(tmp_path, root, at_once):
    change(root / "owner.yaml", lambda d: d.update(at_once={"companies": at_once, "research": at_once}))
    folder = tmp_path / str(at_once)
    folder.mkdir()
    pool = Robot()
    pool.busy = pool.most = 0
    ask = pool.complete

    async def counted(*a, **kw):
        pool.busy += 1
        pool.most = max(pool.most, pool.busy)
        await asyncio.sleep(0.001)
        try:
            return await ask(*a, **kw)
        finally:
            pool.busy -= 1

    pool.complete = counted
    store, services, engine = world(folder, root, pool, n=6)
    await engine.tick()
    for a in store.approvals(open_only=True):
        owner.approve(store, engine.reg, a["id"])
    await engine.tick()
    for i in range(6):
        row = store.case_for(f"co-{i}")
        body = {"case": row["id"], "person": f"p{i}", "text": "What does it cost?"}
        store.record_event(f"m{i}", "message.in", body)
    await engine.tick()
    mail = sorted((m["to"], m["text"]) for m in services["mail"].all())
    cases = [
        tuple(r) for r in store.db.execute("SELECT subject, stage, end_state FROM cases ORDER BY subject")
    ]
    return pool.most, mail, cases, len(store.approvals(open_only=True))


@pytest.mark.req("AGENT-06")
async def test_the_entry_sets_how_much_runs_at_once_and_the_result_stays_the_same(tmp_path, root):
    alone, together = await _month(tmp_path, root, 1), await _month(tmp_path, root, 6)
    assert alone[0] == 1 and 1 < together[0] <= 6
    assert alone[1:] == together[1:] and alone[1]
