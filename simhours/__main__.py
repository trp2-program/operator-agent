"""Answers Sim Hours over its relay, until it is stopped.

--look answers by the contract and saves what comes, tools included. It starts no work and calls no model.
"""

import argparse
import asyncio
import functools
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from evals import gate
from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import build_pool
from operator_agent.registry.loader import load
from simhours.door import BadCall, Door
from simhours.mcp import Mcp
from simhours.relay import URL, Relay, Serve
from simhours.session import Fill, Session
from simhours.world import BadNames, Clock, World, missing, read_names

ROOT = Path(__file__).resolve().parent.parent
HOSTS = (".10academy.org",)
FILL: Fill | None = None  # loads a world's companies and people; written once its tools are known


def connect(start: dict, transport=None) -> World:
    """A run's token goes only to Sim Hours itself."""
    world, host = start["world"], urlsplit(start["world"]["mcp_url"]).hostname or ""
    if not host.endswith(HOSTS):
        raise BadCall(f"the world is at {host}, which isn't Sim Hours")
    return World(
        Mcp(world["mcp_url"], world["operator_token"], transport=transport), Clock(start["virtual_now"])
    )


def refuse(why: str):
    print(f"Not started: {why}", file=sys.stderr)
    raise SystemExit(2)  # trying again can't help


async def serve(a: argparse.Namespace, key: str, pool, permitted: dict | None, tell):
    folder = a.folder
    folder.mkdir(parents=True, exist_ok=True)
    describe = ["git", "describe", "--always", "--dirty"]
    version = subprocess.run(describe, cwd=ROOT, capture_output=True, text=True).stdout.strip()
    async with AsyncSqliteSaver.from_conn_string(str(folder / "graph.db")) as saver:

        def begin(place: Path, start: dict, world: World) -> Session:
            began = start["virtual_now"]
            names, more = read_names(), {"checkpointer": saver, "tell": tell, "fill": FILL}
            session = Session(place, start["run_id"], began, world, names, pool, **more)
            if permitted:
                gate.begin(session.store, permitted)
            return session

        relay = Relay(key, os.environ.get("SIMHOURS_RELAY_URL") or URL)
        door = Door(folder, connect, None if a.look else begin, version=version or "unknown", tell=tell)
        try:
            await door.run(Serve(relay, door.answer, tell).run(), f"door-{uuid4().hex[:8]}")
        finally:
            await relay.close()


def main():
    p = argparse.ArgumentParser(prog="python -m simhours")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--look", action="store_true", help="answer and save what comes, and do no work")
    how.add_argument("--key", help="A or B, the model key to work with")
    p.add_argument("--graded", action="store_true", help="start only if this version passed the gate")
    p.add_argument(
        "--folder", type=Path, default=ROOT / "state" / "simhours", help="where the sessions are kept"
    )
    p.add_argument("--owner-decided", metavar="WHY", help="the owner's words for a version that needs them")
    a = p.parse_args()
    if not (key := os.environ.get("SIMHOURS_RELAY_KEY", "").strip()):
        refuse("SIMHOURS_RELAY_KEY is not set")
    pool, permitted = None, None
    if a.key:
        try:
            if gaps := missing(read_names(), load(ROOT / "registries")):
                refuse(f"simhours/world.yaml has no name for: {', '.join(gaps)}")
            if FILL is None:
                refuse("nothing loads this world's companies yet (FILL in simhours/__main__.py)")
            permitted = gate.allowed(a.owner_decided) if a.graded else None
        except (BadNames, gate.NotAllowed) as why:
            refuse(str(why))
        pool = build_pool(a.key, "graded" if a.graded else "practice", CallLog(ROOT / "state" / "calls.db"))
    say = functools.partial(print, flush=True)
    say("Waiting for Sim Hours. Ctrl+C stops this.")
    try:
        asyncio.run(serve(a, key, pool, permitted, say))
    except KeyboardInterrupt:
        say("Stopped by you.")


if __name__ == "__main__":
    main()
