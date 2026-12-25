"""The five tools of the operator contract. Every first answer is kept, so a repeat gets the same one."""

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

from operator_agent.connectors.base import CallFailed, CallUnknown
from operator_agent.core.store import LeaseLost, Store, digest
from simhours import seen
from simhours.session import Session
from simhours.world import World

ABOUT = {"contract": "operator", "contract_version": "1", "name": "operator-agent"}
KEYS = {"start_session": "run_id", "deliver": "event_id", "stop": "stop_id"}
LEASE = "door"
DEADLINE_S = 60
SPARE_S = 12  # for the answer's own way, and one hung attempt
SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")

Connect = Callable[[dict], World]
Begin = Callable[[Path, dict, World], Session]


class BadCall(Exception):
    pass


def _over(expires_at: str | None) -> bool:
    try:
        return bool(expires_at) and datetime.fromisoformat(expires_at) < datetime.now(UTC)
    except (TypeError, ValueError):
        return False


def _without_token(start: dict) -> dict:
    return start | {"world": start["world"] | {"operator_token": ""}}


def _as_event(item: dict) -> dict:
    data = (item.get("body") or {}).get("data") or {}
    return {"event_id": item["webhook_id"], "kind": item["type"], "payload": data}


class Door:
    """connect: reaches a run's world. begin: opens its session; without it we only look and record.

    A contract check names a world that isn't on the web. It gets proper answers and starts nothing.
    """

    def __init__(self, folder: Path, connect: Connect, begin: Begin | None, *, version: str, tell=print):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.connect, self.begin = folder, connect, begin
        self.version, self.tell = version, tell
        self.kept = Store(folder / "door.db", "door")
        self.kept.start_clock("1970-01-01T00:00:00")
        self.sessions: dict[str, Session | None] = {}
        self.current: str | None = None
        self._checks: dict[str, dict] = {}
        self._working: dict[str, asyncio.Task] = {}
        self._group: asyncio.TaskGroup | None = None

    async def run(self, serve: Awaitable, holder: str, ttl_s: float = 30):
        """Until it is stopped, or another process took over. Sessions a crash left open go on first."""
        while not self.kept.acquire(LEASE, holder, ttl_s):
            self.tell("Another process answers Sim Hours. Waiting until it stops.")
            await asyncio.sleep(ttl_s / 10)
        try:
            async with asyncio.TaskGroup() as self._group:
                self._group.create_task(self._keep(holder, ttl_s))
                for file in sorted(self.folder.glob("*/start.json"), key=lambda f: f.stat().st_mtime):
                    start = json.loads(file.read_text(encoding="utf-8"))
                    if _over(start["world"].get("expires_at")):
                        self._save(_without_token(start))
                    elif start.get("answered") and self._worked_on(file.parent):
                        self.current = start["run_id"]
                        self._open(start, self.connect(start))
                self._group.create_task(serve)
        finally:
            for session in filter(None, self.sessions.values()):
                session.close()
            self.kept.release(LEASE, holder)
            self.kept.close()

    @staticmethod
    def _worked_on(place: Path) -> bool:
        """A run that was only looked at has no records to go on with."""
        return (place / "records.db").exists()

    async def _keep(self, holder: str, ttl_s: float):
        while True:
            await asyncio.sleep(ttl_s / 3)
            if not self.kept.acquire(LEASE, holder, ttl_s):
                raise LeaseLost("another process answers Sim Hours now")

    async def answer(self, item: dict) -> dict:
        """One item of the relay, as {output} or {error}. Nothing a caller sends may end the loop."""
        if item.get("kind") not in (None, "call", "health"):
            seen.keep(self._place(item.get("run_id")), f"relay.{item['kind']}", item, whole=True)
        tool, args = item.get("tool") or "describe", item.get("args") or {}
        if item.get("kind") == "webhook":  # the world's own services tell us something, such as a decision
            tool, args = "deliver", _as_event(item)
        try:
            return {"output": await self.call(tool, args, item.get("run_id"), item.get("deadline_ms"))}
        except (BadCall, KeyError, TypeError, ValueError) as e:
            self.tell(f"!! {tool} was refused: {type(e).__name__}: {e}")
            return {"error": {"code": "invalid_call"}}
        except Exception as e:
            self.tell(f"!! {tool} broke: {type(e).__name__}: {e}")
            return {"error": {"code": "internal_error"}}

    async def call(self, tool: str, args: dict, run: str | None = None, deadline_ms: int | None = None):
        if tool == "describe":
            return ABOUT | {"version": self.version}
        if tool == "status":
            return {"state": self._state(self._run_of(run))}
        if tool not in KEYS:
            raise BadCall(f"the contract has no tool {tool}")
        key = args[KEYS[tool]]
        if not isinstance(key, str) or not key:
            raise BadCall(f"{tool} without a {KEYS[tool]}")
        run = key if tool == "start_session" else self._run_of(run)
        slot = f"{tool}:{run}:{key}"
        if (first := self._first(slot)) is not None:
            return first
        if slot not in self._working:
            left = deadline_ms / 1000 - time.time() if deadline_ms else DEADLINE_S
            work = self._work(tool, slot, args, run, min(max(left - SPARE_S, 1), DEADLINE_S - SPARE_S))
            self._working[slot] = asyncio.create_task(work)
            self._working[slot].add_done_callback(lambda done: self._working.pop(slot, None))
        return await asyncio.shield(self._working[slot])

    def _run_of(self, run: str | None) -> str | None:
        """An item names its run. Without one, or in a check, it is about the session started last."""
        if run in self.sessions:
            return run
        return self.current if run is None or (self.current and self._is_check(self.current)) else None

    def _first(self, slot: str) -> dict | None:
        row = self.kept.event_from(slot)
        return json.loads(row["body"]) if row else self._checks.get(slot)

    async def _work(self, tool: str, slot: str, args: dict, run: str | None, budget_s: float) -> dict:
        if tool == "start_session":
            answer = await self._start(args, budget_s)
        else:
            session = self.sessions.get(run) if run else None
            seen.keep(self._place(run), str(args.get("kind") or tool), args, whole=session is None)
            answer = await getattr(self, f"_{tool}")(session, args, budget_s)
            if tool == "stop" and not self._is_check(run):
                file = self._place(run).parent / "start.json"
                self._save(_without_token(json.loads(file.read_text(encoding="utf-8"))))
        if run in self.sessions and not self._is_check(run):
            self.kept.record_event(slot, "answer", answer)
        else:
            self._checks[slot] = answer
        return answer

    def _place(self, run: str | None) -> Path:
        """A run's folder, by its id when that is a plain name."""
        name = run or "none"
        return self.folder / (name if SAFE.fullmatch(name) else digest({"run": name})[:32]) / "seen"

    def _is_check(self, run: str | None) -> bool:
        return not (self._place(run).parent / "start.json").exists()

    async def _start(self, args: dict, budget_s: float) -> dict:
        run, world = args["run_id"], args["world"]
        seen.keep(self._place(run), "start_session", args, whole=True)
        if not str(world["mcp_url"]).startswith("https://"):
            self.sessions[run], self.current = None, run
            self.tell("A contract check, so nothing is started.")
            return {"accepted": True}
        world = self.connect(args)  # refuses a world that isn't Sim Hours, before its token is kept
        self._save(args)
        self._open(args, world)
        self.current = run
        self._save(args | {"answered": True})
        self.tell(f"Session {run} is open.")
        if session := self.sessions[run]:
            await session.ready(budget_s)
        return {"accepted": True}

    def _open(self, start: dict, world: World):
        """Called again for a run that is open, as after a lost answer, it does nothing."""
        run = start["run_id"]
        if run in self.sessions:
            return
        folder = self._place(run).parent
        self.sessions[run] = session = self.begin(folder, start, world) if self.begin else None
        if start["world"]["operator_token"]:
            self._group.create_task(self._list_tools(world, folder))
        if session:
            self._group.create_task(session.work())

    async def _list_tools(self, world: World, folder: Path):
        """What this world offers, for whoever fills in world.yaml."""
        try:
            tools = await world.mcp.tools()
        except (CallFailed, CallUnknown) as e:
            self.tell(f"The world didn't list its tools: {e}")
            return
        seen.keep(folder / "seen", "tools", tools, whole=True)
        self.tell(f"The world offers: {', '.join(sorted(str(t.get('name')) for t in tools))}")

    def _save(self, start: dict):
        """Holds the world's token, so that a restart can go on. A stop removes it."""
        file = self._place(start["run_id"]).parent / "start.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        new = file.with_suffix(".new")
        new.write_text(json.dumps(start), encoding="utf-8")
        new.replace(file)

    async def _deliver(self, session: Session | None, args: dict, budget_s: float) -> dict:
        if session is None:
            return {"event_id": args["event_id"], "status": "ignored"}
        status = await session.take(args, budget_s)
        return {"event_id": args["event_id"], "status": status, "summary": session.summary()}

    async def _stop(self, session: Session | None, args: dict, budget_s: float) -> dict:
        still_open = await session.stop(str(args.get("reason") or "")) if session else 0
        return {"stopped": True, "open_actions": still_open}

    def _state(self, run: str | None) -> str:
        session = self.sessions.get(run) if run else None
        return session.state() if session else "idle"
