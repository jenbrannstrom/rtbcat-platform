"""Tests for Private-Mode inventory filters/limit and aggregate S2S/AppsFlyer conversions in MCP."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from services import inventory_evidence
from services.agent_optimization import OPERATIONS
from services.optimization_models import Review
from tests.mcp_server_test_support import MCPHarness


def test_review_model_validates_private_mode_filters_and_limit() -> None:
    req = Review(
        buyer_id="7942355670",
        start_date=date(2026, 12, 27),
        end_date=date(2026, 12, 27),
        grain="app_country",
        min_spend_micros=1_000_000,
        property_ids=[" 259870 ", "com.optiktv", "259870"],
        country="Canada",
        limit=250,
    )
    assert req.property_ids == ["259870", "com.optiktv"]
    assert req.limit == 250
    assert req.min_spend_micros == 1_000_000
    assert req.country == "Canada"

    with pytest.raises(ValidationError):
        Review(buyer_id="7942355670", limit=501)

    with pytest.raises(ValidationError):
        Review(buyer_id="7942355670", min_spend_micros=-1)

    with pytest.raises(ValidationError):
        Review(buyer_id="7942355670", property_ids=["   "])


@pytest.mark.asyncio
async def test_inventory_daily_applies_min_spend_property_ids_country_and_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def fake_query(sql: str, *params: object):
        captured["sql"] = sql
        captured["params"] = params
        return [
            {
                "metric_date": date(2026, 12, 27),
                "billing_id": "198363911721",
                "creative_id": None,
                "publisher_id": None,
                "inventory_type": "app",
                "property_id": "259870",
                "placement_id": None,
                "country": "Canada",
                "ad_format": None,
                "creative_size": None,
                "app_name": "STACKTV (259870)",
                "days_observed": 1,
                "requests": None,
                "reached_queries": 3316,
                "impressions": 3098,
                "spend_micros": 30_670_000,
                "measured": None,
                "invalid": None,
            }
            for _ in range(3)
        ]

    monkeypatch.setattr(inventory_evidence, "query", fake_query)

    req = Review(
        buyer_id="7942355670",
        start_date=date(2026, 12, 27),
        end_date=date(2026, 12, 27),
        grain="app_country",
        min_spend_micros=5_000_000,
        property_ids=["259870", "com.optiktv"],
        country="Canada",
        limit=2,
        offset=0,
    )
    res = await inventory_evidence.inventory(req, discover=False)

    assert len(res["rows"]) == 2
    assert res["limit"] == 2
    assert res["next_offset"] == 2
    sql = str(captured["sql"])
    assert "spend_micros >= %s" in sql
    assert "property_id = ANY(%s::text[])" in sql
    assert "lower(trim(country)) = lower(trim(%s))" in sql
    assert "LIMIT %s OFFSET %s" in sql
    params = captured["params"]
    assert 5_000_000 in params
    assert ["259870", "com.optiktv"] in params
    assert "Canada" in params
    assert params[-2:] == (3, 0)


@pytest.mark.asyncio
async def test_inventory_daily_rejects_country_filter_on_app_grain() -> None:
    req = Review(
        buyer_id="7942355670",
        start_date=date(2026, 12, 27),
        end_date=date(2026, 12, 27),
        grain="app",
        country="Canada",
    )
    with pytest.raises(HTTPException) as exc:
        await inventory_evidence.inventory(req, discover=False)
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_conversion_aggregates_queries_buyer_scoped_s2s_and_appsflyer_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def fake_query(sql: str, *params: object):
        captured["sql"] = sql
        captured["params"] = params
        return [
            {
                "agg_date": date(2026, 12, 27),
                "billing_id": "198363911721",
                "country": "CA",
                "publisher_id": "pub-1",
                "creative_id": "cr-1",
                "app_id": "259870",
                "source_type": "appsflyer",
                "event_type": "purchase",
                "event_count": 12,
                "event_value_total": 480.5,
                "impressions": 3098,
                "clicks": 42,
                "spend_usd": 30.67,
                "cost_per_event": 2.5558,
                "event_rate_pct": 0.3873,
            }
        ]

    monkeypatch.setattr(inventory_evidence, "query", fake_query)

    req = Review(
        buyer_id="7942355670",
        start_date=date(2026, 12, 20),
        end_date=date(2026, 12, 27),
        source_type="appsflyer",
        event_type="purchase",
        property_ids=["259870"],
        limit=100,
    )
    res = await inventory_evidence.conversion_aggregates(req)

    assert "get_conversion_aggregates" in OPERATIONS
    assert res["source"] == "conversion_aggregates_daily"
    assert res["next_offset"] is None
    assert res["page_totals"] == {
        "row_count": 1,
        "event_count": 12,
        "event_value_total": 480.5,
    }
    assert "without bidder click-log uploads" in res["attribution_note"]
    sql = str(captured["sql"])
    assert "FROM conversion_aggregates_daily" in sql
    assert "buyer_id = %s" in sql
    assert "lower(trim(source_type)) = lower(trim(%s))" in sql
    assert "lower(trim(event_type)) = lower(trim(%s))" in sql
    assert "app_id = ANY(%s::text[])" in sql


@pytest.mark.asyncio
async def test_mcp_exposes_new_inventory_filters_and_conversion_aggregates_tool() -> None:
    async with MCPHarness() as harness:
        tools = {t.name: t for t in await harness.app.mcp_server.list_tools()}

    assert "rtbcat_get_conversion_aggregates" in tools
    inv_props = tools["rtbcat_get_inventory_daily"].input_schema["properties"]
    assert {"min_spend_micros", "property_ids", "country", "limit"} <= set(inv_props)

    conv_props = tools["rtbcat_get_conversion_aggregates"].input_schema["properties"]
    assert {
        "buyer_id",
        "start_date",
        "end_date",
        "billing_id",
        "creative_id",
        "country",
        "source_type",
        "event_type",
        "property_ids",
        "limit",
        "offset",
    } <= set(conv_props)
