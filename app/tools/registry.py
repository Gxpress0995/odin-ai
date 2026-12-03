import json
import logging
import re
from collections.abc import Collection, Iterable
from typing import Any, get_args

from pydantic import ValidationError

from app.clients.errors import HrmsAuthError, HrmsError
from app.tools import attendance, holidays, leave
from app.tools.base import Domain, Tool, ToolArgs, ToolContext

log = logging.getLogger(__name__)

MAX_RESULT_CHARS = 12_000

_NAME = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
# Week 1 is self-service only: who the user is comes from ctx.me, never from args.
# Loosen this when manager tools arrive.
_FORBIDDEN_ARGS = {
    "employee", "employee_id", "employee_uuid", "employee_code",
    "user", "user_id", "token",
}


def _build(*groups: Iterable[Tool]) -> dict[str, Tool]:
    all_tools: list[Tool] = []
    for g in groups:
        for t in g:
            all_tools.append(t)

    out: dict[str, Tool] = {}
    for t in all_tools:
        problems = []
        if t.name in out:
            problems.append("duplicate name")
        if not _NAME.match(t.name):
            problems.append("name must be snake_case")
        if t.domain not in get_args(Domain):
            problems.append(f"unknown domain {t.domain!r}")
        if not issubclass(t.args, ToolArgs):
            problems.append("args must subclass ToolArgs")
        elif bad := set(t.args.model_fields) & _FORBIDDEN_ARGS:
            problems.append(f"identity args not allowed: {sorted(bad)}")
        elif "$defs" in t.args.model_json_schema():
            problems.append("nested models not supported (to_llm_schema drops $ref)")
        if len(t.description) < 40:
            problems.append("description too short for the model to choose well")
        if problems:
            raise RuntimeError(f"tool {t.name}: {'; '.join(problems)}")
        out[t.name] = t
    return out


TOOLS: dict[str, Tool] = _build(leave.TOOLS, attendance.TOOLS, holidays.TOOLS)


def offered(domains: Collection[str] | None = None) -> dict[str, Tool]:
    """Tools offered this turn. None = all. Later: also filter by role."""
    if domains is None:
        return TOOLS
    out = {}
    for name, t in TOOLS.items():
        if t.domain in domains:
            out[name] = t
    return out


def tool_schemas(domains: Collection[str] | None = None) -> list[dict[str, Any]]:
    schemas = []
    for t in offered(domains).values():
        schemas.append(t.schema())
    return schemas


async def run_tool(
    ctx: ToolContext,
    name: str,
    raw_args: Any,
    domains: Collection[str] | None = None,
) -> dict[str, Any]:
    """Run one LLM tool call. Bad input and HRMS errors come back as a short
    {"error": ...} the model can relay. Auth errors raise: the whole chat turn
    must end with 401 so the UI signs the user in again."""
    tool = offered(domains).get(name)
    if tool is None:
        return {"error": f"Unknown tool '{name}'."}

    try:
        args = tool.args.model_validate(raw_args or {})
    except ValidationError as e:
        details = []
        for err in e.errors():
            details.append(_fmt(err))
        return {"error": "Invalid arguments", "details": details}

    try:
        out = await tool.fn(ctx, args)
    except HrmsAuthError:
        raise
    except HrmsError as e:
        log.warning("tool %s failed: status=%s detail=%s", name, e.status, e.detail)
        return {"error": e.public_message}

    size = len(json.dumps(out, ensure_ascii=False, default=str))
    if size > MAX_RESULT_CHARS:
        log.warning("tool %s result too large: %d chars", name, size)
        return {
            "error": "That returned too much data. Ask for a shorter date range or one leave type."
        }
    return out


def _fmt(err: Any) -> str:
    # loc is a path like ("from_date",) -> "from_date"
    parts = []
    for p in err["loc"]:
        parts.append(str(p))
    where = ".".join(parts) or "arguments"
    return f"{where}: {err['msg']}"
