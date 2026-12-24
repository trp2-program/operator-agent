"""Asks Sim Hours' relay for work and sends the answers back, so this computer needs no public address."""

import asyncio
import json
from collections.abc import Awaitable, Callable

from operator_agent.connectors.base import CallFailed, CallUnknown
from simhours.mcp import Mcp

URL = "https://simhours.10academy.org/api/mcp/relay"
MAX_REPLY_BYTES = 64 * 1024
POLLERS = 3  # the relay allows four
TRIES = 6

Answer = Callable[[dict], Awaitable[dict]]


class Relay:
    def __init__(self, key: str, url: str = URL, transport=None):
        # a poll may be held open for 25 seconds
        self._mcp = Mcp(url, key, timeout_s=40, transport=transport)

    async def next(self, wait_s: int = 20) -> dict | None:
        return (await self._mcp.call("endpoint_inbox_next", wait_s=wait_s)).get("item")

    async def reply(self, message_id: str, answer: dict) -> str:
        """answer: {output: …}, or {error: {code: …}}. The first one for a message counts."""
        if len(json.dumps(answer).encode()) > MAX_REPLY_BYTES:
            answer = {"error": {"code": "answer_too_large"}}
        return (await self._mcp.call("endpoint_reply", message_id=message_id, **answer)).get("status", "")

    async def close(self):
        await self._mcp.close()


class Serve:
    """Takes several items at once, so a question about our state never waits for a day's work.

    Nothing is acknowledged before it is answered: what we took and lost in a crash comes again.
    """

    def __init__(self, relay: Relay, answer: Answer, tell=print, retry_s: float = 1):
        self.relay, self.answer, self.tell, self.retry_s = relay, answer, tell, retry_s
        self._busy: dict[str, asyncio.Task] = {}

    async def run(self):
        async with asyncio.TaskGroup() as group:
            for _ in range(POLLERS):
                group.create_task(self._poll())

    async def _poll(self):
        wait = self.retry_s
        while True:
            try:
                item = await self.relay.next()
                wait = self.retry_s
                if item:
                    self._take(item)
            except (CallFailed, CallUnknown) as e:
                self.tell(f"The relay doesn't answer ({e}). Trying again in {wait:.0f} s.")
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30)

    def _take(self, item: dict):
        message = item["message_id"]
        if message not in self._busy:
            work = self._busy[message] = asyncio.create_task(self._work(message, item))
            work.add_done_callback(lambda done: self._busy.pop(message, None))

    async def _work(self, message: str, item: dict):
        answer = await self.answer(item)
        for n in range(1, TRIES + 1):
            try:
                await asyncio.wait_for(self.relay.reply(message, answer), 5 * n)
                return
            except (CallFailed, CallUnknown, TimeoutError) as e:
                self.tell(f"My answer to {message} didn't arrive ({type(e).__name__}: {e}).")
                await asyncio.sleep(self.retry_s * n)
