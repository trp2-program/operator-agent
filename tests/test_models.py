import json

import httpx2
import openai
import pytest

from operator_agent.core.errors import Outage
from operator_agent.models.calllog import CallLog, KeyBudget
from operator_agent.models.pool import (
    ModelPool,
    NoModel,
    NoPrice,
    OverBudget,
    Refused,
    SomeDown,
    build_pool,
    load_config,
)
from operator_agent.models.transport import CallFailed, OpenRouter, Reply, Usage

MSG = [{"role": "user", "content": "hi"}]
PRICED = {"price": {"input": 1.0, "output": 1.0}, "ceiling": {"input": 1.2, "output": 1.2}}


class FakeTransport:
    """Answers each model with a Reply, or raises what it was given."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    async def complete(self, key, model, messages, ceiling, max_tokens, schema=None, tools=None):
        self.calls.append(model)
        answer = self.answers[model]
        if isinstance(answer, BaseException):
            raise answer
        return answer


def ok(usd=0.01, text='{"ok": true}'):
    return Reply(text, "m", Usage(100, 20, 40, usd, "SomeHost"))


@pytest.fixture
def db(tmp_path):
    return tmp_path / "calls.db"


def pool(log, transport, route=("one",), purpose="dev", key="A", cap=1.0, clock=lambda: 0.0, **budget):
    return ModelPool(
        transport=transport,
        log=log,
        models={"one": PRICED, "two": PRICED},
        routes={"writer": list(route)},
        budget=KeyBudget(key, cap, **budget),
        key="secret",
        purpose=purpose,
        clock=clock,
    )


async def write(p, max_tokens=10, **kw):
    return await p.complete("writer", MSG, max_tokens=max_tokens, **kw)


@pytest.mark.req("COST-01")
async def test_a_model_that_always_cuts_off_is_stopped_by_the_cap(db):
    log = CallLog(db)
    transport = FakeTransport(one=CallFailed("cut_off", "", Usage(100, 1000, 0, 0.05)))
    p = pool(log, transport, cap=0.21)

    with pytest.raises(OverBudget):
        for _ in range(100):
            try:
                await write(p, 40_000)
            except NoModel:
                pass

    assert len(transport.calls) == 4
    assert log.spent("A") <= 0.21


@pytest.mark.req("COST-01")
async def test_spending_survives_a_restart(db):
    log = CallLog(db)
    await write(pool(log, FakeTransport(one=ok(0.9))))
    log.close()

    transport = FakeTransport(one=ok())
    with pytest.raises(OverBudget):
        await write(pool(CallLog(db), transport), 100_000)

    assert transport.calls == []


@pytest.mark.req("COST-01")
@pytest.mark.parametrize("ending", [KeyboardInterrupt(), CallFailed("timeout", "")])
async def test_a_call_whose_charge_is_unknown_counts_as_the_worst_case(db, ending):
    log = CallLog(db)
    with pytest.raises((KeyboardInterrupt, NoModel)):
        await write(pool(log, FakeTransport(one=ending)), 100_000)
    log.close()

    assert CallLog(db).spent("A") > 0.1


@pytest.mark.req("COST-01")
async def test_each_key_has_its_own_cap(db):
    log = CallLog(db)
    await write(pool(log, FakeTransport(one=ok(0.99)), key="A"))

    with pytest.raises(OverBudget):
        await write(pool(log, FakeTransport(one=ok()), key="A"), 10_000)
    await write(pool(log, FakeTransport(one=ok()), key="B"), 10_000)


@pytest.mark.req("COST-02")
async def test_a_model_without_a_price_is_never_called(db):
    transport = FakeTransport(one=ok(), unknown=ok())

    with pytest.raises(NoPrice):
        await write(pool(CallLog(db), transport, route=("one", "unknown")))

    assert transport.calls == []


@pytest.mark.req("COST-02")
def test_every_routed_model_has_a_price_and_a_ceiling_just_above_it():
    cfg = load_config()
    for model in {m for route in cfg["routes"].values() for m in route}:
        price, ceiling = cfg["models"][model]["price"], cfg["models"][model]["ceiling"]
        assert all(1.0 < ceiling[side] / price[side] <= 1.16 for side in ("input", "output")), model


@pytest.mark.req("COST-03")
async def test_finished_and_failed_calls_are_both_logged(db):
    log = CallLog(db)
    failed = CallFailed("cut_off", "answer cut off", Usage(100, 50, 0, 0.02, "OtherHost"))

    await write(pool(log, FakeTransport(one=failed, two=ok(0.01)), route=("one", "two")))

    first, second = log.rows()
    assert (first["model"], first["outcome"], first["usd"]) == ("one", "cut_off", 0.02)
    assert (first["output_tokens"], first["detail"]) == (50, "answer cut off")
    assert (second["model"], second["outcome"], second["usd"]) == ("two", "ok", 0.01)
    assert (second["input_tokens"], second["cached_tokens"], second["provider"]) == (100, 40, "SomeHost")
    assert second["ms"] >= 0
    assert second["key_name"] == "A" and "secret" not in json.dumps(log.rows())


@pytest.mark.req("COST-04")
async def test_the_reserve_is_only_for_the_practice_and_graded_weeks(db):
    log = CallLog(db)

    async def spend(purpose, usd=0.01):
        p = pool(
            log,
            FakeTransport(one=ok(usd)),
            purpose=purpose,
            reserve_usd=0.6,
            reserved_for=frozenset({"practice", "graded"}),
        )
        await write(p, 20_000)

    await spend("evals", 0.39)
    with pytest.raises(OverBudget):
        await spend("evals")
    await spend("practice", 0.5)
    with pytest.raises(OverBudget):
        await spend("evals")
    await spend("graded")


@pytest.mark.req("COST-04")
def test_key_b_ships_with_a_reserve(db):
    env = {"OPENROUTER_KEY_B": "k"}
    budget = build_pool("B", "evals", CallLog(db), env=env, transport=FakeTransport()).budget
    assert budget.reserve_usd == 0.60 and budget.reserved_for == {"practice", "graded"}


async def test_a_refused_prompt_is_not_sent_to_another_model(db):
    transport = FakeTransport(one=CallFailed("refused", "", Usage()), two=ok())

    with pytest.raises(Refused):
        await write(pool(CallLog(db), transport, route=("one", "two")))

    assert transport.calls == ["one"]


async def test_a_key_at_its_own_limit_stops_at_once(db):
    transport = FakeTransport(one=CallFailed("key_limit", "", Usage()), two=ok())

    with pytest.raises(OverBudget):
        await write(pool(CallLog(db), transport, route=("one", "two")))

    assert transport.calls == ["one"]


async def test_a_resting_model_is_skipped_until_its_time_is_up(db):
    now = [0.0]
    transport = FakeTransport(one=CallFailed("rate_limited", "", Usage(), rest_s=30), two=ok())
    p = pool(CallLog(db), transport, route=("one", "two"), clock=lambda: now[0])

    await write(p)
    await write(p)
    now[0] = 31
    await write(p)

    assert transport.calls == ["one", "two", "two", "one", "two"]


async def test_an_answer_that_is_not_an_object_falls_to_the_next_model(db):
    log = CallLog(db)
    p = pool(log, FakeTransport(one=ok(text="0.5"), two=ok()), route=("one", "two"))

    reply = await write(p, schema={"type": "object"})

    assert reply.text == '{"ok": true}'
    assert [r["outcome"] for r in log.rows()] == ["not_json", "ok"]


def served(status, body, seen):
    def handle(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(status, json=body)

    t = OpenRouter("https://api.example/v1")
    t._clients["k"] = openai.AsyncOpenAI(
        api_key="k",
        base_url=t.base_url,
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
    )
    return t


def answer(finish="stop", **message):
    return {
        "id": "1",
        "object": "chat.completion",
        "created": 1,
        "model": "m",
        "provider": "SomeHost",
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", **message}}],
        "usage": {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
            "cost": 0.003,
            "prompt_tokens_details": {"cached_tokens": 4},
        },
    }


CEILING = {"input": 0.15, "output": 0.65}


async def test_the_request_carries_the_ceiling_and_the_reply_the_real_charge():
    seen = []
    tool = {"type": "function", "function": {"name": "f"}}

    reply = await served(200, answer(content="hello"), seen).complete(
        "k", "m", MSG, CEILING, 50, tools=[tool]
    )

    assert seen[0]["provider"]["max_price"] == {"prompt": 0.15, "completion": 0.65}
    assert seen[0]["provider"]["require_parameters"] is True
    assert reply.usage == Usage(10, 5, 4, 0.003, "SomeHost")


@pytest.mark.parametrize(
    ("status", "body", "kind", "charge"),
    [
        (200, answer("length", content="hel"), "cut_off", 0.003),
        (200, answer("content_filter", content=""), "refused", 0.003),
        (200, answer(content=""), "empty", 0.003),
        (403, {"error": {"message": "Your input was flagged"}}, "refused", None),
        (403, {"error": {"message": "Key limit exceeded (total limit)"}}, "key_limit", None),
        (403, {"error": {"message": "Key not allowed to use this provider"}}, "blocked", None),
        (404, {"error": {"message": "No endpoints match max_price"}}, "error", None),
        (429, {"error": {"message": "slow down"}}, "rate_limited", None),
        (502, {"error": {"message": "bad gateway"}}, "error", None),
    ],
)
async def test_each_failure_is_named_and_keeps_its_charge(status, body, kind, charge):
    with pytest.raises(CallFailed) as e:
        await served(status, body, []).complete("k", "m", MSG, CEILING, 50)

    assert (e.value.kind, e.value.usage.charged_usd) == (kind, charge)


async def test_a_failing_model_rests_briefly_at_first_and_longer_while_it_keeps_failing(db):
    now = [0.0]
    transport = FakeTransport(one=CallFailed("blocked", "", Usage(), rest_s=60), two=ok())
    p = pool(CallLog(db), transport, route=("one", "two"), clock=lambda: now[0], cap=99)
    tried = []
    for second in range(200):
        now[0] = float(second)
        before = transport.calls.count("one")
        await write(p)
        tried += [second] if transport.calls.count("one") > before else []
    assert tried == [0, 10, 30, 70, 130, 190]

    transport.answers["one"] = ok()
    now[0] = 250.0
    await write(p)
    transport.answers["one"] = CallFailed("blocked", "", Usage(), rest_s=60)
    await write(p)
    now[0], before = 260.0, transport.calls.count("one")
    await write(p)
    assert transport.calls.count("one") == before + 1


@pytest.mark.req("ONCE-06")
@pytest.mark.parametrize(("kind", "outage"), [("rate_limited", True), ("timeout", True), ("cut_off", False)])
async def test_only_unreachable_models_count_as_an_outage(db, kind, outage):
    p = pool(CallLog(db), FakeTransport(one=CallFailed(kind, "", Usage())))
    with pytest.raises(NoModel) as e:
        await write(p)
    assert isinstance(e.value, Outage) is outage


@pytest.mark.req("ONCE-06")
async def test_one_model_down_and_one_cut_off_is_worth_another_try(db):
    failed = {m: CallFailed(k, "", Usage()) for m, k in (("one", "timeout"), ("two", "cut_off"))}
    with pytest.raises(SomeDown):
        await write(pool(CallLog(db), FakeTransport(**failed), route=("one", "two")))
