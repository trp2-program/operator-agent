"""Picks a model for a role, keeps to the key's budget, and records every call."""

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from operator_agent.core.errors import Outage
from operator_agent.models.calllog import CallLog, KeyBudget
from operator_agent.models.transport import CallFailed, OpenRouter, Reply, Usage

CONFIG = Path(__file__).with_name("models.yaml")


class NoPrice(Exception):
    """A model that isn't in the price table is never called."""


class OverBudget(Outage):
    pass


class Refused(Exception):
    """The provider refused the prompt. Resending it can get the key blocked."""

    patience = 0


class NoModel(Exception):
    pass


class AllDown(NoModel, Outage):
    """No model could be reached. Another reason, such as unusable answers, is not an outage."""


class SomeDown(NoModel):
    """One model couldn't be reached and another gave no usable answer, so a later try may well work."""

    patience = 4


FIRST_REST_S = 10
DOWN = ("resting", "over budget", "rate_limited", "timeout", "error", "blocked")


@dataclass
class ModelPool:
    transport: OpenRouter
    log: CallLog
    models: dict[str, dict]
    routes: dict[str, list[str]]
    budget: KeyBudget
    key: str = field(repr=False)
    purpose: str
    clock: Callable[[], float] = time.time
    _resting: dict[str, float] = field(default_factory=dict)
    _in_a_row: dict[str, int] = field(default_factory=dict)

    async def complete(
        self,
        role: str,
        messages: list[dict],
        *,
        max_tokens: int,
        schema: dict | None = None,
        tools: list[dict] | None = None,
    ) -> Reply:
        route = self.routes[role]
        for model in route:
            if not self.models.get(model, {}).get("price"):
                raise NoPrice(f"{model} has no price in our table")
        reasons, over = [], 0
        for model in route:
            if self._resting.get(model, 0) > self.clock():
                reasons.append(f"{model}: resting")
                continue
            worst = self._worst_case(model, [messages, tools, schema], max_tokens)
            call_id = self.log.begin(self.budget, self.purpose, role, model, worst)
            if call_id is None:
                over += 1
                reasons.append(f"{model}: over budget")
                continue
            started = time.monotonic()
            ceiling = self.models[model]["ceiling"]
            try:
                reply = await self.transport.complete(
                    self.key, model, messages, ceiling, max_tokens, schema=schema, tools=tools
                )
            except CallFailed as e:
                self._record(call_id, model, e.kind, e.usage, started, e.detail)
                if e.kind == "refused":
                    raise Refused(e.detail) from e
                if e.kind == "key_limit":
                    raise OverBudget(f"key {self.budget.name} has reached its limit at OpenRouter") from e
                self._rest(model, e)
                reasons.append(f"{model}: {e.kind}")
                continue
            if schema and not reply.tool_calls and not _is_object(reply.text):
                self._record(call_id, model, "not_json", reply.usage, started, reply.text)
                reasons.append(f"{model}: not_json")
                continue
            self._record(call_id, model, "ok", reply.usage, started)
            self._in_a_row.pop(model, None)
            return reply
        if over == len(route):
            raise OverBudget(f"key {self.budget.name} can't pay for {role} ({self.purpose})")
        down = [r.rsplit(": ", 1)[1] in DOWN for r in reasons]
        raise (AllDown if all(down) else SomeDown if any(down) else NoModel)(
            f"no model answered for {role}: {'; '.join(reasons)}"
        )

    def _rest(self, model: str, failure: CallFailed) -> None:
        """Short at first, because most failures clear in seconds, and longer while it keeps failing."""
        if not failure.rest_s or self._resting.get(model, 0) > self.clock():
            return
        rest = failure.rest_s
        if failure.kind != "rate_limited":
            rest = min(rest, FIRST_REST_S * 2 ** self._in_a_row.get(model, 0))
            self._in_a_row[model] = self._in_a_row.get(model, 0) + 1
        self._resting[model] = self.clock() + rest

    def _worst_case(self, model: str, sent: list, max_tokens: int) -> float:
        # 3 characters a token over-counts English on purpose
        tokens = len(json.dumps(sent, ensure_ascii=False)) // 3 + 100
        ceiling = self.models[model]["ceiling"]
        return (tokens * ceiling["input"] + max_tokens * ceiling["output"]) / 1e6

    def _record(
        self, call_id: int, model: str, outcome: str, usage: Usage | None, started: float, detail: str = ""
    ) -> None:
        ms = int((time.monotonic() - started) * 1000)
        if usage is None:
            self.log.finish(call_id, outcome, None, ms=ms, detail=detail)
            return
        listed = self._listed(model, usage)
        self.log.finish(
            call_id,
            outcome,
            listed if usage.charged_usd is None else float(usage.charged_usd),
            provider=usage.provider,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cached_tokens=usage.cached_tokens,
            listed_usd=listed,
            ms=ms,
            detail=detail,
        )

    def _listed(self, model: str, usage: Usage) -> float:
        price = self.models[model]["price"]
        fresh = (usage.input_tokens - usage.cached_tokens) * price["input"]
        cached = usage.cached_tokens * price.get("cached", price["input"])
        return (fresh + cached + usage.output_tokens * price["output"]) / 1e6


def _is_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def load_config(path: Path = CONFIG) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def build_pool(key_name: str, purpose: str, log: CallLog, env=os.environ, transport=None) -> ModelPool:
    cfg = load_config()
    k = cfg["keys"][key_name]
    secret = env.get(k["env"], "").strip()
    if not secret:
        raise KeyError(f"{k['env']} is not set")
    reserved_for = frozenset(k.get("reserved_for", []))
    return ModelPool(
        transport=transport or OpenRouter(),
        log=log,
        models=cfg["models"],
        routes={
            r: [m for m in route if m not in k.get("unreachable", [])] for r, route in cfg["routes"].items()
        },
        budget=KeyBudget(key_name, k["cap_usd"], k.get("reserve_usd", 0.0), reserved_for),
        key=secret,
        purpose=purpose,
    )
