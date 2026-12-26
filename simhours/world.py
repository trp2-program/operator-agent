"""One session's world: its tools as our connectors, by the names in world.yaml."""

import asyncio
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from operator_agent.connectors.base import CATALOG, CallFailed, CallUnknown, Op
from operator_agent.core.store import Store
from operator_agent.effects.request import SLOT
from operator_agent.registry.loader import Registry
from simhours.mcp import Mcp, Refused

NAMES = Path(__file__).with_name("world.yaml")
QUICK_S = 5  # a lost answer that took longer may still be worked on there, so it isn't asked for again
ASKS = re.compile(r"approval (\d+)")
MOMENT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
DAY_SLOT = re.compile(r"(?:^|[-_])d(?:ay)?[-_]?(\d+)[-_T](\d\d):?(\d\d)$", re.I)  # such as x-d3-1000
KNOWN = {f"{service}.{op}" for service, ops in CATALOG.items() for op in ops}
KNOWN |= {f"{service}.{op.read_back}" for service, ops in CATALOG.items() for op in ops.values()}
KNOWN |= {"owner.ask", "calendar.slots"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Call(Strict):
    """args: their name for each value of ours. gives: where their answer holds what we need.

    no: answers that are a refusal although the call went through. means: our word for theirs.
    most: how many characters a value of theirs may have.
    """

    tool: str
    args: dict[str, str | int | bool | list | dict] = {}
    key: str | None = None
    gives: dict[str, str] = {"id": "id"}
    absent: list[str] = []
    no: dict[str, list[str | bool]] = {}
    means: dict[str, dict[str, str]] = {}
    most: dict[str, int] = {}


class Mail(Strict):
    sender: str = Field(alias="from")
    text: str
    id: str | None = None
    subject: str | None = None


class Decision(Strict):
    """ref: the id their tool gave us when we asked."""

    ref: str
    said: str
    yes: list[str] = Field(min_length=1)
    no: list[str] = Field(min_length=1)
    note: str | None = None


class Chat(Strict):
    """What somebody writes in the owner's team chat."""

    sender: str = Field(alias="from")
    text: str


class Names(Strict):
    calls: dict[str, Call] = {}
    wakes: list[str] = []
    mail: dict[str, Mail] = {}
    decisions: dict[str, Decision] = {}
    changes: list[str] = []
    chat: dict[str, Chat] = {}


class BadNames(Exception):
    pass


def read_names(path: Path = NAMES) -> Names:
    try:
        names = Names.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (ValidationError, yaml.YAMLError) as e:
        raise BadNames(f"{path.name}: {e}") from e
    if unknown := names.calls.keys() - KNOWN:
        raise BadNames(f"{path.name}: nothing of ours is called {', '.join(sorted(unknown))}")
    return names


def missing(names: Names, reg: Registry) -> list[str]:
    """What the live jobs need from a world and world.yaml has no name for."""
    need = {"mail.send", "calendar.book", "calendar.slots", "owner.notify", "owner.ask"}
    need |= {f"{e.connector}.{e.operation}" for e in reg.effects.values() if e.action == "place_order"}
    gaps = sorted(need - names.calls.keys())
    return gaps + ([] if names.mail else ["mail"]) + ([] if names.decisions else ["decisions"])


def at_path(body, path: str):
    """What stands at a.b.0.c, or None."""
    for part in path.split("."):
        if isinstance(body, list) and part.isdigit() and int(part) < len(body):
            body = body[int(part)]
        else:
            body = body.get(part) if isinstance(body, dict) else None
    return body


class Clock:
    """Our records keep local time without a zone: the zone in which the session began."""

    def __init__(self, began: str):
        self.began = datetime.fromisoformat(began)
        self.zone = self.began.tzinfo
        self.start = self.ours(began)

    def ours(self, at: str) -> str:
        t = datetime.fromisoformat(at)
        if t.tzinfo and self.zone:
            t = t.astimezone(self.zone)
        return t.replace(tzinfo=None, microsecond=0).isoformat()

    def theirs(self, at: str) -> str:
        return datetime.fromisoformat(at).replace(tzinfo=self.zone).isoformat().replace("+00:00", "Z")

    def after(self, origin: str, ms: int) -> str:
        """Our time so many milliseconds after a moment of theirs."""
        return self.ours((datetime.fromisoformat(origin) + timedelta(milliseconds=ms)).isoformat())

    def slot(self, name: str) -> str | None:
        """When a slot of theirs is: a moment, or a day counted from the start with its hour."""
        if day := DAY_SLOT.search(name):
            hour, minute = int(day[2]), int(day[3])
            if hour > 23 or minute > 59:
                return None
            at = (self.began + timedelta(days=int(day[1]))).replace(hour=hour, minute=minute, second=0)
            return self.ours(at.isoformat())
        try:
            return self.ours(name)
        except ValueError:
            return None


class World:
    """After a stop it calls nothing any more, whoever asks."""

    def __init__(self, mcp: Mcp, clock: Clock):
        self.mcp, self.clock, self.stopped, self.busy = mcp, clock, False, 0
        self.slots: dict[str, str] = {}  # their name for each time they told us
        self.waits: tuple[float, ...] = ()  # before asking again when an answer got lost
        self._down = 0.0  # until then nothing is asked twice, because it was all for nothing just now

    async def use(self, tool: str, **args) -> dict:
        if self.stopped:
            raise CallUnknown("the session was stopped")
        self.busy += 1
        try:
            return await self._patiently(tool, args)
        finally:
            self.busy -= 1

    async def _patiently(self, tool: str, args: dict) -> dict:
        """Only for a world that takes a key with every write, so the same call again can't act twice."""
        for wait in self.waits if time.monotonic() > self._down else ():
            began = time.monotonic()
            try:
                return await self.mcp.call(tool, **args)
            except CallUnknown:
                if time.monotonic() - began > QUICK_S:
                    raise
                await asyncio.sleep(wait)
                if self.stopped:
                    raise
        try:
            return await self.mcp.call(tool, **args)
        except CallUnknown:
            self._down = time.monotonic() + sum(self.waits)
            raise

    async def ask(self, call: Call, values: dict, key: str | None = None) -> dict:
        args = {name: self._fill(value, values) for name, value in call.args.items()}
        args = {name: value for name, value in args.items() if value is not None}
        args |= {name: args[name][:most] for name, most in call.most.items() if name in args}
        if call.key and key:
            args[call.key] = key
        answer = await self.use(call.tool, **args)
        for path, words in call.no.items():
            if (said := at_path(answer, path)) in words:
                raise Refused(call.tool, str(said), json.dumps(answer))
        got = {ours: at_path(answer, path) for ours, path in call.gives.items()}
        got |= {ours: words.get(got[ours], got[ours]) for ours, words in call.means.items() if ours in got}
        if gone := [ours for ours in ("id", "slots") if ours in got and got[ours] is None]:
            raise CallUnknown(f"{call.tool}: no {gone[0]} where world.yaml says")
        if "slots" in got:
            self.slots = {at: slot for slot in got["slots"] if (at := self.clock.slot(slot))}
            got["slots"] = sorted(self.slots)
        return got

    def _fill(self, value, values: dict):
        """A value that is one slot keeps its type, and is left out when there is nothing for it."""
        if isinstance(value, dict):
            return {name: self._fill(part, values) for name, part in value.items()}
        if isinstance(value, list):
            return [self._fill(part, values) for part in value]
        if not isinstance(value, str):
            return value
        if whole := SLOT.fullmatch(value):
            found = values.get(whole[1])
            if isinstance(found, str) and MOMENT.fullmatch(found):
                return self.slots.get(found) or self.clock.theirs(found)
            return found
        return SLOT.sub(lambda m: str(values.get(m[1]) or ""), value)


class More(Protocol):
    """What only the desk of a session knows about one of our sends."""

    def values(self, key: str) -> dict: ...

    async def settled(self, approval_id: int) -> bool: ...


class Service:
    """One of our connectors, on the world's tools. more: what a world wants to know beside our request."""

    def __init__(self, name: str, world: World, names: Names, store: Store, more: More | None = None):
        self.name, self.world, self.store, self.more = name, world, store, more
        self.calls = {k.partition(".")[2]: c for k, c in names.calls.items() if k.startswith(f"{name}.")}
        self.operations = {op: self._declare(op, known) for op, known in CATALOG[name].items()}

    def _declare(self, op: str, known: Op) -> Op:
        """What we may count on here, which depends on the world and not on our sandbox."""
        used = [self.calls[c] for c in (op, "ask") if c in self.calls]
        back = known.read_back if known.read_back in self.calls else None
        return Op(
            takes_key=bool(used) and all(c.key for c in used), read_back=back, needs_host=known.needs_host
        )

    def at(self, host: str) -> "Service":
        return self

    async def call(self, operation: str, request: dict, key: str) -> dict:
        values = request | {"key": key}
        if self.more:
            values |= self.more.values(key)
        if self.name == "calendar" and "slots" in self.calls and request.get("slot") not in self.world.slots:
            await self.read("slots", self.store.now())  # after a restart we don't know their names any more
        if self.name == "owner" and "ask" in self.calls and (n := ASKS.fullmatch(request["subject"])):
            if self.more and await self.more.settled(int(n[1])):
                return {"id": f"settled {n[1]}"}
            operation, values = "ask", values | {"what": self._what(int(n[1]))}
        if operation not in self.calls:
            raise CallFailed(f"this world has nothing for {self.name}.{operation}")
        if answered := request.get("in_reply_to"):
            event = self.store.event_from(answered)
            values["in_reply_to"] = json.loads(event["body"]).get("ref") if event else None
        return await self.world.ask(self.calls[operation], values, key)

    async def read(self, operation: str, ref: str) -> dict | None:
        if operation not in self.calls:
            raise CallUnknown(f"this world can't look up {self.name}.{operation}")
        call = self.calls[operation]
        try:
            got = await self.world.ask(call, {"ref": ref, "result": self._result(ref)})
        except Refused as e:
            if e.code in call.absent:
                return None
            self.store.log("lookup.refused", {"tool": call.tool, "code": e.code, "key": ref})
            raise
        if "slots" in got:
            got["slots"] = [s for s in got["slots"] if s > self.store.now()]
        return got

    def _result(self, key: str):
        """The id their tool gave this send, for a world that can't search by our key."""
        item = self.store.item(key)
        return json.loads(item["result"]).get("id") if item and item["result"] else None

    def _what(self, approval: int) -> str:
        """The thing itself, because the world's owner sees nothing else of it."""
        request = json.loads(self.store.item(self.store.approval(approval)["key"])["payload"])["request"]
        return "\n".join(f"{k}: {v}" for k, v in request.items())


def services(world: World, names: Names, store: Store, more: More | None = None) -> dict:
    return {name: Service(name, world, names, store, more) for name in CATALOG if name != "pipeline"}
