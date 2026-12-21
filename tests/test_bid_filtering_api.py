"""Unit tests for bid filtering analysis (QPSOptimizer + /analytics/bid-filtering)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from analytics import qps_optimizer
from api.routers.analytics import qps


@pytest.mark.asyncio
async def test_optimizer_bid_filtering_postgres_window_and_single_creative_query(monkeypatch) -> None:
    executed: list[tuple[str, Any]] = []

    async def fake_db_query(sql: str, params=()):
        executed.append((sql, params))
        if len(executed) == 1:
            return [
                {
                    "filtering_reason": "Creative policy disapproved",
                    "countries_affected": 5,
                    "total_bids_filtered": 750,
                    "bids_in_auction": 100,
                    "opportunity_cost_micros": 12_500_000,
                },
                {
                    "filtering_reason": "Bid below floor",
                    "countries_affected": 3,
                    "total_bids_filtered": 250,
                    "bids_in_auction": 40,
                    "opportunity_cost_micros": 2_500_000,
                },
            ]
        return [
            {
                "filtering_reason": "Creative policy disapproved",
                "creative_id": "cr-101",
                "bids_filtered": 500,
                "opportunity_cost_micros": 8_000_000,
            },
            {
                "filtering_reason": "Creative policy disapproved",
                "creative_id": "cr-102",
                "bids_filtered": 250,
                "opportunity_cost_micros": 4_500_000,
            },
        ]

    monkeypatch.setattr(qps_optimizer, "db_query", fake_db_query)

    optimizer = qps_optimizer.QPSOptimizer()
    reasons = await optimizer.get_bid_filtering_analysis(days=14, buyer_id="buyer-42")

    # Exactly 2 queries (1 reasons + 1 bounded top_creatives query — no N+1)
    assert len(executed) == 2

    reasons_sql, reasons_params = executed[0]
    assert "CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE" in reasons_sql
    assert "date('now'" not in reasons_sql
    assert "buyer_account_id = %s" in reasons_sql
    assert "bidder_id = %s" not in reasons_sql
    assert reasons_params == (14, "buyer-42")

    creatives_sql, creatives_params = executed[1]
    assert "CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE" in creatives_sql
    assert "ROW_NUMBER() OVER" in creatives_sql
    assert "WHERE rn <= 5" in creatives_sql
    assert "filtering_reason = ANY(%s)" in creatives_sql
    assert "buyer_account_id = %s" in creatives_sql
    assert creatives_params == (
        14,
        ["Creative policy disapproved", "Bid below floor"],
        "buyer-42",
    )

    assert len(reasons) == 2
    first, second = reasons
    assert first == {
        "reason": "Creative policy disapproved",
        "countries_affected": 5,
        "bids_filtered": 750,
        "pct_of_filtered": 75.0,
        "bids_in_auction": 100,
        "opportunity_cost_usd": 12.5,
        "top_creatives": [
            {"creative_id": "cr-101", "bids_filtered": 500, "opportunity_cost_usd": 8.0},
            {"creative_id": "cr-102", "bids_filtered": 250, "opportunity_cost_usd": 4.5},
        ],
    }
    assert second == {
        "reason": "Bid below floor",
        "countries_affected": 3,
        "bids_filtered": 250,
        "pct_of_filtered": 25.0,
        "bids_in_auction": 40,
        "opportunity_cost_usd": 2.5,
        "top_creatives": [],
    }


@pytest.mark.asyncio
async def test_optimizer_bid_filtering_empty_skips_creative_query(monkeypatch) -> None:
    executed: list[tuple[str, Any]] = []

    async def fake_db_query(sql: str, params=()):
        executed.append((sql, params))
        return []

    monkeypatch.setattr(qps_optimizer, "db_query", fake_db_query)

    optimizer = qps_optimizer.QPSOptimizer()
    reasons = await optimizer.get_bid_filtering_analysis(days=7, bidder_id="bidder-9")

    assert reasons == []
    assert len(executed) == 1
    assert "bidder_id = %s" in executed[0][0]
    assert executed[0][1] == (7, "bidder-9")


@pytest.mark.asyncio
async def test_router_bid_filtering_scopes_buyer_id_and_aggregates_totals(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_resolve_buyer_id(buyer_id, *, store, user):
        captured["resolved_buyer_arg"] = buyer_id
        return "buyer-123"

    class FakeOptimizer:
        async def get_bid_filtering_analysis(self, days, bidder_id=None, buyer_id=None):
            captured["optimizer_args"] = (days, bidder_id, buyer_id)
            return [
                {
                    "reason": "Disapproved creative",
                    "countries_affected": 4,
                    "bids_filtered": 600,
                    "pct_of_filtered": 60.0,
                    "bids_in_auction": 50,
                    "opportunity_cost_usd": 10.25,
                    "top_creatives": [
                        {"creative_id": "c-1", "bids_filtered": 400, "opportunity_cost_usd": 7.0}
                    ],
                },
                {
                    "reason": "Publisher block",
                    "countries_affected": 2,
                    "bids_filtered": 400,
                    "pct_of_filtered": 40.0,
                    "bids_in_auction": 20,
                    "opportunity_cost_usd": 5.5,
                    "top_creatives": [],
                },
            ]

    monkeypatch.setattr(qps, "resolve_buyer_id", fake_resolve_buyer_id)
    monkeypatch.setattr(qps, "QPSOptimizer", FakeOptimizer)

    payload = await qps.get_bid_filtering_analysis(
        days=7,
        buyer_id="buyer-123",
        bidder_id=None,
        store=object(),
        user=object(),
    )

    assert captured["resolved_buyer_arg"] == "buyer-123"
    assert captured["optimizer_args"] == (7, None, "buyer-123")
    assert payload["period_days"] == 7
    assert payload["buyer_id"] == "buyer-123"
    assert payload["bidder_id"] is None
    assert payload["total_bids_filtered"] == 1000
    assert payload["total_opportunity_cost_usd"] == 15.75
    assert payload["count"] == 2
    assert len(payload["filtering_reasons"]) == 2
    assert payload["filtering_reasons"][0]["top_creatives"][0]["creative_id"] == "c-1"


@pytest.mark.asyncio
async def test_router_bid_filtering_preserves_bidder_id_compatibility(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    async def fake_resolve_bidder_id(bidder_id, *, store, user):
        captured["resolved_bidder_arg"] = bidder_id
        return "bidder-77"

    class FakeOptimizer:
        async def get_bid_filtering_analysis(self, days, bidder_id=None, buyer_id=None):
            captured["optimizer_args"] = (days, bidder_id, buyer_id)
            return []

    monkeypatch.setattr(qps, "resolve_bidder_id", fake_resolve_bidder_id)
    monkeypatch.setattr(qps, "QPSOptimizer", FakeOptimizer)

    payload = await qps.get_bid_filtering_analysis(
        days=30,
        buyer_id=None,
        bidder_id="bidder-77",
        store=object(),
        user=object(),
    )

    assert captured["resolved_bidder_arg"] == "bidder-77"
    assert captured["optimizer_args"] == (30, "bidder-77", None)
    assert payload["total_bids_filtered"] == 0
    assert payload["total_opportunity_cost_usd"] == 0.0
    assert payload["count"] == 0


@pytest.mark.asyncio
async def test_router_bid_filtering_propagates_auth_http_exception(monkeypatch) -> None:
    async def fake_resolve_buyer_id(buyer_id, *, store, user):
        raise HTTPException(status_code=403, detail="Forbidden")

    monkeypatch.setattr(qps, "resolve_buyer_id", fake_resolve_buyer_id)

    with pytest.raises(HTTPException) as exc_info:
        await qps.get_bid_filtering_analysis(
            days=7,
            buyer_id="unauthorized-buyer",
            bidder_id=None,
            store=object(),
            user=object(),
        )

    assert exc_info.value.status_code == 403
