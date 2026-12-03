from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app.agent.graph import ChatTurn, OdinAgent
from app.agent.llm import LlmUnavailableError
from app.clients.errors import HrmsAuthError, HrmsError
from app.config import get_settings
from app.tools.base import build_context

router = APIRouter(tags=["chat"])
_bearer = HTTPBearer(auto_error=False)


class TurnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    text: str = Field(max_length=8000)


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2000)
    history: list[TurnIn] = Field(default_factory=list, max_length=100)


class ToolCallOut(BaseModel):
    name: str
    args: dict[str, Any]
    ok: bool
    ms: int


class DebugOut(BaseModel):
    rounds: int
    finish_reason: str | None
    input_tokens: int
    output_tokens: int
    tool_calls: list[ToolCallOut]


class ChatOut(BaseModel):
    answer: str
    turn_id: str
    debug: DebugOut | None = None  # dev/test only


def _token(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> str:
    if creds is None or not creds.credentials:
        raise HTTPException(401, "Please sign in.", headers={"WWW-Authenticate": "Bearer"})
    return creds.credentials


def _agent(request: Request) -> OdinAgent:
    agent: OdinAgent | None = request.app.state.agent
    if agent is None:
        raise HTTPException(503, LlmUnavailableError.public_message)
    return agent


@router.post("/chat", response_model=ChatOut, response_model_exclude_none=True)
async def chat(
    body: ChatIn,
    request: Request,
    token: str = Depends(_token),
    agent: OdinAgent = Depends(_agent),
) -> ChatOut:
    s = get_settings()

    history = []
    for t in body.history:
        history.append(ChatTurn(t.role, t.text))

    try:
        ctx = await build_context(request.app.state.hrms, token, s)
        res = await agent.run_turn(ctx, history, body.question)
    except HrmsAuthError as e:
        raise HTTPException(401, e.public_message, headers={"WWW-Authenticate": "Bearer"})
    except HrmsError as e:  # e.g. no employee profile, Django down
        raise HTTPException(503, e.public_message)
    except LlmUnavailableError as e:
        raise HTTPException(503, e.public_message)

    out = ChatOut(answer=res.answer, turn_id=res.turn_id)
    if s.env != "prod":
        tool_calls = []
        for c in res.tool_calls:
            tool_calls.append(ToolCallOut(name=c.name, args=c.args, ok=c.ok, ms=c.ms))

        out.debug = DebugOut(
            rounds=res.rounds,
            finish_reason=res.finish_reason,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            tool_calls=tool_calls,
        )
    return out
