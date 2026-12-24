"""One heartbeat for every case: wakes what is due, handles events, sends what is ready."""

import asyncio
import json
from collections.abc import Awaitable, Callable

from operator_agent import claims
from operator_agent.connectors.base import CallUnknown, Connector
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
MAX_ROUNDS = 50
WAITS = (Outage, CallUnknown, TimeoutError, OSError)

# Does the slow work first and returns what to write; the engine writes it with the event's own record.
Handler = Callable[[Store, Registry, dict], Awaitable[Callable[[], None] | None]]


class Engine:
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
    ):
        self.store, self.load, self.connectors, self.handler = store, load, connectors, handler
        self.holder, self.ttl_s, self.rehearsal = holder, ttl_s, rehearsal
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
                self.store.finish_event(event["id"], "parked", why)
                text = f"I set aside a {event['kind']} event after {tries} tries: {why}"
                notify(self.store, self.reg, f"parked {event['id']}", text)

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

    async def _beat(self):
        self._reload()
        await recover(self.store, self.reg, self.connectors)
        remind(self.store, self.reg)
        self._wake_due()
        wake_interviews(self.store, self.reg, self.connectors)
        wake_plans(self.store, self.reg)
        await watch(self.store, self.reg, self.connectors)
        self._late_promises()
        weekly(self.store, self.reg)
        daily(self.store, self.reg)
        if clean := getattr(self.handler, "clean", None):
            await clean(self.store)
        tried: set[int] = set()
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
