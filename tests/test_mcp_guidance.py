"""Tests for RTBcat MCP calm instructions, playbooks (prompts), glossary resources, and guide tool."""

from __future__ import annotations

import pytest

from tests.mcp_server_test_support import MCPHarness


@pytest.mark.asyncio
async def test_server_publishes_calm_instructions() -> None:
    async with MCPHarness() as harness:
        instructions = harness.app.mcp_server.instructions or ""
        assert "calm, concise" in instructions.lower()
        assert "never dump raw json" in instructions.lower()
        assert "private mode" in instructions.lower()
        assert "shared mode" in instructions.lower()


@pytest.mark.asyncio
async def test_builtin_playbooks_list_and_render() -> None:
    async with MCPHarness() as harness:
        prompts = await harness.app.mcp_server.list_prompts()
        names = {p.name for p in prompts}
        assert names == {
            "daily_briefing",
            "qps_waste_audit",
            "expand_winning_apps",
            "private_conversion_join",
            "before_after_check",
        }

        waste = await harness.app.mcp_server.get_prompt(
            "qps_waste_audit", {"buyer_id": "7942355670", "dimension": "publisher"}
        )
        waste_text = waste.messages[0].content.text
        assert "7942355670" in waste_text
        assert "publisher" in waste_text
        assert "rtbcat_find_wasted_qps" in waste_text
        assert "rtbcat_simulate_qps_reduction" in waste_text

        private_join = await harness.app.mcp_server.get_prompt(
            "private_conversion_join", {"buyer_id": "7942355670", "grain": "app_country"}
        )
        join_text = private_join.messages[0].content.text
        assert "do not ask the user to upload conversions" in join_text.lower()
        assert "app_country" in join_text


@pytest.mark.asyncio
async def test_builtin_glossary_and_quickstart_resources() -> None:
    async with MCPHarness() as harness:
        resources = await harness.app.mcp_server.list_resources()
        uris = {str(r.uri) for r in resources}
        assert uris == {
            "rtbcat://docs/glossary",
            "rtbcat://docs/quickstart",
            "rtbcat://docs/conversion-modes",
        }

        glossary_chunks = await harness.app.mcp_server.read_resource(
            "rtbcat://docs/glossary"
        )
        glossary_text = "\n".join(str(chunk.content) for chunk in glossary_chunks)
        assert "Bid Requests" in glossary_text
        assert "Reached Queries" in glossary_text
        assert "spend_micros" in glossary_text

        conv_chunks = await harness.app.mcp_server.read_resource(
            "rtbcat://docs/conversion-modes"
        )
        conv_text = "\n".join(str(chunk.content) for chunk in conv_chunks)
        assert "Option A" in conv_text
        assert "Option B" in conv_text
        assert "AppsFlyer" in conv_text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("topic", "expected_snippet"),
    [
        ("overview", "Calm Quickstart"),
        ("quickstart", "Cut Wasted QPS"),
        ("glossary", "Bid Requests"),
        ("playbooks", "qps_waste_audit"),
        ("conversion_modes", "Private Conversions"),
    ],
)
async def test_get_guide_tool_works_without_api_calls(
    topic: str,
    expected_snippet: str,
) -> None:
    async with MCPHarness() as harness:
        message = await harness.call_tool("rtbcat_get_guide", {"topic": topic})
        text = message["result"]["content"][0]["text"]
        assert expected_snippet in text
        assert not message["result"].get("isError")
