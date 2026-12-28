"""Buyer discovery and read-only inventory exports under changing access and load."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from integrations.grok.stdio_bridge import ALLOWED_TOOLS
from integrations.pilot import agent
from mcp_server.errors import authentication_error, rate_limit_error
from tests.test_agent_api import _StubAuthService, _StubStatsService, _client, _context


def test_single_buyer_listing_honors_revoked_seat_grant():
    auth = _StubAuthService(buyer_ids=["buyer-1", "buyer-2"])
    stats = _StubStatsService()
    client = _client(stats, auth, _context(role="read"))

    assert client.get("/api/agent/v1/buyers").json()["buyers"] == [
        {"buyer_id": "buyer-1"}
    ]
    auth.buyer_ids.remove("buyer-1")
    response = client.get("/api/agent/v1/buyers")
    assert response.status_code == 200
    assert response.json()["buyers"] == []
    assert stats.list_buyers_calls[-1]["buyer_ids"] == []


def _reply(**payload):
    return SimpleNamespace(
        is_error=False, content=[SimpleNamespace(text=json.dumps(payload))]
    )


@pytest.mark.asyncio
async def test_export_rate_limit_retries_same_page_without_duplicates(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(agent.asyncio, "sleep", sleep)
    session = AsyncMock()
    session.list_tools.return_value = SimpleNamespace(
        tools=[SimpleNamespace(name=name) for name in ALLOWED_TOOLS]
    )
    seat = {"buyer_id": "101", "active": True}
    session.call_tool.side_effect = [
        _reply(scope={"source": "token_hard_scope"}, buyers=[seat]),
        _reply(buyer_id="101"),
        _reply(buyer=seat),
        _reply(buyer_id="101", grain="app", rows=[{"id": 1}], next_offset=50),
        rate_limit_error(2),
        _reply(buyer_id="101", grain="app", rows=[{"id": 2}], next_offset=None),
    ]
    result = await agent.onboard(
        session, "101", "2026-01-01", "2026-01-02", export="app"
    )
    assert result["rows"] == [{"id": 1}, {"id": 2}]
    calls = session.call_tool.await_args_list
    assert calls[-2] == calls[-1]
    assert calls[-1].args[1]["offset"] == 50
    sleep.assert_awaited_once_with(2)


@pytest.mark.asyncio
async def test_retry_stops_at_limit_and_never_retries_credentials(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(agent.asyncio, "sleep", sleep)
    session = AsyncMock()
    session.call_tool.side_effect = rate_limit_error(1)
    with pytest.raises(agent.SetupError, match="Rate limited"):
        await agent.call(session, "list_buyers")
    assert session.call_tool.await_count == agent.MAX_RATE_LIMIT_RETRIES + 1
    assert sleep.await_count == agent.MAX_RATE_LIMIT_RETRIES

    session.call_tool.reset_mock()
    sleep.reset_mock()
    session.call_tool.side_effect = authentication_error()
    with pytest.raises(agent.SetupError, match="token scope"):
        await agent.call(session, "list_buyers")
    session.call_tool.assert_awaited_once()
    sleep.assert_not_awaited()
