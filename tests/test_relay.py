import asyncio
import json

import httpx
import pytest

from operator_agent.connectors.base import CallFailed, CallUnknown
from simhours.mcp import Mcp, Refused, unwrap
from simhours.relay import MAX_REPLY_BYTES, Relay, Serve
from simhours.seen import hide, keep


class Inbox:
    """The relay's three tools. broken: what goes wrong with the next calls of a tool."""

    def __init__(self, *items, stream=False, **broken):
        self.items, self.calls, self.stream, self.broken = list(items), [], stream, broken

    def names(self):
        return [name for name, _ in self.calls]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer k-secret"
        body = json.loads(request.content)
        if "id" not in body:
            return httpx.Response(202)
        out = {"protocolVersion": "2025-06-18"}
        if body["method"] == "tools/call":
            name, args = body["params"]["name"], body["params"]["arguments"]
            self.calls.append((name, args))
            if self.broken.get(name):
                return self.broken[name].pop(0)
            if name == "endpoint_inbox_next":
                if not self.items:
                    await asyncio.sleep(0.01)
                out = {"structuredContent": {"item": self.items.pop(0) if self.items else None}}
            else:
                out = {"structuredContent": {"status": "accepted"}}
        answer = {"jsonrpc": "2.0", "id": body["id"], "result": out}
        if self.stream:
            text = f"event: message\ndata: {json.dumps(answer)}\n\n"
            return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=answer)


def relay(inbox) -> Relay:
    return Relay("k-secret", "https://sim.example/relay", httpx.MockTransport(inbox))


async def served(inbox, answer, until) -> list[str]:
    said = []
    task = asyncio.create_task(Serve(relay(inbox), answer, said.append, retry_s=0.001).run())
    for _ in range(300):
        if until():
            break
        await asyncio.sleep(0.01)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert until(), (inbox.calls[-5:], said[-5:])
    return said


@pytest.mark.parametrize("stream", [False, True])
async def test_each_item_is_answered_under_its_message_id(stream):
    inbox = Inbox(
        {"message_id": "m-1", "tool": "status"}, {"message_id": "m-2", "tool": "stop"}, stream=stream
    )

    async def answer(item):
        return {"output": {"was": item["tool"]}}

    await served(inbox, answer, lambda: inbox.names().count("endpoint_reply") == 2)
    replies = [args for name, args in inbox.calls if name == "endpoint_reply"]
    assert {"message_id": "m-1", "output": {"was": "status"}} in replies
    assert "endpoint_inbox_ack" not in inbox.names(), "so that it comes again when we die with it"


async def test_an_item_that_comes_again_while_we_work_on_it_is_not_begun_twice():
    begun, inbox = [], Inbox({"message_id": "m-1"}, {"message_id": "m-1"})

    async def answer(item):
        begun.append(item)
        await asyncio.sleep(0.1)
        return {"output": {}}

    await served(inbox, answer, lambda: "endpoint_reply" in inbox.names())
    assert len(begun) == 1


async def test_what_the_relay_gets_wrong_is_waited_out():
    empty = httpx.Response(200, text="", headers={"content-type": "text/event-stream"})
    polls = [httpx.Response(502), httpx.Response(200, text="<html>"), empty, httpx.Response(401)]
    inbox = Inbox({"message_id": "m-1"}, endpoint_inbox_next=polls, endpoint_reply=[httpx.Response(503)])

    async def answer(item):
        return {"output": {}}

    said = await served(inbox, answer, lambda: inbox.names().count("endpoint_reply") == 2)
    assert len(said) == 5 and any("401" in line for line in said)
    assert not any("k-secret" in line for line in said)


async def test_an_answer_that_is_too_large_is_told_instead_of_lost():
    inbox = Inbox()
    await relay(inbox).reply("m-1", {"output": {"text": "x" * MAX_REPLY_BYTES}})
    assert inbox.calls == [("endpoint_reply", {"message_id": "m-1", "error": {"code": "answer_too_large"}})]


@pytest.mark.req("ONCE-08")
@pytest.mark.parametrize(
    "body, known",
    [
        ({"ok": True, "data": {"id": 1}, "error": None}, {"id": 1}),
        ({"status": "ok", "tool": "t", "response": {"id": 1}}, {"id": 1}),
        ({"ok": True, "data": {"status": "ok", "tool": "t", "response": {"id": 1}}}, {"id": 1}),
        ({"ok": True, "data": {"status": "ok", "replayed": True, "response": {"id": 1}}}, {"id": 1}),
        ({"id": 1, "status": "queued"}, {"id": 1, "status": "queued"}),
        ({"ok": False, "error": {"code": "slot_taken", "message": "no"}, "data": None}, "slot_taken"),
        ({"status": "error", "tool": "t", "response": {"error": "not_allowed"}}, "not_allowed"),
        ({"error": "service_unavailable", "status": 503}, None),
        ({"error": "odd_word", "status": 500}, None),
        ({"status": "unavailable", "tool": "t", "response": {}}, None),
        ({"ok": False, "error": {"code": "internal_error"}, "data": None}, None),
        (["a list"], None),
    ],
)
def test_a_clear_no_is_told_from_an_answer_that_leaves_it_open(body, known):
    """None: the service may have done it, so it counts as unknown and never as refused."""
    if isinstance(known, dict):
        assert unwrap("t", body) == known
        return
    with pytest.raises(Refused if known else CallUnknown) as e:
        unwrap("t", body)
    assert known is None or (e.value.code == known and isinstance(e.value, CallFailed))


async def test_a_lost_session_is_opened_again():
    opened = []

    def server(request):
        body = json.loads(request.content)
        if body["method"] == "initialize":
            opened.append(1)
            more = {"mcp-session-id": f"s-{len(opened)}"}
            return httpx.Response(200, json={"id": body["id"], "result": {}}, headers=more)
        if "id" not in body:
            return httpx.Response(202)
        lost = request.headers.get("mcp-session-id") == "s-1" and len(opened) == 1
        if lost and body["method"] == "tools/list":
            return httpx.Response(404)
        return httpx.Response(200, json={"id": body["id"], "result": {"tools": [{"name": "a"}]}})

    mcp = Mcp("https://w.example/mcp", "t", transport=httpx.MockTransport(server))
    with pytest.raises(CallUnknown, match="404"):
        await mcp.tools()
    assert await mcp.tools() == [{"name": "a"}] and len(opened) == 2


def test_a_secret_is_hidden_wherever_it_stands(tmp_path):
    shown = json.dumps(hide({"a": ["swrelay.v1.ab.cd"], "note": "use Bearer xyz", "tokens": {"mail": "t0k"}}))
    assert not any(s in shown for s in ("ab.cd", "xyz", "t0k"))
    assert "t0k" not in json.dumps(hide({"access_token": "t0k", "run_token": ["t0k"]}))
    for n in range(2):
        keep(tmp_path, "mail.received", {"from": "dana@x.example", "n": [n]}, whole=False)
    [file] = tmp_path.iterdir()
    assert json.loads(file.read_text(encoding="utf-8")) == {"from": "<text, 14 characters>", "n": ["int"]}
