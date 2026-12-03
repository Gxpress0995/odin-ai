"""Shared plumbing for Odin's read-only tools."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.clients.hrms import HrmsClient, Principal
from app.config import Settings
from app.tools.schema import to_llm_schema

log = logging.getLogger(__name__)

Domain = Literal["leave", "attendance", "holidays", "policy"]

@dataclass(frozen=True, slots=True)
class ToolContext:
    """Built by the server once per chat turn. The LLM never sees or sets it."""

    hrms: HrmsClient
    token: str
    me: Principal
    today: date
    leave_year_start_month: int = 4

async def build_context(hrms: HrmsClient, token: str, settings: Settings) -> ToolContext:
    return ToolContext(
        hrms=hrms,
        token=token,
        me=await hrms.me(token),
        today=datetime.now(settings.tz).date(),
        leave_year_start_month=settings.leave_year_start_month,
    )

class ToolArgs(BaseModel):
    """Unknown keys are rejected, so the LLM can't sneak in an `employee` id."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    domain: Domain
    description: str
    args: type[ToolArgs]
    fn: Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]

    def schema(self) -> dict[str, Any]:
        """What the LLM sees. OpenAI function format; LangChain converts it for Gemini."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": to_llm_schema(self.args.model_json_schema()),
            },
        }


# ---------- field allowlisting ----------

Getter = str | Callable[[dict[str, Any]], Any]

def dig(row: dict[str, Any], path: str) -> Any:
    """row["a"]["b"] for "a.b"; None if any step is missing."""
    value: Any = row
    for key in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def pick(row: dict[str, Any], fields: dict[str, Getter]) -> dict[str, Any]:
    """New dict with ONLY the allowlisted fields."""
    out = {}
    for name, src in fields.items():
        if callable(src):
            out[name] = src(row)       # a getter like num("days")
        else:
            out[name] = dig(row, src)  # a path like "leave_type_detail.code"
    return out

def num(path: str) -> Callable[[dict[str, Any]], float | None]:
    """DRF sends decimals as strings ("7.0"); give the LLM real numbers."""

    def get(row: dict[str, Any]) -> float | None:
        v = dig(row, path)
        return None if v in (None, "") else float(v)

    return get


def day(path: str) -> Callable[[dict[str, Any]], str | None]:
    """"2026-11-17T10:05:00+05:30" -> "2026-11-17"."""

    def get(row: dict[str, Any]) -> str | None:
        v = dig(row, path)
        return str(v)[:10] if v else None

    return get


def hhmm(path: str) -> Callable[[dict[str, Any]], str | None]:
    """"10:05:00" -> "10:05"."""

    def get(row: dict[str, Any]) -> str | None:
        v = dig(row, path)
        return str(v)[:5] if v else None

    return get


def own_rows(rows: list[dict[str, Any]], me: Principal) -> list[dict[str, Any]]:
    """Second line of defence: managers/HR can see other people's rows, so drop
    anything that isn't the caller's even though we always send ?employee=<me>."""
    mine = []
    for r in rows:
        if str(dig(r, "employee_detail.id")) == me.employee_uuid:
            mine.append(r)
    if len(mine) != len(rows):
        log.error("dropped %d row(s) not owned by %s", len(rows) - len(mine), me.employee_code)
    return mine


def params(**kw: Any) -> dict[str, Any]:
    """Query params without the Nones."""
    out = {}
    for k, v in kw.items():
        if v is not None:
            out[k] = v
    return out


def iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


# ---------- leave year ----------

def leave_year_of(d: date, start_month: int) -> int:
    """Named after the year it starts in: Apr 2026 - Mar 2027 -> 2026."""
    return d.year if d.month >= start_month else d.year - 1


def leave_year_window(year: int, start_month: int) -> tuple[date, date]:
    start = date(year, start_month, 1)
    end = date(year + 1, start_month, 1) - timedelta(days=1)
    return start, end
