"""Asks Sim Hours' relay for work and sends the answers back, so this laptop needs no public address."""

import itertools
import json

import httpx

URL = "https://simhours.10academy.org/api/mcp/relay"
MAX_REPLY_BYTES = 64 * 1024


class RelayError(Exception):
    pass


class Relay:
    def __init__(self, key: str, url: str = URL, transport: httpx.AsyncBaseTransport | None = None):
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}
        # a poll may be held open for 25 seconds
        self._http = httpx.AsyncClient(headers=headers, timeout=40, transport=transport)
        self._url, self._ids = url, itertools.count(1)

    async def _call(self, tool: str, **arguments) -> dict:
        params = {"name": tool, "arguments": arguments}
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": "tools/call", "params": params}
        try:
            r = await self._http.post(self._url, json=body)
            r.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise RelayError(f"{tool}: the relay answered {e.response.status_code}") from e
        except httpx.HTTPError as e:
            raise RelayError(f"{tool}: {type(e).__name__}") from e
        text = r.text
        if "text/event-stream" in r.headers.get("content-type", ""):
            text = [line[5:] for line in text.splitlines() if line.startswith("data:")][-1]
        answer = json.loads(text)
        if "error" in answer or answer["result"].get("isError"):
            raise RelayError(f"{tool} was refused")
        result = answer["result"]
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    async def next(self, wait_s: int = 20) -> dict | None:
        return (await self._call("endpoint_inbox_next", wait_s=wait_s)).get("item")

    async def ack(self, message_id: str):
        await self._call("endpoint_inbox_ack", message_id=message_id)

    async def reply(self, message_id: str, output: dict) -> str:
        if len(json.dumps(output).encode()) > MAX_REPLY_BYTES:
            raise RelayError("a reply is at most 64 KiB")
        return (await self._call("endpoint_reply", message_id=message_id, output=output)).get("status", "")

    async def close(self):
        await self._http.aclose()
