"""One OpenRouter call, adapted from Week 2's transports."""

import asyncio
from dataclasses import dataclass, field

import openai

BASE_URL = "https://openrouter.ai/api/v1"


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    charged_usd: float | None = None
    provider: str = ""


@dataclass
class Reply:
    text: str
    model: str
    usage: Usage | None = None
    tool_calls: list[dict] = field(default_factory=list)


class CallFailed(Exception):
    """No usable answer. usage=None means we may have been charged and don't know how much."""

    def __init__(self, kind: str, detail: str, usage: Usage | None = None, rest_s: float = 0.0):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail, self.usage, self.rest_s = kind, detail, usage, rest_s


def _retry_after(err: openai.APIStatusError) -> float:
    try:
        return float(err.response.headers.get("retry-after", 60))
    except (TypeError, ValueError):
        return 60.0


def _failure(err: openai.APIError) -> CallFailed:
    free = Usage()
    detail = str(err)[:300]
    if isinstance(err, openai.RateLimitError):
        return CallFailed("rate_limited", detail, free, rest_s=_retry_after(err))
    if isinstance(err, openai.PermissionDeniedError):
        if any(word in detail.lower() for word in ("moderation", "flagged")):
            return CallFailed("refused", detail, free)
        if "limit exceeded" in detail.lower():
            return CallFailed("key_limit", detail, free)
        # seen to clear within seconds, so a long rest would cost more than another try
        return CallFailed("blocked", detail, free, rest_s=600)
    if isinstance(err, openai.APIStatusError):
        return CallFailed("error", detail, free, rest_s=300 if err.status_code >= 500 else 0)
    if isinstance(err, openai.APITimeoutError):
        return CallFailed("timeout", detail)
    return CallFailed("error", detail, rest_s=300)


class OpenRouter:
    def __init__(self, base_url: str = BASE_URL, timeout_s: float = 60.0):
        self.base_url, self.timeout_s = base_url, timeout_s
        self._clients: dict[str, openai.AsyncOpenAI] = {}

    def _client(self, key: str) -> openai.AsyncOpenAI:
        if key not in self._clients:
            self._clients[key] = openai.AsyncOpenAI(
                api_key=key, base_url=self.base_url, timeout=self.timeout_s, max_retries=0
            )
        return self._clients[key]

    async def complete(
        self,
        key: str,
        model: str,
        messages: list[dict],
        ceiling: dict,
        max_tokens: int,
        schema: dict | None = None,
        tools: list[dict] | None = None,
    ) -> Reply:
        # without a ceiling, the fastest provider cost 5x the cheapest in Week 2
        routing = {
            "sort": "throughput",
            "max_price": {"prompt": ceiling["input"], "completion": ceiling["output"]},
        }
        kwargs: dict = {}
        if schema:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": schema, "strict": True},
            }
        if tools:
            kwargs["tools"] = tools
        if schema or tools:
            routing["require_parameters"] = True
        try:
            # keep-alive bytes from a busy provider hide a stall from the client's own timeout
            async with asyncio.timeout(2 * self.timeout_s):
                r = await self._client(key).chat.completions.create(
                    model=model,
                    messages=messages,
                    max_tokens=max_tokens,
                    extra_body={"provider": routing, "usage": {"include": True}},
                    **kwargs,
                )
        except TimeoutError as e:
            raise CallFailed("timeout", f"no full answer in {2 * self.timeout_s:.0f} s") from e
        except openai.APIError as e:
            raise _failure(e) from e
        return _read(r, model)


def _read(r, model: str) -> Reply:
    usage = None
    if r.usage:
        details = r.usage.prompt_tokens_details
        usage = Usage(
            input_tokens=r.usage.prompt_tokens,
            output_tokens=r.usage.completion_tokens,
            cached_tokens=(details.cached_tokens or 0) if details else 0,
            charged_usd=(r.usage.model_extra or {}).get("cost"),
            provider=(r.model_extra or {}).get("provider") or "",
        )
    if not r.choices:
        raise CallFailed("error", str((r.model_extra or {}).get("error") or "no choices"), usage)
    choice = r.choices[0]
    if choice.finish_reason == "content_filter":
        raise CallFailed("refused", "stopped by the provider's filter", usage)
    if choice.finish_reason == "length":
        raise CallFailed("cut_off", "answer cut off", usage)
    calls = [c.model_dump(exclude_none=True) for c in choice.message.tool_calls or []]
    if not calls and not choice.message.content:
        raise CallFailed("empty", "empty answer", usage)
    return Reply(choice.message.content or "", model, usage, calls)
