"""One session's world: its tools as our connectors, by the names in world.yaml."""

import json
import re
from datetime import datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from operator_agent.connectors.base import CATALOG, CallFailed, CallUnknown, Op
from operator_agent.core.store import Store
from operator_agent.effects.request import SLOT
from operator_agent.registry.loader import Registry
from simhours.mcp import Mcp, Refused

NAMES = Path(__file__).with_name("world.yaml")
ASKS = re.compile(r"approval (\d+)")
MOMENT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
KNOWN = {f"{service}.{op}" for service, ops in CATALOG.items() for op in ops}
KNOWN |= {f"{service}.{op.read_back}" for service, ops in CATALOG.items() for op in ops.values()}
KNOWN |= {"owner.ask", "calendar.slots"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Call(Strict):
    """args: their name for each value of ours. gives: where their answer holds what we need."""

    tool: str
    args: dict[str, str | int | bool] = {}
    key: str | None = None
    gives: dict[str, str] = {"id": "id"}
    absent: list[str] = []


class Mail(Strict):
    sender: str = Field(alias="from")
    text: str
    id: str | None = None


class Decision(Strict):
    """ref: the id their tool gave us when we asked."""

    ref: str
    said: str
    yes: list[str] = Field(min_length=1)
    no: list[str] = Field(min_length=1)
    note: str | None = None


class Names(Strict):
    calls: dict[str, Call] = {}
    wakes: list[str] = []
    mail: dict[str, Mail] = {}
    decisions: dict[str, Decision] = {}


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
        self.zone = datetime.fromisoformat(began).tzinfo

    def ours(self, at: str) -> str:
        t = datetime.fromisoformat(at)
        if t.tzinfo and self.zone:
            t = t.astimezone(self.zone)
        return t.replace(tzinfo=None, microsecond=0).isoformat()

    def theirs(self, at: str) -> str:
        return datetime.fromisoformat(at).replace(tzinfo=self.zone).isoformat().replace("+00:00", "Z")


class World:
    """After a stop it calls nothing any more, whoever asks."""

    def __init__(self, mcp: Mcp, clock: Clock):
        self.mcp, self.clock, self.stopped, self.busy = mcp, clock, False, 0

    async def ask(self, call: Call, values: dict, key: str | None = None) -> dict:
        if self.stopped:
            raise CallUnknown("the session was stopped")
        args = {name: self._fill(value, values) for name, value in call.args.items()}
        args = {name: value for name, value in args.items() if value is not None}
        if call.key and key:
            args[call.key] = key
        self.busy += 1
        try:
            answer = await self.mcp.call(call.tool, **args)
        finally:
            self.busy -= 1
        got = {ours: at_path(answer, path) for ours, path in call.gives.items()}
        if gone := [ours for ours in ("id", "slots") if ours in got and got[ours] is None]:
            raise CallUnknown(f"{call.tool}: no {gone[0]} where world.yaml says")
        if "slots" in got:
            got["slots"] = [self.clock.ours(slot) for slot in got["slots"]]
        return got

    def _fill(self, value, values: dict):
        """A value that is one slot keeps its type, and is left out when there is nothing for it."""
        if not isinstance(value, str):
            return value
        if whole := SLOT.fullmatch(value):
            found = values.get(whole[1])
            return self.clock.theirs(found) if isinstance(found, str) and MOMENT.fullmatch(found) else found
        return SLOT.sub(lambda m: str(values.get(m[1]) or ""), value)


class Service:
    """One of our connectors, on the world's tools."""

    def __init__(self, name: str, world: World, names: Names, store: Store):
        self.name, self.world, self.store = name, world, store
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
        if self.name == "owner" and "ask" in self.calls and (n := ASKS.fullmatch(request["subject"])):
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
            return await self.world.ask(call, {"ref": ref, "result": self._result(ref)})
        except Refused as e:
            if e.code in call.absent:
                return None
            raise

    def _result(self, key: str):
        """The id their tool gave this send, for a world that can't search by our key."""
        item = self.store.item(key)
        return json.loads(item["result"]).get("id") if item and item["result"] else None

    def _what(self, approval: int) -> str:
        """The thing itself, because the world's owner sees nothing else of it."""
        request = json.loads(self.store.item(self.store.approval(approval)["key"])["payload"])["request"]
        return "\n".join(f"{k}: {v}" for k, v in request.items())


def services(world: World, names: Names, store: Store) -> dict:
    return {name: Service(name, world, names, store) for name in CATALOG if name != "pipeline"}
