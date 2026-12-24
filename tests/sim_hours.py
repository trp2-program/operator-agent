"""A stand-in for Sim Hours: its relay, and a world whose tools have names of their own."""

import asyncio
import itertools
import json
import time

import httpx

from operator_agent.connectors.base import CallFailed
from operator_agent.connectors.ours import sandbox
from operator_agent.core.store import Store
from simhours.__main__ import connect
from simhours.door import Door
from simhours.relay import Relay, Serve
from simhours.session import Session
from simhours.world import Names, World

NAMES = Names.model_validate(
    {
        "calls": {
            "mail.send": {
                "tool": "post_letter",
                "args": {"recipient": "{to}", "words": "{text}", "answers": "{in_reply_to}"},
                "key": "once",
                "gives": {"id": "letter.no"},
            },
            "mail.sent": {
                "tool": "find_letter",
                "args": {"once": "{ref}"},
                "gives": {"id": "letter.no"},
                "absent": ["no_such_letter"],
            },
            "calendar.slots": {"tool": "open_hours", "args": {"from": "{ref}"}, "gives": {"slots": "free"}},
            "calendar.book": {"tool": "reserve", "args": {"guest": "{with}", "at": "{slot}"}, "key": "once"},
            "delivery.submit_order": {
                "tool": "commission",
                "args": {"job": "{order_id}", "for": "{client_name}", "wish": "{request_text}"},
                "key": "once",
            },
            "delivery.order_status": {
                "tool": "progress",
                "args": {"job": "{ref}"},
                "gives": {"id": "job", "state": "stage"},
                "absent": ["no_such_job"],
            },
            "owner.notify": {
                "tool": "tell",
                "args": {"title": "{subject}", "words": "{text}"},
                "key": "once",
            },
            "owner.ask": {
                "tool": "may_i",
                "args": {"title": "{subject}", "why": "{text}", "what": "{what}"},
                "key": "once",
                "gives": {"id": "ticket"},
            },
        },
        "wakes": ["tick", "call.updated", "delivery.updated"],
        "mail": {"mail.received": {"from": "writer.address", "text": "words", "id": "no"}},
        "decisions": {
            "approval.decided": {
                "ref": "ticket",
                "said": "answer",
                "yes": ["fine"],
                "no": ["no"],
                "note": "why",
            }
        },
    }
)


class SimHours:
    """One HTTP server with two doors. Everything it saw is kept for the test to read."""

    KEY, TOKEN, WORLD = "relay-key", "world-token", "https://world.10academy.org/mcp"

    def __init__(self, folder, run="run-1"):
        self.run, self.records = run, None
        self.now = "2027-01-04T09:00:00"
        self.services = sandbox(folder / "world.db", lambda: self.now)
        self.inbox, self.ids = asyncio.Queue(), itertools.count(1)
        self.replies, self.offered = {}, {}
        self.asked, self.calls = [], []
        self.heard = 0  # requests to the world, whoever let them in
        self.lose = 0  # how many answers of the world get lost after it acted

    # what Sim Hours does
    async def offer(self, tool, args, *, run="same", message=None, deadline_s=60, kind="call") -> dict:
        """Offers an item and waits for the reply to it."""
        message = message or f"m-{next(self.ids)}"
        item = {"message_id": message, "run_id": self.run if run == "same" else run, "kind": kind}
        item |= {"tool": tool, "args": args, "deadline_ms": int((time.time() + deadline_s) * 1000)}
        self.offered[message] = item
        self.replies.setdefault(message, asyncio.get_running_loop().create_future())
        self.inbox.put_nowait(item)
        return await asyncio.wait_for(asyncio.shield(self.replies[message]), 30)

    async def ask(self, tool, args=None, **more) -> dict:
        answer = await self.offer(tool, args or {}, **more)
        assert "output" in answer, answer
        return answer["output"]

    def envelope(self, url=WORLD, **changes) -> dict:
        world = {"mcp_url": url, "operator_token": self.TOKEN, "expires_at": "2099-01-01T00:00:00Z"}
        start = {"run_id": self.run, "client_name": "Harness Changes", "brief": "Sell.", "world": world}
        return (
            start
            | {"goal": {"text": "Book calls", "measure": "calls"}, "virtual_now": f"{self.now}Z"}
            | changes
        )

    async def start(self, **changes) -> dict:
        return await self.ask("start_session", self.envelope(**changes))

    async def event(self, event_id, kind="tick", at=None, payload=None, **more) -> dict:
        self.now = at or self.now
        event = {"event_id": event_id, "kind": kind, "virtual_now": f"{self.now}Z", "payload": payload or {}}
        return await self.ask("deliver", event, **more)

    def offer_again(self):
        """What nobody answered is handed out again, under its old message id."""
        for message, reply in self.replies.items():
            if not reply.done():
                self.inbox.put_nowait(self.offered[message])

    # what answers over HTTP
    async def handle(self, request: httpx.Request) -> httpx.Response:
        relay = "relay" in request.url.path
        self.heard += not relay
        if request.headers["authorization"] != f"Bearer {self.KEY if relay else self.TOKEN}":
            return httpx.Response(401)
        body = json.loads(request.content)
        if "id" not in body:
            return httpx.Response(202)
        result = {"protocolVersion": "2025-06-18"}
        if body["method"] == "tools/list":
            result = {"tools": [{"name": c.tool, "inputSchema": {}} for c in NAMES.calls.values()]}
        if body["method"] == "tools/call":
            name, args = body["params"]["name"], body["params"]["arguments"]
            answer = await (self._relay if relay else self._world)(name, args)
            if isinstance(answer, httpx.Response):
                return answer
            result = {"structuredContent": answer}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    async def _relay(self, name, args):
        if name == "endpoint_inbox_next":
            return {"item": await self.inbox.get()}
        waits = self.replies[args.pop("message_id")]
        if waits.done():
            return {"status": "duplicate"}
        waits.set_result(args)
        return {"status": "accepted"}

    async def _world(self, name, args):
        self.calls.append((name, args))
        try:
            answer = {"ok": True, "data": await self._act(name, args), "error": None}
        except CallFailed as e:
            return {"ok": False, "data": None, "error": {"code": str(e), "message": ""}}
        if self.lose:
            self.lose -= 1
            return {"error": "service_unavailable", "status": 503}
        return answer

    async def _act(self, name, args):
        mail, calendar, delivery, owner = (
            self.services[s] for s in ("mail", "calendar", "delivery", "owner")
        )
        once = args.get("once")
        if name == "post_letter":
            letter = {"to": args["recipient"], "text": args["words"]}
            letter |= {"in_reply_to": args["answers"]} if "answers" in args else {}
            done = await mail.call("send", letter, once)
            return {"letter": {"no": done["id"]}}
        if name == "find_letter":
            if not (found := await mail.read("sent", once)):
                raise CallFailed("no_such_letter")
            return {"letter": {"no": found["id"]}}
        if name == "open_hours":
            free = await calendar.read("slots", args["from"].removesuffix("Z"))
            return {"free": [f"{s}Z" for s in free["slots"]]}
        if name == "reserve":
            return await calendar.call(
                "book", {"with": args["guest"], "slot": args["at"].removesuffix("Z")}, once
            )
        if name == "commission":
            order = {
                "order_id": args["job"],
                "run_id": self.run,
                "kind": "new_product",
                "channel": "factory-v1",
            }
            order |= {"client_name": args["for"], "request_text": args["wish"]}
            return await delivery.call("submit_order", order, once)
        if name == "progress":
            if not (found := await delivery.read("order_status", args["job"])):
                raise CallFailed("no_such_job")
            return {"job": found["id"], "stage": found["state"]}
        if name == "may_i":
            if once not in [a["once"] for a in self.asked]:
                self.asked.append(args | {"ticket": f"T-{len(self.asked) + 1}"})
            return {"ticket": next(a["ticket"] for a in self.asked if a["once"] == once)}
        return await owner.call("notify", args, once)

    def mails(self) -> list[tuple]:
        return [(m["to"], m["text"]) for m in self.services["mail"].all()]


class Agent:
    """Our side as one process: door, relay loop and session. close is a clean end, die is a crash."""

    def __init__(self, sim: SimHours, folder, pool, *, fill=None, look=False, checkpointer=None):
        self.sim, self.folder, self.pool, self.fill, self.said = sim, folder, pool, fill, []
        web = httpx.MockTransport(sim.handle)
        self.relay = Relay(sim.KEY, "https://sim.10academy.org/relay", web)
        self.saver, self.web = checkpointer, web
        begin = None if look else self._begin
        self.door = Door(folder, self._connect, begin, version="abc1234", tell=self.said.append)
        serve = Serve(self.relay, self.door.answer, self.said.append, retry_s=0.01)
        self.task = asyncio.create_task(self.door.run(serve.run(), f"door-{id(self)}", ttl_s=0.6))

    def _connect(self, start) -> World:
        return connect(start, self.web)

    def _begin(self, place, start, world) -> Session:
        more = {"checkpointer": self.saver, "fill": self.fill, "again_s": 0.05, "ttl_s": 0.6}
        began = start["virtual_now"]
        return Session(place, start["run_id"], began, world, NAMES, self.pool, tell=self.said.append, **more)

    @property
    def session(self) -> Session:
        return self.door.sessions[self.sim.run]

    async def die(self):
        """Stops at once. Its leases stay behind, as after a kill."""
        Store.release, release = (lambda *a: None), Store.release
        try:
            await self.close()
        finally:
            Store.release = release

    async def close(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
