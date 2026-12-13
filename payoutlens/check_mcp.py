"""Launch the real stdio server, negotiate, discover tools and verify their results."""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check():
    params = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).with_name("mcp_server.py"))]
    )
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        await client.initialize()
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == {
            "business_snapshot",
            "forecast_cash",
            "compare_recovery",
            "bank_summary",
            "list_cases",
            "trace_payout",
            "search_guidance",
            "analyze_payout",
        }
        assert all(t.annotations.readOnlyHint for t in tools)
        cases = await client.call_tool("list_cases", {})
        assert not cases.isError and "offset" in str(cases.content)
        trace = await client.call_tool("trace_payout", {"case_id": "offset"})
        assert not trace.isError
        result = trace.structuredContent["result"]
        assert result["cash_difference"] == result["sales_difference"] == 0
        assert result["missing"] == ["O-105"] and result["possible_extra"] == 10000
        notes = await client.call_tool(
            "search_guidance", {"question": "duplicate income sale twice"}
        )
        assert not notes.isError and notes.structuredContent["sources"][0]["id"] == "D1"
        demo = json.loads((Path(__file__).parent / "examples/cafe.json").read_text("utf-8"))
        check = await client.call_tool("analyze_payout", {"payout": demo})
        assert not check.isError and check.structuredContent["possible_extra"] == 10000
        snap = await client.call_tool("business_snapshot", {})
        assert not snap.isError and snap.structuredContent["cash"] == 2846250
        projection = await client.call_tool("forecast_cash", {"delay_days": 7})
        assert not projection.isError and projection.structuredContent["scenario"]["gap"] == 191750
        shifted = await client.call_tool(
            "compare_recovery", {"invoice": "INV-8280", "amount_cents": 200000}
        )
        assert not shifted.isError and shifted.structuredContent["new_low"] == 1808250
        assert (
            shifted.structuredContent["minimum"] == 191750
            and shifted.structuredContent["remaining_gap"] == 0
        )
        assert (
            shifted.structuredContent["ending"]
            == projection.structuredContent["scenario"]["ending"]
        )
        state = await client.call_tool("bank_summary", {})
        assert (
            not state.isError
            and state.structuredContent["unmatched"] == 5
            and state.structuredContent["no_candidate"] == 1
        )
        assert "rows" not in state.structuredContent
        print("MCP passed. All eight read-only tools responded over stdio.")


if __name__ == "__main__":
    asyncio.run(check())
