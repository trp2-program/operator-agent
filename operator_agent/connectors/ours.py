"""Our sandbox services (mail, calendar, delivery) in their own SQLite file. Nothing is real."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from operator_agent.connectors.base import CATALOG, CallFailed, Op
from operator_agent.connectors.http import Http
from operator_agent.core.store import connect


class SandboxService:
    """Records each call once per key, as a service that honours idempotency keys does."""

    def __init__(self, path: Path | str, service: str):
        self.service = service
        self.operations: dict[str, Op] = CATALOG.get(service, {})
        self.db = connect(path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS done (id INTEGER PRIMARY KEY, service TEXT, operation TEXT, key TEXT,"
            " request TEXT, UNIQUE (service, key))"
        )

    async def call(self, operation: str, request: dict, key: str) -> dict:
        self.db.execute(
            "INSERT OR IGNORE INTO done (service, operation, key, request) VALUES (?, ?, ?, ?)",
            (self.service, operation, key, json.dumps(request)),
        )
        return self._find(key)

    async def read(self, operation: str, ref: str) -> dict | None:
        return self._find(ref)

    def _find(self, key: str) -> dict | None:
        row = self.db.execute("SELECT id FROM done WHERE service=? AND key=?", (self.service, key)).fetchone()
        return {"id": f"{self.service}-{row[0]}"} if row else None

    def close(self):
        self.db.close()

    def erase(self, keys: list[str]):
        """Blanks what was sent under these keys. The rows stay, so nothing is sent again."""
        for key in keys:
            row = self.db.execute(
                "SELECT id, request FROM done WHERE service=? AND key=?", (self.service, key)
            ).fetchone()
            if row:
                kept = {k: v if k == "slot" else "[erased on request]" for k, v in json.loads(row[1]).items()}
                self.db.execute("UPDATE done SET request=? WHERE id=?", (json.dumps(kept), row[0]))
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def all(self) -> list[dict]:
        rows = self.db.execute("SELECT request FROM done WHERE service=? ORDER BY id", (self.service,))
        return [json.loads(r[0]) for r in rows]


class Calendar(SandboxService):
    HOURS = (10, 15)
    NOTICE = timedelta(hours=24)
    DAYS = 5

    async def call(self, operation: str, request: dict, key: str) -> dict:
        if self._find(key) is None and request["slot"] in self._taken():
            raise CallFailed(f"{request['slot']} is taken")
        return await super().call(operation, request, key)

    async def read(self, operation: str, ref: str) -> dict | None:
        if operation != "slots":
            return await super().read(operation, ref)
        asked = datetime.fromisoformat(ref)
        slots, day = [], asked
        while len(slots) < self.DAYS * len(self.HOURS):
            day += timedelta(days=1)
            if day.weekday() < 5:
                slots += [day.replace(hour=h, minute=0, second=0) for h in self.HOURS]
        free = [s.isoformat() for s in slots if s >= asked + self.NOTICE]
        return {"slots": [s for s in free if s not in self._taken()]}

    def _taken(self) -> set[str]:
        return {b["slot"] for b in self.all()}


class Billing(Http):
    """A stand-in for a billing service, reached over HTTP like a real one but never over a network."""

    HOST = "billing.example"
    NEEDS = {"create_invoice": {"customer", "amount_cents", "currency", "for"}, "void_invoice": {"invoice"}}

    def __init__(self, path: Path | str):
        self.books = SandboxService(path, "billing")
        super().__init__(httpx.AsyncClient(transport=httpx.MockTransport(self._answer)), [self.HOST])

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        operation, _, ref = request.url.path.strip("/").partition("/")
        if request.method == "GET":
            found = await self.books.read(operation, ref) if operation == "get_invoice" else None
            return httpx.Response(200, json=found) if found else httpx.Response(404)
        body, key = json.loads(request.content), request.headers.get("Idempotency-Key")
        if not key or operation not in self.NEEDS or self.NEEDS[operation] - body.keys():
            return httpx.Response(422, text="a key and every field are needed")
        return httpx.Response(200, json=await self.books.call(operation, body, key))

    def all(self) -> list[dict]:
        return self.books.all()

    def erase(self, keys: list[str]):
        self.books.erase(keys)

    def close(self):
        self.books.close()


def sandbox(path: Path | str, now=lambda: "2027-01-04T09:00:00", timelines=None) -> dict:
    from operator_agent.connectors.factory import Delivery, FactoryStandIn  # it builds on SandboxService

    services = {n: (Calendar if n == "calendar" else SandboxService)(path, n) for n in CATALOG if n != "http"}
    delivery = Delivery({"factory-v1": FactoryStandIn(path, now, timelines)})
    return services | {"delivery": delivery, "http": Billing(path)}
