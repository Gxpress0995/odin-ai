from datetime import date
from typing import Annotated, Any

from pydantic import Field, model_validator

from app.tools.base import (
    Tool,
    ToolArgs,
    ToolContext,
    hhmm,
    iso,
    own_rows,
    params,
    pick,
)

MAX_RANGE_DAYS = 366
MAX_DAY_ROWS = 62  # above this, return the summary only

StatusCode = Annotated[str, Field(pattern=r"^[A-Za-z_]{2,30}$")]


class AttendanceArgs(ToolArgs):
    from_date: date = Field(description="First day, YYYY-MM-DD.")
    to_date: date = Field(description="Last day, YYYY-MM-DD (inclusive).")
    status: StatusCode | None = Field(
        default=None,
        description="Only days with this status, e.g. LATE, ABSENT, ON_LEAVE, SHORT_TIME.",
    )

    @model_validator(mode="after")
    def _range(self) -> "AttendanceArgs":
        if self.from_date > self.to_date:
            raise ValueError("from_date must be on or before to_date")

        if (self.to_date - self.from_date).days >= MAX_RANGE_DAYS:
            raise ValueError(f"range must be at most {MAX_RANGE_DAYS} days")

        return self


DAY_FIELDS = {
    "date": "date",
    "status": "status",
    "status_label": "status_display",
    "in": hhmm("in_time"),
    "out": hhmm("out_time"),
    "worked": "worked_hours_hhmm",
    "short_reason": "short_reason",
    "regularized": "is_regularized",
    "note": "note",
}


async def _attendance(ctx: ToolContext, args: AttendanceArgs) -> dict[str, Any]:
    rows = await ctx.hrms.get_all(
        "/api/hrms/attendance/",
        ctx.token,
        params(
            employee=ctx.me.employee_uuid,
            from_date=iso(args.from_date),
            to_date=iso(args.to_date),
            status=args.status.upper() if args.status else None,
        ),
    )

    days = []
    for r in own_rows(rows, ctx.me):
        days.append(pick(r, DAY_FIELDS))
    days.sort(key=lambda d: d["date"] or "")

    # Count here - LLMs are bad at counting long lists.
    counts: dict[str, int] = {}   # LATE -> 4
    labels: dict[str, str] = {}   # LATE -> "Late"
    for d in days:
        status = d["status"]
        counts[status] = counts.get(status, 0) + 1
        labels[status] = d["status_label"]

    summary = []
    for status, n in sorted(counts.items()):
        summary.append({"status": status, "label": labels[status], "days": n})

    out: dict[str, Any] = {
        "from_date": args.from_date.isoformat(),
        "to_date": args.to_date.isoformat(),
        "total_days": len(days),
        "summary": summary,
    }

    if len(days) <= MAX_DAY_ROWS:
        out["days"] = days
    else:
        out["note"] = (
            "Too many days to list. Ask for a shorter range or a status to see each day."
        )
    return out

GET_MY_ATTENDANCE = Tool(
    name="get_my_attendance",
    domain="attendance",
    description=(
        "Get the signed-in employee's own attendance between two dates: a count per "
        "status plus each day's status, punch in/out, worked hours, short-time reason, "
        "regularization and note. Statuses include PRESENT, PRESENT_WFH, LATE, "
        "SHORT_TIME, HALF_DAY, ABSENT, ON_LEAVE, ON_DUTY, HOLIDAY, WEEKEND."
    ),
    args=AttendanceArgs,
    fn=_attendance,
)

TOOLS = [GET_MY_ATTENDANCE]
