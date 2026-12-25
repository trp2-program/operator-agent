"""Calls the tools of an MCP server over HTTP. Sim Hours' relay is one, and so is each of its worlds."""

import asyncio
import itertools
import json

import httpx

from operator_agent.connectors.base import CallFailed, CallUnknown

PROTOCOL = "2025-06-18"
# A service that says one of these may have done it all the same.
PASSING = ("unavailable", "internal", "timeout", "timed_out", "rate_limited", "try_again")


class Refused(CallFailed):
    """A clear no, with the server's own code for it."""

    def __init__(self, tool: str, code: str, message: str = ""):
        super().__init__(f"{tool}: {code} {message}".strip()[:300])
        self.code = code


def _no(tool: str, code, message="", status=None) -> Exception:
    code = str(code or "error").lower()
    passing = any(word in code for word in PASSING) or (isinstance(status, int) and status >= 500)
    return CallUnknown(f"{tool}: {code}") if passing else Refused(tool, code, str(message or ""))


def unwrap(tool: str, body):
    """The service's own answer, out of the envelopes Sim Hours puts around it."""
    if isinstance(body, dict) and {"ok", "data"} <= body.keys():
        if not body["ok"]:
            error = body.get("error") or {}
            raise _no(tool, error.get("code"), error.get("message"))
        body = body["data"]
    if isinstance(body, dict) and {"status", "response", "tool"} <= body.keys():
        answer = body["response"] if isinstance(body["response"], dict) else {}
        if body["status"] != "ok":
            unavailable = "unavailable" if body["status"] == "unavailable" else body["status"]
            raise _no(tool, answer.get("error") or unavailable, answer.get("message"), answer.get("status"))
        body = body["response"]
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        raise _no(tool, body["error"], body.get("message"), body.get("status"))
    if not isinstance(body, dict):
        raise CallUnknown(f"{tool}: the answer isn't an object")
    return body


class Mcp:
    def __init__(self, url: str, token: str, *, timeout_s: float = 30, transport=None):
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
        self._http = httpx.AsyncClient(headers=headers, timeout=timeout_s, transport=transport)
        self.timeout_s, self.slow = timeout_s, {}  # tools that take longer, with their seconds
        self._url, self._ids, self._opening = url, itertools.count(1), asyncio.Lock()
        self._session, self._ready = None, False

    async def call(self, tool: str, **arguments) -> dict:
        await self._open()
        result = await self._ask("tools/call", {"name": tool, "arguments": arguments}, tool)
        said = "".join(c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text")
        body = result.get("structuredContent")
        if body is None:
            try:
                body = json.loads(said)
            except ValueError:
                body = {"error": said[:200] or "error"} if result.get("isError") else {"text": said}
        body = unwrap(tool, body)
        if result.get("isError"):
            raise _no(tool, "error", said[:200])
        return body

    async def tools(self) -> list[dict]:
        await self._open()
        return (await self._ask("tools/list", {}, "tools/list")).get("tools") or []

    async def close(self):
        await self._http.aclose()

    async def _open(self):
        async with self._opening:
            if self._ready:
                return
            about = {"name": "operator-agent", "version": "1"}
            await self._ask(
                "initialize",
                {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": about},
                "initialize",
            )
            await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, "initialized")
            self._ready = True

    async def _ask(self, method: str, params: dict, name: str) -> dict:
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
        answer = self._read(await self._post(body, name), name)
        if error := answer.get("error"):
            # -32603 is the server's own fault, so nobody knows how far it got
            inside = isinstance(error, dict) and error.get("code") == -32603
            message = error.get("message") if isinstance(error, dict) else error
            raise _no(name, "internal" if inside else "refused", message)
        if not isinstance(answer.get("result"), dict):
            raise CallUnknown(f"{name}: an answer without a result")
        return answer["result"]

    async def _post(self, body: dict, name: str) -> httpx.Response:
        more = {"Mcp-Session-Id": self._session} if self._session else {}
        if self._ready:
            more["MCP-Protocol-Version"] = PROTOCOL
        try:
            wait = self.slow.get(name, self.timeout_s)
            r = await self._http.post(
                self._url, json=body, headers=more, follow_redirects=False, timeout=wait
            )
        except httpx.HTTPError as e:
            self._ready = False
            raise CallUnknown(f"{name}: {type(e).__name__}") from e
        if not r.is_success:
            self._ready, self._session = False, None  # the next call opens a new session
            raise CallUnknown(f"{name}: status {r.status_code}")
        self._session = r.headers.get("mcp-session-id", self._session)
        return r

    @staticmethod
    def _read(r: httpx.Response, name: str) -> dict:
        texts = [r.text]
        if "text/event-stream" in r.headers.get("content-type", ""):
            texts = [line[5:] for line in r.text.splitlines() if line.startswith("data:")]
        for text in reversed(texts):
            try:
                answer = json.loads(text)
            except ValueError:
                continue
            if isinstance(answer, dict) and ("result" in answer or "error" in answer):
                return answer
        raise CallUnknown(f"{name}: an answer nobody can read")
