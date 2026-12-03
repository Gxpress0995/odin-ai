import asyncio
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from app.tools.base import (
    Tool,
    ToolArgs,
    ToolContext,
    day,
    iso,
    leave_year_of,
    leave_year_window,
    num,
    own_rows,
    params,
    pick,
)

Code = Annotated[str, Field(pattern=r"^[A-Za-z]{1,10}$")]
CODE_HELP = "Leave type code such as CL or PL. Omit for all types."


# ---------- get_my_leave_balance ----------
class LeaveBalanceArgs(ToolArgs):
    leave_type_code: Code | None = Field(default=None, description=CODE_HELP)
    leave_year: int | None = Field(
        default=None,
        ge=2000,
        le=2100,
        description="Leave year, named by the calendar year it starts in. Omit for the current leave year.",
    )


BALANCE_FIELDS = {
    "leave_type": "leave_type_detail.code",
    "name": "leave_type_detail.name",
    "allocated": num("allocated"),
    "carried_forward": num("carried_forward"),
    "adjusted": num("adjusted"),
    "used": num("used"),
    "balance": num("balance"),
}

ADJUSTMENT_FIELDS = {
    "leave_type": "leave_type_detail.code",
    "type": "adjustment_type",  # CREDIT / DEBIT
    "category": "category",  # GENERAL / LATE_COMING
    "month": "month",
    "days": num("days"),
    "reason": "reason",
    "late_dates": "late_dates",
    "on": day("created_at"),
}


async def _leave_balance(ctx: ToolContext, args: LeaveBalanceArgs) -> dict[str, Any]:
    year = args.leave_year or leave_year_of(ctx.today, ctx.leave_year_start_month)
    start, end = leave_year_window(year, ctx.leave_year_start_month)
    who = {"employee": ctx.me.employee_uuid, "year": year}

    balances, adjustments = await asyncio.gather(
        ctx.hrms.get_all("/api/hrms/leave-balances/", ctx.token, who),
        ctx.hrms.get_all("/api/hrms/leave-adjustments/", ctx.token, who),
    )

    # Yearly rows only (month is null) - that's the balance the user sees.
    rows = []

    for r in own_rows(balances, ctx.me):

        if r.get("month") is None:
            selected_row = pick(r, BALANCE_FIELDS)
            rows.append(selected_row)

    adj = []

    for r in own_rows(adjustments, ctx.me):
        selected_row = pick(r, ADJUSTMENT_FIELDS)
        adj.append(selected_row)

    if args.leave_type_code:
        code = args.leave_type_code.upper()

        matching_rows = []
        for r in rows:
            if r["leave_type"] == code:
                matching_rows.append(r)
        rows = matching_rows

        matching_adj = []
        for a in adj:
            if a["leave_type"] == code:
                matching_adj.append(a)
        adj = matching_adj

    return {
        "leave_year": year,
        "leave_year_start": start.isoformat(),
        "leave_year_end": end.isoformat(),
        "employment_status": ctx.me.employment_status,
        "probation_end_date": ctx.me.probation_end_date,
        "balances": sorted(rows, key=lambda r: r["leave_type"] or ""),
        "adjustments": adj,
    }


GET_MY_LEAVE_BALANCE = Tool(
    name="get_my_leave_balance",
    domain="leave",
    description=(
        "Get the signed-in employee's own leave balances for a leave year: allocated, "
        "carried forward, adjusted, used and remaining balance per leave type. Also "
        "returns manual and late-coming adjustments with reasons, and the employee's "
        "probation status. Use for any 'how many leaves do I have' question."
    ),
    args=LeaveBalanceArgs,
    fn=_leave_balance,
)

# ---------- list_my_leave_requests ----------

MAX_REQUESTS = 50


class LeaveRequestsArgs(ToolArgs):
    status: Literal["PENDING", "APPROVED", "REJECTED", "CANCELLED"] | None = Field(
        default=None, description="Only requests with this status. Omit for all."
    )

    leave_type_code: Code | None = Field(default=None, description=CODE_HELP)

    from_date: date | None = Field(
        default=None,
        description="Only leaves starting on/after this date (YYYY-MM-DD).",
    )

    to_date: date | None = Field(
        default=None, description="Only leaves ending on/before this date (YYYY-MM-DD)."
    )

    @field_validator("status", mode="before")
    @classmethod
    def _upper(cls, v: Any) -> Any:
        return v.upper() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _range(self) -> "LeaveRequestsArgs":
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValueError("from_date must be on or before to_date")
        return self

REQUEST_FIELDS = {
    "leave_type": "leave_type_detail.code",
    "leave_type_name": "leave_type_detail.name",
    "from_date": "from_date",
    "to_date": "to_date",
    "days": num("days"),
    "half_day_period": "half_day_period",
    "status": "status",
    "reason": "reason",
    "rejection_reason": "rejection_reason",
    "actioned_by": "actioned_by_name",
    "actioned_on": day("actioned_at"),
    "applied_on": day("created_at"),
}

async def _leave_requests(ctx: ToolContext, args: LeaveRequestsArgs) -> dict[str, Any]:
    rows = await ctx.hrms.get_all(
        "/api/hrms/leave-requests/",
        ctx.token,
        params(
            employee=ctx.me.employee_uuid,
            status=args.status,
            leave_type_code=args.leave_type_code,
            from_date=iso(args.from_date),
            to_date=iso(args.to_date),
        ),
    )
    items = []
    for r in own_rows(rows, ctx.me):
        items.append(pick(r, REQUEST_FIELDS))
    items.sort(key=lambda r: r["from_date"] or "")
    return {
        "count": len(items),
        "requests": items[-MAX_REQUESTS:],
        "truncated": len(items) > MAX_REQUESTS,
    }


LIST_MY_LEAVE_REQUESTS = Tool(
    name="list_my_leave_requests",
    domain="leave",
    description=(
        "List the signed-in employee's own leave applications: dates, days, status "
        "(PENDING, APPROVED, REJECTED, CANCELLED), reason, rejection reason and who "
        "actioned them. Date filters return leaves that fall entirely inside the "
        "window. Pending leaves are not yet deducted from the balance."
    ),
    args=LeaveRequestsArgs,
    fn=_leave_requests,
)

# ---------- get_leave_rules ----------

class LeaveRulesArgs(ToolArgs):
    leave_type_code: Code | None = Field(default=None, description=CODE_HELP)

RULE_FIELDS = {
    "code": "code",
    "name": "name",
    "annual_quota": num("annual_quota"),
    "accrual_per_month": num("accrual_per_month"),
    "monthly_limit": num("monthly_limit"),
    "can_carry_forward": "can_carry_forward",
    "carry_forward_lapses_at_year_end": "carry_forward_lapses_at_fy_end",
    "is_encashable": "is_encashable",
    "usable_during_probation": "usable_during_probation",
    "usable_during_notice": "usable_during_notice",
    "accrues_during_probation": "accrues_during_probation",
    "is_unpaid": "is_lwp",
    "requires_document": "requires_document",
    "max_consecutive_days": "max_consecutive_days",
    "min_notice_days": "min_notice_days",
    "allows_half_day": "allows_half_day",
}

async def _leave_rules(ctx: ToolContext, args: LeaveRulesArgs) -> dict[str, Any]:
    rows = await ctx.hrms.get_all("/api/hrms/leave-types/active/", ctx.token)
    rules = []
    for r in rows:
        rules.append(pick(r, RULE_FIELDS))

    if args.leave_type_code:
        code = args.leave_type_code.upper()
        matching = []
        for r in rules:
            if r["code"] == code:
                matching.append(r)
        rules = matching
    return {"leave_types": sorted(rules, key=lambda r: r["code"] or "")}


GET_LEAVE_RULES = Tool(
    name="get_leave_rules",
    domain="leave",
    description=(
        "Get the rules for the company's active leave types: annual quota, accrual, "
        "carry forward, encashment, use during probation or notice period, notice "
        "days, max consecutive days, half-day support and document needs. A leave "
        "type not listed here is not offered by the company."
    ),
    args=LeaveRulesArgs,
    fn=_leave_rules,
)

TOOLS = [GET_MY_LEAVE_BALANCE, LIST_MY_LEAVE_REQUESTS, GET_LEAVE_RULES]
