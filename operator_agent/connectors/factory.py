"""Delivery channels. FactoryV1 speaks Factory contract v1 to a real front door; the stand-in plays one."""

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Callable
from datetime import datetime

import httpx

from operator_agent.connectors.base import CATALOG, CallFailed, CallUnknown
from operator_agent.connectors.ours import SandboxService
from operator_agent.core import vocab

ORDER = {"order_id", "run_id", "kind", "client_name", "request_text"}
KINDS = {"new_product", "change"}


def _checked(request: dict) -> dict:
    order = {k: v for k, v in request.items() if k != "channel"}
    if order.keys() != ORDER or not all(order.values()):
        raise CallFailed(f"an order needs {', '.join(sorted(ORDER))}")
    if order["kind"] not in KINDS:
        raise CallFailed(f"unknown kind {order['kind']}")
    return order


class Delivery:
    """Sends each order through the channel its product names, and finds it there again."""

    operations = CATALOG["delivery"]

    def __init__(self, channels: dict):
        self.channels = channels

    async def call(self, operation: str, request: dict, key: str) -> dict:
        channel = self.channels.get(request.get("channel"))
        if channel is None:
            raise CallFailed(f"no delivery channel {request.get('channel')}")
        return await channel.call(operation, request, key)

    async def read(self, operation: str, ref: str) -> dict | None:
        for channel in self.channels.values():
            if found := await channel.read(operation, ref):
                return found
        return None

    def all(self) -> list[dict]:
        return [o for c in self.channels.values() if hasattr(c, "all") for o in c.all()]

    def close(self):
        for c in self.channels.values():
            if hasattr(c, "close"):
                c.close()

    def erase(self, keys: list[str]):
        for c in self.channels.values():
            if hasattr(c, "erase"):
                c.erase(keys)


class FactoryStandIn(SandboxService):
    """Moves each order through the contract's states as simulated days pass. Nothing is built."""

    USUAL = ((0, "queued"), (1, "building"), (3, "testing"), (4, "live"))

    def __init__(self, path, now: Callable[[], str], timelines: dict[str, list] | None = None):
        super().__init__(path, "delivery")
        self.now, self.timelines = now, timelines or {}

    async def call(self, operation: str, request: dict, key: str) -> dict:
        order = _checked(request)
        return await super().call(operation, {**order, "virtual_now": self.now()}, key)

    async def read(self, operation: str, ref: str) -> dict | None:
        found = self._find(ref)
        if found is None:
            return None
        row = self.db.execute("SELECT request FROM done WHERE service=? AND key=?", (self.service, ref))
        order = json.loads(row.fetchone()[0])
        days = (datetime.fromisoformat(self.now()) - datetime.fromisoformat(order["virtual_now"])).days
        line = self.timelines.get(order["client_name"], self.USUAL)
        return {**found, "state": [state for after, state in line if after <= days][-1], "note": None}


class FactoryV1:
    """Signed MCP calls over HTTP, as Sim Hours makes them. World and secret come from the settings."""

    operations = CATALOG["delivery"]

    def __init__(self, url: str, secret: str, world: dict, now: Callable[[], str], client=None):
        self.url, self.world, self.now = url, world, now
        self._secret = base64.b64decode(secret.removeprefix("whsec_"))
        self._client = client or httpx.AsyncClient(timeout=30)

    async def aclose(self):
        await self._client.aclose()

    def _headers(self, message_id: str, body: bytes) -> dict[str, str]:
        t = int(time.time())
        mac = hmac.new(self._secret, f"{message_id}.{t}.".encode() + body, hashlib.sha256)
        return {
            "webhook-id": message_id,
            "webhook-timestamp": str(t),
            "webhook-signature": "v1," + base64.b64encode(mac.digest()).decode(),
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        }

    async def tool(self, name: str, arguments: dict, message_id: str | None = None) -> dict:
        message_id = message_id or f"msg_{uuid.uuid4().hex}"
        call = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        body = json.dumps(call).encode()
        try:
            r = await self._client.post(self.url, content=body, headers=self._headers(message_id, body))
        except httpx.HTTPError as e:
            raise CallUnknown(f"{name}: {type(e).__name__}") from e
        if r.status_code >= 500 or r.status_code == 429:
            raise CallUnknown(f"{name}: status {r.status_code}")
        if r.status_code >= 400:
            raise CallFailed(f"{name}: status {r.status_code}")
        answer = r.json()
        result = answer.get("result") or {}
        if "error" in answer or result.get("isError"):
            raise CallFailed(f"{name}: {str(answer.get('error') or result.get('content'))[:200]}")
        return result["structuredContent"]

    async def describe(self) -> dict:
        about = await self.tool("describe", {})
        if about.get("contract_version") != "1":
            raise CallFailed(f"the channel speaks contract {about.get('contract_version')}, not 1")
        return about

    async def call(self, operation: str, request: dict, key: str) -> dict:
        order = {**_checked(request), "world": self.world, "virtual_now": self.now()}
        placed = await self.tool(operation, order, message_id=f"msg_{key}")
        if not placed.get("accepted"):
            raise CallFailed(placed.get("message") or "the order was not accepted")
        return {"id": placed["product_id"]}

    async def read(self, operation: str, ref: str) -> dict | None:
        s = await self.tool(operation, {"order_id": ref})
        if s["state"] not in vocab.ORDER_STATES:
            raise CallUnknown(f"unknown state {s['state']}")
        if s["state"] == "failed" and "unknown order_id" in (s.get("note") or ""):
            return None
        return {"id": s["order_id"], "state": s["state"], "note": s.get("note")}
