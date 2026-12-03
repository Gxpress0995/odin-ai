import asyncio
import json
import logging
import operator
import time
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import Runnable
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.runtime import Runtime

from app.agent.llm import LlmUnavailableError
from app.agent.prompt import build_system_prompt
from app.config import Settings
from app.log import turn_id
from app.tools.base import ToolContext
from app.tools.registry import run_tool, tool_schemas

log = logging.getLogger(__name__)

FALLBACK = "Sorry, I couldn't put an answer together. Please try rephrasing your question."


# ---------- public types ----------

@dataclass(frozen=True, slots=True)
class ChatTurn:
    role: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True, slots=True)
class ToolCall:
    name: str
    args: dict[str, Any]
    ok: bool
    ms: int


@dataclass(slots=True)
class TurnResult:
    answer: str = ""
    finish_reason: str | None = None
    rounds: int = 0
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    turn_id: str = ""


# ---------- graph ----------

class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    rounds: int        # model calls so far
    final: bool        # last model call had tools disabled
    trace: Annotated[list[ToolCall], operator.add]


@dataclass(frozen=True, slots=True)
class AgentDeps:
    """Per-turn runtime context. Never part of state, never seen by the LLM."""

    ctx: ToolContext
    system_prompt: str
    model: Runnable        # tools enabled
    final_model: Runnable  # tools disabled - must answer
    max_rounds: int


async def _agent_node(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    d = runtime.context
    final = state["rounds"] >= d.max_rounds
    model = d.final_model if final else d.model

    try:
        ai = await model.ainvoke([SystemMessage(d.system_prompt), *state["messages"]])
    except Exception as e:  # provider SDKs raise many types; don't log the message (may echo data)
        log.error("llm call failed: %s", type(e).__name__)
        raise LlmUnavailableError() from e

    return {"messages": [ai], "rounds": state["rounds"] + 1, "final": final}


async def _tools_node(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    ai = state["messages"][-1]
    assert isinstance(ai, AIMessage)
    # Start every tool call first, then wait for all of them together.
    tasks = []
    for tc in ai.tool_calls:
        tasks.append(_run_one(runtime.context.ctx, tc))
    done = await asyncio.gather(*tasks)

    messages = []
    trace = []
    for msg, call in done:
        messages.append(msg)
        trace.append(call)
    return {"messages": messages, "trace": trace}


async def _run_one(ctx: ToolContext, tc: dict[str, Any]) -> tuple[ToolMessage, ToolCall]:
    t0 = time.perf_counter()
    out = await run_tool(ctx, tc["name"], tc.get("args"))  # HrmsAuthError propagates
    ms = int((time.perf_counter() - t0) * 1000)
    ok = "error" not in out
    log.info("tool %s ok=%s %dms", tc["name"], ok, ms)  # never log results (PII)

    msg = ToolMessage(
        content=json.dumps(out, ensure_ascii=False, default=str),
        tool_call_id=tc["id"],
        name=tc["name"],
        status="success" if ok else "error",
    )
    return msg, ToolCall(tc["name"], dict(tc.get("args") or {}), ok, ms)


def _route(state: AgentState) -> str:
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls and not state["final"]:
        return "tools"
    return END


def _build_graph():
    g = StateGraph(AgentState, context_schema=AgentDeps)
    g.add_node("agent", _agent_node)
    g.add_node("tools", _tools_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", _route, {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile()


# ---------- agent ----------

class OdinAgent:
    """Built once at startup. run_turn() is safe to call concurrently."""

    def __init__(self, chat_model: BaseChatModel, settings: Settings) -> None:
        tools = tool_schemas()
        self._model = chat_model.bind_tools(tools)
        self._final_model = chat_model.bind_tools(tools, tool_choice="none")
        self._s = settings
        self._graph = _build_graph()

    async def run_turn(
        self, ctx: ToolContext, history: list[ChatTurn], question: str
    ) -> TurnResult:
        tid = uuid.uuid4().hex[:12]
        reset = turn_id.set(tid)  # every log line in this turn gets [tid]
        try:
            result = await self._run(ctx, history, question)
        finally:
            turn_id.reset(reset)
        result.turn_id = tid
        return result

    async def _run(
        self, ctx: ToolContext, history: list[ChatTurn], question: str
    ) -> TurnResult:
        max_rounds = self._s.llm_max_tool_rounds
        deps = AgentDeps(
            ctx=ctx,
            system_prompt=build_system_prompt(ctx, self._s.timezone),
            model=self._model,
            final_model=self._final_model,
            max_rounds=max_rounds,
        )
        start = [*_history(history, self._s.llm_max_history), HumanMessage(question)]

        state = await self._graph.ainvoke(
            {"messages": start, "rounds": 0, "final": False, "trace": []},
            context=deps,
            config={"recursion_limit": 2 * max_rounds + 5},
        )

        new = state["messages"][len(start):]
        ais = []
        for m in new:
            if isinstance(m, AIMessage):
                ais.append(m)
        last = ais[-1] if ais else None

        result = TurnResult(
            answer=(_text(last) if last else "") or FALLBACK,
            finish_reason=(last.response_metadata or {}).get("finish_reason") if last else None,
            rounds=state["rounds"],
            tool_calls=state["trace"],
        )
        for m in ais:
            usage = m.usage_metadata or {}
            result.input_tokens += usage.get("input_tokens", 0)
            result.output_tokens += usage.get("output_tokens", 0)

        if result.finish_reason in ("length", "MAX_TOKENS"):
            log.warning("answer hit max_tokens (%s)", self._s.llm_max_tokens)

        tool_names = []
        for c in result.tool_calls:
            tool_names.append(c.name)
        log.info(
            "turn done rounds=%d tools=%s in=%d out=%d finish=%s",
            result.rounds, tool_names,
            result.input_tokens, result.output_tokens, result.finish_reason,
        )
        return result


# ---------- helpers ----------

def _history(history: list[ChatTurn], keep: int) -> list[AnyMessage]:
    """Plain text only. Tool data is fetched fresh every turn and never
    accepted from the client."""
    if not keep:
        return []

    # Drop empty turns, then keep only the last `keep`.
    turns = []
    for t in history:
        if t.text.strip():
            turns.append(t)
    turns = turns[-keep:]

    # The conversation must start with the user.
    while turns and turns[0].role != "user":
        turns.pop(0)

    messages: list[AnyMessage] = []
    for t in turns:
        if t.role == "user":
            messages.append(HumanMessage(t.text))
        else:
            messages.append(AIMessage(t.text))
    return messages


def _text(msg: AIMessage) -> str:
    """content is a str (Groq) or a list of parts (Gemini)."""
    c = msg.content
    if isinstance(c, str):
        return c.strip()
    parts = []
    for p in c:
        if isinstance(p, str):
            parts.append(p)
        elif isinstance(p, dict) and p.get("type") == "text":
            parts.append(p.get("text", ""))
    return "".join(parts).strip()