"""Failures the engine treats differently from a mistake, and work where one failure mustn't stop the rest."""

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable, Iterable

from operator_agent.connectors.base import CallUnknown

MAX_ATTEMPTS = 3


class Outage(Exception):
    """A service can't answer right now. The work waits, and nothing is decided from the gap."""


class LeaseLost(Exception):
    """Another process took over, so this one may not write or send any more."""


WAITS = (Outage, CallUnknown, TimeoutError, OSError)
# These say nothing about one item, so the whole event has to hear of them.
ABOUT_ALL = (*WAITS, LeaseLost, sqlite3.Error)


def most_tries(error: Exception) -> int:
    return max(1, MAX_ATTEMPTS * getattr(error, "patience", 1))


async def each(items: Iterable, work: Callable[..., Awaitable]) -> tuple[dict, dict]:
    """What came of each item, and what went wrong with the others. All of them end before it raises."""
    items = list(dict.fromkeys(items))
    ended = await asyncio.gather(*(work(i) for i in items), return_exceptions=True)
    for e in ended:
        if isinstance(e, ABOUT_ALL) or (isinstance(e, BaseException) and not isinstance(e, Exception)):
            raise e
    pairs = list(zip(items, ended, strict=True))
    failed = {i: e for i, e in pairs if isinstance(e, Exception)}
    return {i: e for i, e in pairs if i not in failed}, failed


def unless_all_failed(event: dict, done: dict, failed: dict):
    """Nothing worked: that is hardly about one item, so the event gets its other tries first."""
    if failed and not done:
        error = next(iter(failed.values()))
        if event["attempts"] + 1 < most_tries(error):
            raise error
