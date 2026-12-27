"""MCP entry point. This server exposes read-only tools only."""

from __future__ import annotations

import sys
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .config import Config, ConfigError, load_config
from .service import LoopService


def create_server(service: LoopService) -> FastMCP:
    mcp = FastMCP(
        "loop-habits-readonly",
        instructions=(
            "Read-only access to the user's Loop Habit Tracker data synced to "
            "Supabase. Statistics are exact ports of Loop's habit detail screen. "
            "No tool can create, edit, delete, or clear data."
        ),
    )
    read_only = ToolAnnotations(readOnlyHint=True)

    @mcp.tool(
        name="list_habits",
        description=(
            "List non-deleted habits from Supabase (archived hidden by default). "
            "Read-only: returns schedule, type, target, color, and reminder metadata."
        ),
        annotations=read_only,
    )
    def list_habits(include_archived: bool = False) -> dict[str, Any]:
        return service.list_habits(include_archived=include_archived)

    @mcp.tool(
        name="get_habit",
        description=(
            "Get all Loop detail-screen statistics for one habit (UUID, exact name, "
            "or unique name substring): overview, current/over-time score, history "
            "and calendar, streaks, frequency chart, numerical targets, and bar chart. "
            "Read-only and uses all pages of cloud history."
        ),
        annotations=read_only,
    )
    def get_habit(
        habit: str,
        first_weekday: Optional[str] = None,
        midnight_delay: Optional[bool] = None,
    ) -> dict[str, Any]:
        return service.get_habit(
            habit=habit,
            first_weekday=first_weekday,
            midnight_delay=midnight_delay,
        )

    @mcp.tool(
        name="get_habit_history",
        description=(
            "Get day-by-day original/computed entries, notes, score, and history "
            "square for one habit. Dates are YYYY-MM-DD; defaults to the full "
            "history shown on Loop's detail screen. Read-only."
        ),
        annotations=read_only,
    )
    def get_habit_history(
        habit: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        first_weekday: Optional[str] = None,
        midnight_delay: Optional[bool] = None,
    ) -> dict[str, Any]:
        return service.get_habit_history(
            habit=habit,
            start_date=start_date,
            end_date=end_date,
            first_weekday=first_weekday,
            midnight_delay=midnight_delay,
        )

    @mcp.tool(
        name="get_server_settings",
        description=(
            "Show the read-only server's effective today, timezone, first weekday, "
            "midnight-delay setting, chart bucket sizes, and phone-setting warnings. "
            "Never returns credentials."
        ),
        annotations=read_only,
    )
    def get_server_settings() -> dict[str, Any]:
        return service.get_server_settings()

    return mcp


def main() -> None:
    try:
        config: Config = load_config()
        config.validate()
        service = LoopService(config)
        mcp = create_server(service)
    except (ConfigError, ValueError) as exc:
        print(f"loop-mcp configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    except Exception as exc:
        print(f"loop-mcp startup error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    try:
        mcp.run(transport="stdio")
    finally:
        service.close()


if __name__ == "__main__":
    main()
