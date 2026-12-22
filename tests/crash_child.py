"""Sends one message and dies without warning at the named step."""

import asyncio
import os
import sys
from pathlib import Path

from operator_agent.connectors.ours import sandbox
from operator_agent.core.store import Store
from operator_agent.effects.dispatch import dispatch, recover
from operator_agent.registry.loader import load

folder, step = Path(sys.argv[1]), sys.argv[2]
store, services = Store(folder / "records.db", "run-1"), sandbox(folder / "services.db")
move, call = store.move, services["mail"].call


def die():
    os._exit(9)


def dying_move(key, to, **kw):
    if step == f"before {to}":
        die()
    move(key, to, **kw)
    if step == f"inside {to}":
        die()


async def dying_call(*args):
    if step == "before the call":
        die()
    result = await call(*args)
    if step == "after the call":
        die()
    return result


async def main():
    reg = load(Path(__file__).resolve().parent.parent / "registries")
    store.move, services["mail"].call = dying_move, dying_call
    await recover(store, reg, services)
    await dispatch(store, reg, services)
    if step == "after everything":
        die()


asyncio.run(main())
