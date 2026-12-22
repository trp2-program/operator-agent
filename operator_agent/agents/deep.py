"""Runs an agent that needs several steps and tools, on deepagents, with our own model pool underneath."""

import json
from typing import Any

from deepagents import (
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    create_deep_agent,
    register_harness_profile,
)
from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, convert_to_openai_messages
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.errors import GraphRecursionError

from operator_agent.agents.run import context, tokens_in
from operator_agent.core.store import Store
from operator_agent.registry.loader import Registry

PROVIDER = "operator"
MAX_STEPS = 24
# deepagents insists on read_file, so it stays built in (over an empty in-memory store) but is never offered.
BARE = HarnessProfile(
    general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
    excluded_tools=frozenset({"read_file"}),
)
register_harness_profile(PROVIDER, BARE)


class TooLong(Exception):
    pass


class PoolChat(BaseChatModel):
    """Our model pool as a LangChain chat model. Every call is logged like any other agent's."""

    pool: Any
    store: Any
    agent: Any
    trigger: dict
    tools: list[dict] = []

    @property
    def _llm_type(self) -> str:
        return "operator-pool"

    def _get_ls_params(self, stop=None, **kwargs):
        return {"ls_provider": PROVIDER, "ls_model_type": "chat"}

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"tools": [convert_to_openai_tool(t) for t in tools]})

    def _generate(self, *a, **kw):
        raise NotImplementedError("the pool is asynchronous")

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        sent = convert_to_openai_messages(messages)
        if (size := tokens_in(sent)) > self.agent.context_tokens:
            raise TooLong(f"{self.agent.id} would see {size} tokens, over its {self.agent.context_tokens}")
        reply = await self.pool.complete(
            self.agent.route, sent, max_tokens=self.agent.max_output_tokens, tools=self.tools or None
        )
        calls, bad = [], []
        for c in reply.tool_calls:
            one = {"id": c["id"], "name": c["function"]["name"]}
            try:
                calls.append({**one, "args": json.loads(c["function"]["arguments"] or "{}")})
            except json.JSONDecodeError as e:
                bad.append({**one, "args": c["function"]["arguments"], "error": str(e)})
        self.store.log(
            "step",
            {
                **self.trigger,
                "agent": f"{self.agent.id}@{self.agent.version}",
                "moment": "plan",
                "context": sent,
                "tools": [t["function"]["name"] for t in self.tools],
                "model": reply.model,
                "usd": reply.usage.charged_usd if reply.usage else None,
                "tokens": [reply.usage.input_tokens, reply.usage.output_tokens] if reply.usage else None,
                "action": "called tools" if calls else "answered",
                "reason": [{"tool": c["name"], "args": c["args"]} for c in calls] or reply.text,
            },
        )
        message = AIMessage(content=reply.text, tool_calls=calls, invalid_tool_calls=bad)
        return ChatResult(generations=[ChatGeneration(message=message)])


async def run_deep(
    pool, store: Store, reg: Registry, agent_id: str, parts: dict[str, str], tools: list, *, trigger: dict
) -> bool:
    """Lets the agent work with its tools until it stops. False when it ran out of steps or room."""
    system, user = context(reg, agent_id, parts)
    model = PoolChat(pool=pool, store=store, agent=reg.agents[agent_id], trigger=trigger)
    agent = create_deep_agent(
        model,
        tools,
        system_prompt=system["content"].replace("Answer with JSON only.", "").strip(),
        middleware=[FilesystemMiddleware(tools=["read_file"])],
    )
    try:
        await agent.ainvoke({"messages": [user]}, {"recursion_limit": MAX_STEPS})
    except (GraphRecursionError, TooLong) as e:
        store.log("step", {**trigger, "agent": f"code:{agent_id}", "action": "stopped", "reason": str(e)})
        return False
    return True
