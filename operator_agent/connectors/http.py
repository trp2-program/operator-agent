"""Calls a named operation of a web service, only at hosts the owner's entry allows."""

from collections.abc import Iterable

import httpx

from operator_agent.connectors.base import CATALOG, CallFailed, CallUnknown


class Http:
    operations = CATALOG["http"]

    def __init__(self, client: httpx.AsyncClient, hosts: Iterable[str], host: str | None = None):
        self.client, self.hosts, self.host = client, frozenset(hosts), host

    def at(self, host: str) -> "Http":
        if host not in self.hosts:
            raise CallFailed(f"{host} is not a host I may call")
        return Http(self.client, self.hosts, host)

    async def _ask(self, method: str, path: str, **more) -> httpx.Response:
        if self.host is None:
            raise CallFailed("no host was named")
        try:
            return await self.client.request(
                method, f"https://{self.host}/{path}", follow_redirects=False, **more
            )
        except httpx.HTTPError as e:
            raise CallUnknown(type(e).__name__) from e

    @staticmethod
    def _body(reply: httpx.Response) -> dict:
        try:
            body = reply.json()
        except ValueError as e:
            raise CallUnknown("the answer isn't JSON") from e
        if not isinstance(body, dict):
            raise CallUnknown("the answer isn't an object")
        return body

    async def call(self, operation: str, request: dict, key: str) -> dict:
        reply = await self._ask("POST", operation, json=request, headers={"Idempotency-Key": key})
        if 400 <= reply.status_code < 500 and reply.status_code not in (408, 429):
            raise CallFailed(f"{reply.status_code}: {reply.text[:200]}")
        if not reply.is_success:
            raise CallUnknown(f"status {reply.status_code}")
        return self._body(reply)

    async def read(self, operation: str, ref: str) -> dict | None:
        reply = await self._ask("GET", f"{operation}/{ref}")
        if reply.status_code == 404:
            return None
        if not reply.is_success:
            raise CallUnknown(f"status {reply.status_code}")
        return self._body(reply)
