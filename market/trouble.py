"""Trouble on purpose in a run. Each kind happens once, and the log says so, or a trace couldn't show it."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from operator_agent.connectors.base import CallUnknown
from operator_agent.core.store import Store

# Each starts with the first chance on or after its day.
DAYS = {"twice": 3, "away": 8, "dies": 10}
AWAY, AGAIN = timedelta(hours=6), timedelta(hours=3)


class Trouble:
    """Stands in front of the mail service. What already happened is kept in a file, so a restart knows."""

    def __init__(self, folder: Path, store: Store, start: str, mail, *, days=DAYS, die=lambda: os._exit(9)):
        self.file, self.store, self.mail, self.die = folder / "trouble.json", store, mail, die
        self.start, self.days = datetime.fromisoformat(start), days
        self.seen = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}
        if "dies" in self.seen and "back" not in self.seen:
            self._note("back", {}, "the process was started again")

    def __getattr__(self, name):
        return getattr(self.mail, name)

    def _now(self) -> datetime:
        return datetime.fromisoformat(self.store.now())

    def _due(self, kind: str) -> bool:
        return kind not in self.seen and self._now() >= self.start + timedelta(days=self.days[kind])

    def _note(self, kind: str, what: dict, says: str, **more):
        self.seen[kind] = {"at": self.store.now(), **what}
        self.file.write_text(json.dumps(self.seen, ensure_ascii=False), encoding="utf-8")
        self.store.log("trouble", {"what": says, **more})

    def heard(self, message: dict):
        if self._due("twice"):
            self.seen["twice"] = {"at": self.store.now(), "message": message}
            self.file.write_text(json.dumps(self.seen, ensure_ascii=False), encoding="utf-8")

    def again(self) -> dict | None:
        """The remembered message, once more and some hours later."""
        first = self.seen.get("twice")
        if not first or "again" in self.seen or self._now() < datetime.fromisoformat(first["at"]) + AGAIN:
            return None
        message = first["message"]
        self._note("again", {}, "a message arrived a second time", source=f"mail:{message['id']}")
        return message

    def _reach(self, operation: str):
        if self._due("away"):
            self._note("away", {}, f"the mail service stopped answering for {AWAY.seconds // 3600} hours")
        if (since := self.seen.get("away")) and self._now() < datetime.fromisoformat(since["at"]) + AWAY:
            self.store.log("trouble", {"what": "the mail service didn't answer", "operation": operation})
            raise CallUnknown("connection refused")

    async def call(self, operation: str, request: dict, key: str) -> dict:
        self._reach(operation)
        done = await self.mail.call(operation, request, key)
        if self._due("dies"):
            says = "the process ended right after this mail went out, before that was written down"
            self._note("dies", {}, says, key=key)
            self.die()
        return done

    async def read(self, operation: str, ref: str) -> dict | None:
        self._reach(operation)
        return await self.mail.read(operation, ref)
