"""Saves what Sim Hours sends to each tool of the operator contract, with tokens hidden. Not used in a run.

Start it, then press Check health and Check contract on the endpoint's card.
"""

import argparse
import asyncio
import json
import os
import re
from pathlib import Path

from operator_agent.connectors.relay import URL, Relay, RelayError

FOLDER = Path(__file__).resolve().parent.parent / "state" / "contract"
HIDDEN = re.compile(r"token|authorization|secret|password|credential|api_?key|cookie", re.I)
BEARER = re.compile(r"\bBearer\s+\S+|\bsw[a-z]+\.v\d\.\S+|\beyJ[\w-]+\.[\w.-]+", re.I)
ANSWERS = {
    "describe": {
        "contract_version": "1",
        "name": "operator-agent",
        "version": "0.0.0",
    },
    "start_session": {"accepted": True},
    "deliver": {"accepted": True},
    "status": {"status": "ok"},
    "stop": {"accepted": True},
}


def hide(value, name: str = ""):
    """Keeps every field name and hides whatever could open something."""
    if isinstance(value, dict):
        # tokens may be grouped by service, so the outer name counts for everything inside
        return {k: hide(v, name if HIDDEN.search(name) else k) for k, v in value.items()}
    if isinstance(value, list):
        return [hide(v, name) for v in value]
    if isinstance(value, str) and HIDDEN.search(name) and not name.endswith("_at"):
        return f"<hidden, {len(value)} characters>"
    return BEARER.sub("<hidden>", value) if isinstance(value, str) else value


async def record(relay: Relay, folder: Path, answers: dict, seen: int | None = None, tell=print):
    """Runs until stopped, or until it has seen that many items."""
    folder.mkdir(parents=True, exist_ok=True)
    n = len(list(folder.glob("*.json")))
    while seen is None or seen > 0:
        try:
            item = await relay.next()
            if item is None:
                continue
            await relay.ack(item["message_id"])
            tool = item.get("tool") or "describe"
            answer = answers.get(tool, {})
            status = await relay.reply(item["message_id"], answer)
        except RelayError as e:
            tell(f"{e}; trying again in 5 seconds")
            await asyncio.sleep(5)
            continue
        n += 1
        text = json.dumps({"item": hide(item), "answered": answer, "reply": status}, indent=1)
        (folder / f"{n:03d}-{re.sub(r'[^a-z_]', '', tool)}.json").write_text(text + "\n", encoding="utf-8")
        tell(f"{n:03d} {item.get('kind')} {tool}: {status}")
        seen = None if seen is None else seen - 1


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--answers", type=Path, help="a JSON file with other answers per tool")
    a = p.parse_args()
    answers = ANSWERS | (json.loads(a.answers.read_text(encoding="utf-8")) if a.answers else {})
    relay = Relay(os.environ["SIMHOURS_RELAY_KEY"], os.environ.get("SIMHOURS_RELAY_URL") or URL)
    print("Waiting for Sim Hours. Press Check health, then Check contract. Ctrl+C stops this.", flush=True)
    try:
        await record(relay, FOLDER, answers, tell=lambda line: print(line, flush=True))
    finally:
        await relay.close()


if __name__ == "__main__":
    asyncio.run(main())
