"""What code can talk to. An effect entry may only name a connector and operation listed here."""

from dataclasses import dataclass
from typing import Protocol


class CallFailed(Exception):
    """The service said no; nothing happened."""


class CallUnknown(Exception):
    """No clear answer; the service may or may not have done it."""


@dataclass(frozen=True)
class Op:
    takes_key: bool
    read_back: str | None = None
    needs_host: bool = False


# ONCE-07: per operation, whether a key stops a repeat and whether the result can be read back.
CATALOG: dict[str, dict[str, Op]] = {
    "mail": {"send": Op(takes_key=True, read_back="sent")},
    "calendar": {"book": Op(takes_key=True, read_back="booking")},
    "delivery": {"submit_order": Op(takes_key=True, read_back="order_status")},
    "owner": {"notify": Op(takes_key=True, read_back="notice")},
    "pipeline": {"write": Op(takes_key=True)},
    "http": {
        "create_invoice": Op(takes_key=True, read_back="get_invoice", needs_host=True),
        "void_invoice": Op(takes_key=True, needs_host=True),
    },
}


class Connector(Protocol):
    operations: dict[str, Op]

    async def call(self, operation: str, request: dict, key: str) -> dict: ...

    async def read(self, operation: str, ref: str) -> dict | None: ...
