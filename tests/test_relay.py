import json

import httpx
import pytest

from operator_agent.connectors.relay import Relay, RelayError
from scripts.record_contract import ANSWERS, hide, record

ITEM = {
    "message_id": "m-1",
    "kind": "call",
    "tool": "start_session",
    "args": {
        "goal": "Sell",
        "mcp": {"url": "https://x.example", "headers": {"Authorization": "Bearer abc"}},
        "token_expires_at": "2026-12-25",
    },
}


class Inbox:
    def __init__(self, *items, stream=False, status=200):
        self.items, self.calls, self.stream, self.status = list(items), [], stream, status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        name, args = body["params"]["name"], body["params"]["arguments"]
        self.calls.append((name, args, request.headers["authorization"]))
        if name == "endpoint_inbox_next":
            out = {"item": self.items.pop(0) if self.items else None}
        else:
            out = {"status": "accepted"} if name == "endpoint_reply" else {"acked": True}
        answer = {"jsonrpc": "2.0", "id": body["id"], "result": {"structuredContent": out}}
        if self.stream:
            text = f"event: message\ndata: {json.dumps(answer)}\n\n"
            return httpx.Response(self.status, text=text, headers={"content-type": "text/event-stream"})
        return httpx.Response(self.status, json=answer)


@pytest.mark.parametrize("stream", [False, True])
async def test_each_call_is_acknowledged_answered_and_saved_without_its_tokens(tmp_path, stream):
    inbox = Inbox(None, ITEM, stream=stream)
    relay = Relay("k", transport=httpx.MockTransport(inbox))
    await record(relay, tmp_path, ANSWERS, seen=1, tell=lambda line: None)
    names = [c[0] for c in inbox.calls]
    assert names == ["endpoint_inbox_next"] * 2 + ["endpoint_inbox_ack", "endpoint_reply"]
    assert inbox.calls[-1][1] == {"message_id": "m-1", "output": {"accepted": True}}
    assert {c[2] for c in inbox.calls} == {"Bearer k"}
    [saved] = tmp_path.glob("*.json")
    text = saved.read_text(encoding="utf-8")
    assert "abc" not in text and json.loads(text)["item"]["args"]["goal"] == "Sell"
    assert json.loads(text)["item"]["args"]["token_expires_at"] == "2026-12-25"


def test_a_secret_is_hidden_wherever_it_stands():
    shown = json.dumps(hide({"a": ["swrelay.v1.ab.cd"], "note": "use Bearer xyz", "tokens": {"mail": "t0k"}}))
    assert not any(s in shown for s in ("ab.cd", "xyz", "t0k"))
    assert "t0k" not in json.dumps(hide({"access_token": "t0k", "run_token": ["t0k"]}))


async def test_a_refusal_names_the_status_and_never_the_key():
    relay = Relay("k-secret", transport=httpx.MockTransport(Inbox(status=401)))
    with pytest.raises(RelayError, match="401") as e:
        await relay.next()
    assert "k-secret" not in str(e.value)
