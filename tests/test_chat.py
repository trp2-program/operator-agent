import json

import pytest

from operator_agent import chat, cli
from operator_agent.effects.request import request_effect
from operator_agent.models.pool import AllDown
from operator_agent.models.transport import Reply
from tests.test_owner import reg, store  # noqa: F401


class Says:
    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    async def complete(self, role, messages, *, max_tokens, schema):
        self.seen.append((messages[1]["content"], schema))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        fields = dict.fromkeys(schema["properties"]["fields"]["properties"])
        body = {"command": answer[0], "fields": fields | answer[1]}
        return Reply(json.dumps(body), "test/model", None)


async def talk(pool, store, reg, *lines):  # noqa: F811
    heard, said, ran = iter(lines), [], []

    def hear(_):
        try:
            return next(heard)
        except StopIteration:
            raise EOFError from None

    await chat.talk(
        pool, store, lambda: reg, cli.parser(), ran.append, lambda n: cli.show(store, n), hear, said.append
    )
    return said, ran


@pytest.mark.req("OWN-02")
async def test_a_command_from_chat_runs_only_after_a_plain_yes(store, reg):  # noqa: F811
    stop = ("opt-out", {"person": "dana"})
    said, ran = await talk(Says(stop), store, reg, "Stop writing to Dana", "yes")
    assert ran == [["opt-out", "dana"]] and "This runs: opt-out dana" in said[0]
    for answer in ("no", "", "yes but not Lee"):
        pool = Says(stop, (None, {}))
        _, ran = await talk(pool, store, reg, "Stop writing to Dana", answer, "yes", "exit")
        assert ran == []


@pytest.mark.req("OWN-02")
@pytest.mark.parametrize(
    ("answer", "message", "why"),
    [
        (("reject", {"id": "1", "note": "Too pushy, rewrite it"}), "Reject 1, too pushy", "own words"),
        (("edit", {"id": "1", "text": "Give Dana 1 discount"}), "Give Dana 1 discount", "own words"),
        (("opt-out", {"person": "sam"}), "Stop writing to Dana", "no person 'sam'"),
        (("opt-out", {}), "Stop writing to them", "not which person"),
        (("approve", {"id": "7"}), "Approve 7", "Nothing with id 7"),
        (("approve", {"id": "dana"}), "Approve dana", "doesn't fit"),
        ((None, {}), "How are you?", "can't do that"),
        (AllDown(), "Stop writing to Dana", "still works without one"),
    ],
)
async def test_what_the_model_can_not_point_to_is_never_offered(store, reg, answer, message, why):  # noqa: F811
    said, ran = await talk(Says(answer, (None, {})), store, reg, message, "yes")
    assert why in said[0] and ran == []


@pytest.mark.req("OWN-02")
async def test_an_approval_from_chat_shows_what_goes_out(store, reg, capsys):  # noqa: F811
    params = {"person": "dana", "campaign": "sales", "step": 0, "text": "Hello Dana."}
    request_effect(
        store, reg, "send-message", params, case_id="c1", actor="t", flags=frozenset({"price_named"})
    )
    pool = Says(("approve", {"id": "1"}))
    _, ran = await talk(pool, store, reg, "Let the mail to Dana go", "yes")
    assert ran == [["approve", "1"]] and "Hello Dana." in capsys.readouterr().out
    seen = pool.seen[0][0]
    assert "id 1: send-message for dana" in seen and "Hello Dana." not in seen


@pytest.mark.req("OWN-02")
async def test_every_command_but_chat_itself_can_be_said(store, reg):  # noqa: F811
    pool = Says((None, {}))
    await talk(pool, store, reg, "What can you do?")
    names = pool.seen[0][1]["properties"]["command"]["enum"]
    assert "chat" not in names and {"kill", "approve", "forget", "recheck-claim", "settle"} < {*names[:-1]}
    assert "lee" not in pool.seen[0][0].lower()


@pytest.mark.req("OWN-02")
async def test_a_name_counts_as_the_id_when_only_one_person_has_it(store, reg):  # noqa: F811
    pool = Says(("forget", {"person": "Dana Reyes"}), ("forget", {"person": "dana reyes"}))
    assert (await talk(pool, store, reg, "Delete all about Dana Reyes", "yes"))[1] == [["forget", "dana"]]
    store.add_person("dana-2", "northwind", "Dana Reyes", "dr@northwind.example")
    said, ran = await talk(pool, store, reg, "Delete all about Dana Reyes", "yes")
    assert ran == [] and "dana, dana-2. Which one?" in said[0]
