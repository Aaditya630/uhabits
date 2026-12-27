"""Tests for the MCP stdio tool surface: exactly four read-only tools."""

from __future__ import annotations

import asyncio
import json

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from loop_mcp.server import create_server

EXPECTED_TOOLS = {
    "list_habits",
    "get_habit",
    "get_habit_history",
    "get_server_settings",
}


class DummyService:
    def __init__(self):
        self.calls = []

    def list_habits(self, include_archived=False):
        self.calls.append(("list_habits", {"include_archived": include_archived}))
        return {"tool": "list_habits", "include_archived": include_archived}

    def get_habit(self, habit, first_weekday=None, midnight_delay=None):
        args = {
            "habit": habit,
            "first_weekday": first_weekday,
            "midnight_delay": midnight_delay,
        }
        self.calls.append(("get_habit", args))
        return {"tool": "get_habit", **args}

    def get_habit_history(
        self,
        habit,
        start_date=None,
        end_date=None,
        first_weekday=None,
        midnight_delay=None,
    ):
        args = {
            "habit": habit,
            "start_date": start_date,
            "end_date": end_date,
            "first_weekday": first_weekday,
            "midnight_delay": midnight_delay,
        }
        self.calls.append(("get_habit_history", args))
        return {"tool": "get_habit_history", **args}

    def get_server_settings(self):
        self.calls.append(("get_server_settings", {}))
        return {"tool": "get_server_settings", "read_only": True}


def test_tool_list_is_exactly_four_read_only_tools():
    service = DummyService()
    mcp = create_server(service)
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    assert len(tools) == 4
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.readOnlyHint is True
        assert tool.annotations.destructiveHint is not True
        assert tool.description
        lowered = f"{tool.name} {tool.description}".lower()
        assert any(
            phrase in lowered
            for phrase in ("read-only", "read only", "no tool can create")
        )
        for forbidden in ("write_habit", "update_habit", "delete_habit", "clear"):
            assert forbidden not in tool.name.lower()


def test_tool_schemas_expose_only_expected_parameters():
    service = DummyService()
    mcp = create_server(service)
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert set(tools["list_habits"].inputSchema["properties"]) == {"include_archived"}
    assert set(tools["get_habit"].inputSchema["properties"]) == {
        "habit",
        "first_weekday",
        "midnight_delay",
    }
    assert tools["get_habit"].inputSchema["required"] == ["habit"]
    assert set(tools["get_habit_history"].inputSchema["properties"]) == {
        "habit",
        "start_date",
        "end_date",
        "first_weekday",
        "midnight_delay",
    }
    assert tools["get_habit_history"].inputSchema["required"] == ["habit"]
    assert tools["get_server_settings"].inputSchema.get("properties", {}) == {}


def test_tools_forward_arguments_and_return_json():
    service = DummyService()
    mcp = create_server(service)

    async def run_calls():
        results = {}
        results["list_habits"] = await mcp.call_tool(
            "list_habits", {"include_archived": True}
        )
        results["get_habit"] = await mcp.call_tool(
            "get_habit",
            {"habit": "Water", "first_weekday": "monday", "midnight_delay": True},
        )
        results["get_habit_history"] = await mcp.call_tool(
            "get_habit_history",
            {
                "habit": "Water",
                "start_date": "2026-12-01",
                "end_date": "2026-12-27",
            },
        )
        results["get_server_settings"] = await mcp.call_tool(
            "get_server_settings", {}
        )
        return results

    results = asyncio.run(run_calls())
    for name, (content_blocks, structured) in results.items():
        payload = json.loads(content_blocks[0].text)
        assert payload == structured
    assert results["list_habits"][1]["include_archived"] is True
    assert results["get_habit"][1] == {
        "tool": "get_habit",
        "habit": "Water",
        "first_weekday": "monday",
        "midnight_delay": True,
    }
    assert results["get_habit_history"][1]["start_date"] == "2026-12-01"
    assert results["get_habit_history"][1]["end_date"] == "2026-12-27"
    assert results["get_server_settings"][1]["read_only"] is True
    with pytest.raises(ToolError):
        asyncio.run(mcp.call_tool("get_habit", {}))

    forwarded = service.calls
    assert ("list_habits", {"include_archived": True}) in forwarded
    assert (
        "get_habit",
        {"habit": "Water", "first_weekday": "monday", "midnight_delay": True},
    ) in forwarded
    # Invalid calls never reach the service.
    assert len([c for c in forwarded if c[0] == "get_habit"]) == 1
