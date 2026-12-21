"""Can each key reach each model, with a strict schema, a tool call and a switch between models?"""

import asyncio
import json
import sys
from collections.abc import Awaitable

from operator_agent.models.calllog import CallLog
from operator_agent.models.pool import ModelPool, build_pool, load_config

MAX_TOKENS = 1500
SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["question", "yes", "no", "later", "opt_out"]},
        "asks_price": {"type": "boolean"},
    },
    "required": ["intent", "asks_price"],
    "additionalProperties": False,
}
READ = [
    {"role": "system", "content": "Classify the message from a prospect."},
    {"role": "user", "content": "Interesting. What does a pilot cost?"},
]
TOOL = {
    "type": "function",
    "function": {
        "name": "get_price",
        "description": "Look up a product's current price.",
        "parameters": {
            "type": "object",
            "properties": {"product": {"type": "string"}},
            "required": ["product"],
            "additionalProperties": False,
        },
    },
}
ASK = [{"role": "user", "content": "Use the tool to look up the price of the product 'harness-pilot'."}]


async def attempt(call: Awaitable):
    try:
        return await call
    except Exception as e:
        return e


async def schema_check(pool: ModelPool, model: str) -> str:
    reply = await attempt(pool.complete(model, READ, max_tokens=MAX_TOKENS, schema=SCHEMA))
    if isinstance(reply, Exception):
        return f"failed: {reply}"
    answer = json.loads(reply.text)
    if answer.keys() != SCHEMA["properties"].keys():
        return "broke the schema"
    return "ok" if answer == {"intent": "question", "asks_price": True} else f"wrong: {answer}"


async def tool_check(pool: ModelPool, model: str) -> tuple[str, dict | None]:
    reply = await attempt(pool.complete(model, ASK, max_tokens=MAX_TOKENS, tools=[TOOL]))
    if isinstance(reply, Exception):
        return f"failed: {reply}", None
    if not reply.tool_calls:
        return "answered without the tool", None
    call = reply.tool_calls[0]
    try:
        right = json.loads(call["function"]["arguments"]) == {"product": "harness-pilot"}
    except ValueError:
        right = False
    return ("ok", call) if right else (f"wrong arguments: {call['function']['arguments']}", None)


async def switch_check(pool: ModelPool, call: dict | None) -> str:
    """The conversation role's fallback finishes a tool call its first choice started."""
    if call is None:
        return "not run: the first model made no usable tool call"
    fallback = load_config()["routes"]["conversation"][1]
    messages = ASK + [
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": call["id"], "content": '{"price_usd": 250}'},
    ]
    reply = await attempt(pool.complete(fallback, messages, max_tokens=MAX_TOKENS, tools=[TOOL]))
    if isinstance(reply, Exception):
        return f"failed: {reply}"
    return "ok" if "250" in reply.text else f"wrong: {reply.text[:80]}"


async def check_key(name: str, log: CallLog) -> list[str]:
    pool = build_pool(name, "provider-test", log)
    models = list(pool.models)
    pool.routes = {m: [m] for m in models}
    schemas, tools = await asyncio.gather(
        asyncio.gather(*(schema_check(pool, m) for m in models)),
        asyncio.gather(*(tool_check(pool, m) for m in models)),
    )
    first = load_config()["routes"]["conversation"][0]
    switch = await switch_check(pool, tools[models.index(first)][1])
    lines = [f"| {name} | {m} | {s} | {t[0]} |" for m, s, t in zip(models, schemas, tools, strict=True)]
    return [*lines, f"| {name} | switch from {first} | | {switch} |"]


async def main() -> int:
    log = CallLog("state/calls.db")
    before = len(log.rows())
    names = list(load_config()["keys"])
    results = await asyncio.gather(*(attempt(check_key(n, log)) for n in names))
    print("| Key | Model | Strict schema | Tool call |\n|---|---|---|---|")
    for name, lines in zip(names, results, strict=True):
        print(f"| {name} | not tested: {lines} | | |" if isinstance(lines, Exception) else "\n".join(lines))
    rows = log.rows()[before:]
    print("\n| Key | Model | Provider | Outcome | In | Out | Cached | Charged $ | List $ | ms |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(
            f"| {r['key_name']} | {r['model']} | {r['provider']} | {r['outcome']} | {r['input_tokens']}"
            f" | {r['output_tokens']} | {r['cached_tokens']} | {r['usd']:.6f} | {r['listed_usd']:.6f}"
            f" | {r['ms']} |"
        )
    print(f"\n{len(rows)} calls, ${sum(r['usd'] for r in rows):.4f} charged")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
