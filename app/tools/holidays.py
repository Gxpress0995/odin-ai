from typing import Any

from pydantic import Field

from app.tools.base import Tool, ToolArgs, ToolContext, pick

class HolidaysArgs(ToolArgs):
    year: int | None = Field(
        default=None, ge=2000, le=2100,
        description="Calendar year (Jan-Dec). Omit for the current year.",
    )
    upcoming_only: bool = Field(default=False, description="Only holidays from today onwards.")

HOLIDAY_FIELDS = {
    "date": "date",
    "day": "day_of_week",
    "name": "name",
    "optional": "is_optional",
    "type": "holiday_type",
    "description": "description",
    "applies_to_everyone": lambda r: r.get("applies_to") == "ALL",
}

async def _holidays(ctx: ToolContext, args: HolidaysArgs) -> dict[str, Any]:
    if args.upcoming_only:
        rows = await ctx.hrms.get_all("/api/hrms/public-holidays/upcoming/", ctx.token)

        if args.year:
            in_year = []
            for r in rows:
                if str(r.get("date", "")).startswith(f"{args.year}-"):
                    in_year.append(r)
            rows = in_year

    else:
        year = args.year or ctx.today.year
        rows = await ctx.hrms.get_all("/api/hrms/public-holidays/", ctx.token, {"year": year})

    holidays = []
    for r in rows:
        holidays.append(pick(r, HOLIDAY_FIELDS))
    holidays.sort(key=lambda h: h["date"] or "")

    return {"today": ctx.today.isoformat(), "holidays": holidays}

LIST_HOLIDAYS = Tool(
    name="list_holidays",
    domain="holidays",
    description=(
        "List public holidays that apply to the signed-in employee for a calendar "
        "year, or only upcoming ones. Optional holidays are not automatic days off: "
        "the employee must apply leave to take them."
    ),
    args=HolidaysArgs,
    fn=_holidays,
)

TOOLS = [LIST_HOLIDAYS]
