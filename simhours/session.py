"""One run of Sim Hours: our engine on that run's clock and world."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from uuid import uuid4

from operator_agent.claims import Git, loader
from operator_agent.connectors.base import CallFailed, CallUnknown
from operator_agent.connectors.ours import SandboxService
from operator_agent.core.engine import LEASE, Engine
from operator_agent.core.inbox import receive
from operator_agent.core.store import LeaseLost, Store
from operator_agent.effects import owner
from operator_agent.effects.dispatch import killed
from operator_agent.graph import MessagePath
from simhours import entries
from simhours.desk import JOB, Desk, Staff
from simhours.world import Clock, Decision, Mail, Names, World, at_path, services

ROOT = Path(__file__).resolve().parent.parent
AGAIN_S = 20  # how soon to look again at what an outage left open
SETTLE_S = 8  # how long a stop waits for calls that are already out
PULSE_S = 25  # how often the world's clock is read while it sends nothing
ANSWER_S = 90  # somebody who is asked takes 20 seconds, and the whole market waits for it
WAITS_S = (0.5, 1, 2, 4)  # a day of a market can be over in two minutes, so its minutes are too short to wait
READY_S = 45  # how long a start waits until the owner's people were asked

Fill = Callable[[Store, World], Awaitable[None]]


class Unmapped(Exception):
    """world.yaml doesn't say what this is, and we don't guess."""


class Session:
    def __init__(
        self,
        folder: Path,
        run: str,
        began: str,
        world: World,
        names: Names,
        pool,
        *,
        checkpointer=None,
        fill: Fill | None = None,
        business: Path | None = None,
        drafts_ok: str | None = None,
        again_s: float = AGAIN_S,
        ttl_s: float = 60,
        tell=print,
    ):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.world, self.names, self.fill = folder, world, names, fill
        self.again_s, self.tell, self.clock = again_s, tell, Clock(began)
        entries.lay(ROOT / "registries", business, folder / "registries")
        self.store = Store(folder / "records.db", run)
        self.store.start_clock(self.clock.ours(began))
        world.stopped = killed(self.store)
        self.ours = SandboxService(folder / "services.db", "pipeline")
        if business:
            world.waits, world.mcp.slow = WAITS_S, {"ask_person": ANSWER_S}
        self.desk = (
            Desk(self.store, world, folder, pool, drafts_ok=drafts_ok, tell=tell) if business else None
        )
        connectors = services(world, names, self.store, self.desk) | {"pipeline": self.ours}
        connectors |= {"colleagues": Staff(self.desk)} if self.desk else {}
        kept = {"backups": folder / "backups"}
        path = MessagePath(pool, connectors, checkpointer, exports=folder / "exports", **kept)
        source = entries.Pages(folder / "pages.json") if business else Git()
        load, holder = loader(folder / "registries", source), f"door-{uuid4().hex[:8]}"
        self.engine = Engine(self.store, load, connectors, path, holder=holder, ttl_s=ttl_s, **kept)
        self.caught_up, self._asked, self._done = False, 0, 0
        self._wake, self._beaten, self._open = asyncio.Event(), asyncio.Condition(), asyncio.Event()

    def close(self):
        self.store.release(LEASE, self.engine.holder)
        self.store.close()
        self.ours.close()

    async def work(self):
        """One heartbeat after another: as soon as something came, and again while something is left open."""
        await self.engine.take_over(self.tell)
        while (self.fill or self.desk) and not killed(self.store):
            try:
                if self.fill:
                    await self.fill(self.store, self.world)
                elif not self.desk.is_open:
                    await self.desk.open()
                break
            except CallUnknown as e:
                self.tell(f"The world doesn't answer yet ({e}).")
                await asyncio.sleep(self.again_s)
        self._open.set()
        await self._catch_up()
        while True:
            self._wake.clear()
            asked = self._asked
            await self._beat()
            async with self._beaten:
                self.caught_up, self._done = True, asked
                self._beaten.notify_all()
            if self.desk and not killed(self.store) and await self.desk.talk(self.engine.reg):
                continue
            left = not killed(self.store) and (self.store.pending_events() or self.store.items("unknown"))
            left = left or (self.desk and self.desk.unfinished)
            pulse = PULSE_S if self.desk and not killed(self.store) else None
            try:
                await asyncio.wait_for(self._wake.wait(), self.again_s if left else pulse)
            except TimeoutError:
                await self._read_clock()

    async def _beat(self):
        """The engine's heartbeat, with the desk before and after it, until neither has anything new."""
        while True:
            if self.desk and not killed(self.store):
                await self.desk.before(self.engine.reg)
            if not await self.engine.tick() and not killed(self.store):
                raise LeaseLost("another process works on this session now")
            if killed(self.store):
                return
            more = self._late_answers()
            if not more and not (self.desk and await self.desk.after(self.engine.reg)):
                return

    async def _read_clock(self):
        if not self.desk or killed(self.store):
            return
        try:
            now = await self.desk.now()
        except (CallFailed, CallUnknown, KeyError, TypeError, ValueError):
            return
        if now > self.store.now():
            self.store.advance(now)

    async def ready(self, budget_s: float):
        """Until the owner's people were asked what isn't written down, or the time is over."""
        until = time.monotonic() + min(budget_s, READY_S)
        while self.desk and time.monotonic() < until:
            asked = self.store.event_from(f"interview:{JOB}")
            if asked and asked["status"] != "received":
                return
            await asyncio.sleep(0.2)

    async def take(self, event: dict, budget_s: float) -> str:
        """Writes the event down first. What isn't finished in time goes on after the answer."""
        until = time.monotonic() + budget_s
        if self.desk and not self._open.is_set():
            try:
                await asyncio.wait_for(self._open.wait(), budget_s)
            except TimeoutError:
                self.store.log("event.early", event)
                return "accepted"
        if self.desk:
            await self.desk.meet(event["event_id"], event.get("payload") or {})
        return await self._take(event, max(until - time.monotonic(), 0.01))

    async def _catch_up(self):
        """What came before we knew who is there."""
        for event in self.store.logged("event.early"):
            if self.store.event_from(event["event_id"]) is None:
                await self.desk.meet(event["event_id"], event.get("payload") or {})
                await self._take(event, 0)

    async def _take(self, event: dict, budget_s: float) -> str:
        now = event.get("virtual_now")  # a decision comes without one
        at = self.clock.ours(now) if now else self.store.now()
        kind, source = event["kind"], event["event_id"]
        if at > self.store.now():
            self.store.advance(at)
        self._asked += 1
        mine = self._asked
        self._wake.set()
        try:
            with self.store.tx():
                known = self._record(kind, source, event.get("payload") or {}, at)
        except Unmapped as why:
            self.store.log("event.unmapped", {"event": source, "kind": kind, "why": str(why)})
            self.tell(f"!! Not handled, world.yaml needs a name for it: {why}")
            return "deferred"
        if not known:
            return "ignored"
        if killed(self.store):
            return "deferred"
        try:
            async with asyncio.timeout(budget_s), self._beaten:
                await self._beaten.wait_for(lambda: self._done >= mine)
        except TimeoutError:
            return "accepted"
        row = self.store.event_from(source)
        return "deferred" if row and row["status"] != "done" else "handled"

    def _record(self, kind: str, source: str, payload: dict, at: str) -> bool:
        if kind in self.names.wakes:
            self.store.record_event(source, kind, {}, at=at)
            return True
        if kind in self.names.changes and self.desk:
            if self.store.record_event(source, kind, {}, at=at) is not None:
                self.desk.note_change(source, payload, at)
            return True
        if (chat := self.names.chat.get(kind)) and self.desk:
            sender, text = at_path(payload, chat.sender), at_path(payload, chat.text)
            if not isinstance(sender, str) or not isinstance(text, str):
                raise Unmapped(f"{kind} without {chat.sender} or {chat.text}")
            if self.store.record_event(source, kind, {}, at=at) is not None:
                self.desk.note_chat(source, sender, text, payload)
            return True
        if mail := self.names.mail.get(kind):
            sender, text = at_path(payload, mail.sender), self._text(source, payload, mail)
            if not isinstance(sender, str) or not isinstance(text, str):
                raise Unmapped(f"{kind} without {mail.sender} or {mail.text}")
            ref = at_path(payload, mail.id) if mail.id else None
            new = receive(self.store, sender, source, text, at=at, ref=ref)
            return new is not None or self.store.event_from(source) is not None
        if decision := self.names.decisions.get(kind):
            return self._decide(kind, source, decision, payload, at)
        raise Unmapped(f"a kind of event I don't know: {kind}")

    def _text(self, source: str, payload: dict, mail: Mail) -> str | None:
        """With its subject line, because that may be the only place where somebody says stop."""
        text = at_path(payload, mail.text)
        subject = at_path(payload, mail.subject) if mail.subject else None
        if not isinstance(text, str) or not isinstance(subject, str) or not subject.strip():
            return text
        if source not in {m["source"] for m in self.store.logged("mail.subject")}:
            self.store.log("mail.subject", {"source": source, "subject": subject})
        return f"{subject}\n\n{text}"

    def _decide(self, kind: str, source: str, names: Decision, payload: dict, at: str) -> bool:
        ref, said = at_path(payload, names.ref), at_path(payload, names.said)
        if ref is None or said not in [*names.yes, *names.no]:
            raise Unmapped(f"{kind} without {names.ref}, or a decision I don't know: {str(said)[:80]}")
        approval = self._asked_as(str(ref))
        if approval is None:
            early = {"ref": str(ref), "kind": kind, "source": source, "payload": payload, "at": at}
            self.store.log("decision.unknown", early)
            return False
        if self.store.record_event(source, kind, {"approval": approval}, at=at) is None:
            return True
        try:
            if said in names.yes:
                owner.approve(self.store, self.engine.reg, approval)
            else:
                note = at_path(payload, names.note) if names.note else None
                owner.reject(self.store, approval, str(note or "The owner said no."))
        except owner.NotOpen as why:
            self.store.log("decision.too_late", {"approval": approval, "why": str(why)})
            return False
        return True

    def _late_answers(self) -> bool:
        """An answer can be here before their id of our question is, when that got lost on the way."""
        more = False
        for d in self.store.logged("decision.unknown"):
            if self.store.event_from(d["source"]) is None and self._asked_as(d["ref"]) is not None:
                more |= self._decide(
                    d["kind"], d["source"], self.names.decisions[d["kind"]], d["payload"], d["at"]
                )
        return more

    def _asked_as(self, ref: str) -> int | None:
        """Which of our approvals their tool gave this id."""
        row = self.store.db.execute(
            "SELECT json_extract(payload, '$.request.subject') AS subject FROM outbox WHERE run=?"
            " AND effect='notify-owner' AND CAST(json_extract(result, '$.id') AS TEXT)=?",
            (self.store.run, ref),
        ).fetchone()
        found = row and row["subject"].removeprefix("approval ")
        return int(found) if found and found.isdigit() else None

    async def stop(self, reason: str) -> int:
        """No new call from here on. Those already out get a moment to end. Returns how many are unclear."""
        owner.kill(self.store)
        self.world.stopped = True
        self.store.log("session.stopped", {"reason": reason[:500]})
        until = time.monotonic() + SETTLE_S
        while self.world.busy and time.monotonic() < until:
            await asyncio.sleep(0.05)
        return len(self.store.items("sending", "unknown"))

    def state(self) -> str:
        if killed(self.store):
            return "stopped"
        if not self.caught_up:
            return "restarting"
        return "working" if self._done < self._asked or self.store.pending_events() else "idle"

    def summary(self) -> str:
        sent = sum(i["contact"] is not None for i in self.store.items("sent"))
        waiting, left = len(self.store.approvals(open_only=True)), len(self.store.pending_events())
        return f"{sent} messages sent so far, {waiting} approvals open, {left} events still to work on."
