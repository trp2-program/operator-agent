"""One heartbeat for every case: wakes what is due, handles events, sends what is ready."""

import asyncio
import inspect
import json
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path

from operator_agent import claims
from operator_agent.connectors.base import CallUnknown, Connector
from operator_agent.core.backup import back_up
from operator_agent.core.errors import Outage
from operator_agent.core.memory import close_commitment, commitments
from operator_agent.core.store import LeaseLost, Store, digest
from operator_agent.effects.dispatch import dispatch, killed, recover
from operator_agent.effects.gate import later
from operator_agent.effects.owner import remind
from operator_agent.effects.request import notify
from operator_agent.interview import wake_interviews
from operator_agent.orders import watch
from operator_agent.planning import wake_plans
from operator_agent.registry.in_use import keep_used
from operator_agent.registry.loader import Registry
from operator_agent.reports import daily, weekly

LEASE = "engine"
MAX_ATTEMPTS = 3
MAX_CRASHES = 5
MAX_ROUNDS = 50
WAITS = (Outage, CallUnknown, TimeoutError, OSError)

# Does the slow work first and returns what to write; the engine writes it with the event's own record.
Handler = Callable[[Store, Registry, dict], Awaitable[Callable[[], None] | None]]


class Engine:
    strict = False  # tests want to see a routine break

    def __init__(
        self,
        store: Store,
        load: Callable[[], Registry],
        connectors: dict[str, Connector],
        handler: Handler,
        *,
        holder: str,
        ttl_s: float = 60,
        rehearsal: bool = False,
        backups: Path | None = None,
    ):
        self.store, self.load, self.connectors, self.handler = store, load, connectors, handler
        self.holder, self.ttl_s, self.rehearsal, self.backups = holder, ttl_s, rehearsal, backups
        self.reg = keep_used(store, load())

    def _reload(self):
        try:
            self.reg = keep_used(self.store, self.load())
        except Exception as e:  # whatever is wrong with the new files, the old ones still work
            subject = f"registry {digest({'why': str(e)})[:12]}"
            notify(
                self.store, self.reg, subject, f"I kept the old registries, because the new ones fail: {e}"
            )
            return
        claims.tell(self.store, self.reg)

    def _wake_due(self):
        for case in self.store.due_cases():
            with self.store.tx():
                body = {"case": case["id"], "due": case["next_due"]}
                self.store.record_event(f"due:{case['id']}:{case['next_due']}", "follow_up.due", body)
                self.store.update_case(case["id"], next_due=None)

    def _late_promises(self):
        """A promise a day past its time is broken, and the owner hears it once."""
        for c in commitments(self.store):
            if self.store.now() >= later(c["due"], days=1):
                with self.store.tx():
                    close_commitment(self.store, c["id"], "broken", "the clock")
                    text = f"A promise to {c['person']} is late: {c['what']!r} (due {c['due'][:10]})."
                    notify(self.store, self.reg, f"late promise {c['id']}", text, person=c["person"])

    def _wanted(self, kind: str, body: dict) -> bool:
        case = self.store.case(body["case"]) if body.get("case") else None
        job = self.reg.jobs.get(case["job"] if case else body.get("job"))
        return job is not None and kind in job.triggers

    async def _handle(self, event):
        body = json.loads(event["body"])
        if not self._wanted(event["kind"], body):
            self.store.finish_event(event["id"], "done", "no job wakes on it")
            return
        begun = self.store.begin_event(event["id"])
        if begun > MAX_CRASHES:
            self._set_aside(event, begun - 1, "I stopped {n} times while I worked on it")
            return
        try:
            write = await self.handler(self.store, self.reg, {**dict(event), "body": body})
            with self.store.tx():
                if write:
                    write()
                self.store.finish_event(event["id"])
            if after := getattr(self.handler, "after", None):
                await after(self.store, event["id"])
        except LeaseLost:
            raise
        except WAITS as e:
            self._waits(event, e)
        except Exception as e:
            self._failed(event, e)

    async def _handle_all(self, events: list):
        """Companies in parallel, each company's events in order, so one company never meets two answers."""
        lanes: dict[str, list] = {}
        for event in events:
            case = json.loads(event["body"]).get("case")
            row = self.store.case(case) if case else None
            lanes.setdefault(row["subject"] if row else "", []).append(event)
        gate = asyncio.Semaphore(self.reg.owner.at_once.companies)

        async def lane(mine: list):
            async with gate:
                for event in mine:
                    if killed(self.store):
                        return
                    await self._handle(event)

        try:
            async with asyncio.TaskGroup() as working:  # when one lane has to stop, all of them do
                for mine in lanes.values():
                    working.create_task(lane(mine))
        except ExceptionGroup as e:
            raise e.exceptions[0] from None

    def _waits(self, event, error: Exception):
        why = f"{type(error).__name__}: {error}"
        with self.store.tx():
            self.store.note_event(event["id"], why)
            text = f"A service I need is not answering, so some work waits. First seen: {why}"
            notify(self.store, self.reg, f"outage {self.store.now()[:10]}", text)

    def _failed(self, event, error: Exception):
        why = f"{type(error).__name__}: {error}"
        with self.store.tx():
            tries = self.store.fail_event(event["id"], why)
            if tries >= MAX_ATTEMPTS * getattr(error, "patience", 1):
                self._set_aside(event, tries, why)

    def _set_aside(self, event, tries: int, why: str):
        with self.store.tx():
            why = why.replace("{n}", str(tries))
            self.store.finish_event(event["id"], "parked", why)
            who = json.loads(event["body"]).get("person") if event["kind"] == "message.in" else None
            sender = f" from {who}" if who else ""
            text = (
                f"I set aside a {event['kind']} event{sender} after {tries} tries: {why}."
                f" Once the cause is gone, run: operator-agent try-again {event['id']}."
            )
            if who:
                text += " Until then nothing goes to them without your yes: they may have asked us to stop."
            notify(self.store, self.reg, f"parked {event['id']} {self.store.now()}", text, person=who)

    async def _routine(self, name: str, work: Callable, *args):
        """Our own routines may break without stopping what customers wait for."""
        try:
            done = work(*args)
            if inspect.isawaitable(done):
                await done
        except (LeaseLost, sqlite3.Error):
            raise
        except Exception as e:
            if self.strict:
                raise
            why = f"{type(e).__name__}: {e}"
            text = f"Part of my routine fails, and the rest goes on: {name}, {why}"
            notify(self.store, self.reg, f"broken {name} {self.store.now()[:10]}", text)

    async def _keep_lease(self):
        while True:
            await asyncio.sleep(self.ttl_s / 3)
            self.store.acquire(LEASE, self.holder, self.ttl_s)

    async def tick(self) -> bool:
        """One heartbeat. False when another process has or took the lease, or the kill switch is on."""
        if not self.store.acquire(LEASE, self.holder, self.ttl_s) or killed(self.store):
            return False
        self.store.fence(LEASE)
        renew = asyncio.create_task(self._keep_lease())
        try:
            await self._beat()
            return True
        except LeaseLost:
            return False
        finally:
            renew.cancel()
            self.store.fence(None)

    async def take_over(self, tell=lambda line: None):
        """Waits until the process that had this run before is gone."""
        while not self.store.acquire(LEASE, self.holder, self.ttl_s):
            tell("Another process has this run. Waiting until it stops.")
            await asyncio.sleep(self.ttl_s / 10)

    async def _suspects(self) -> set[int]:
        """After a crash, what was being worked on goes one by one, so only the cause is set aside."""
        begun = [e for e in self.store.pending_events() if e["begun"]]
        for event in sorted(begun, key=lambda e: e["begun"]):
            if not killed(self.store):
                await self._handle(event)
        return {e["id"] for e in begun}

    async def _beat(self):
        self._reload()
        entries, services = (self.store, self.reg), (self.store, self.reg, self.connectors)
        await recover(*services)
        await self._routine("reminders", remind, *entries)
        await self._routine("due cases", self._wake_due)
        await self._routine("interviews", wake_interviews, *services)
        await self._routine("plans", wake_plans, *entries)
        await self._routine("orders", watch, *services)
        await self._routine("promises", self._late_promises)
        await self._routine("weekly report", weekly, *entries)
        await self._routine("daily brief", daily, *entries)
        if clean := getattr(self.handler, "clean", None):
            await self._routine("erasing", clean, self.store)
        if self.backups:
            await self._routine("backup", back_up, self.store, self.backups)
        tried = await self._suspects()
        for _ in range(MAX_ROUNDS):
            events = [e for e in self.store.pending_events() if e["id"] not in tried]
            # What the owner's people know comes first; everything else may depend on it.
            events = [e for e in events if e["kind"] == "interview.due"] or events
            tried |= {e["id"] for e in events}
            await self._handle_all(events)
            if killed(self.store):
                return
            self._reload()
            if not await dispatch(self.store, self.reg, self.connectors, self.rehearsal) and not events:
                break
