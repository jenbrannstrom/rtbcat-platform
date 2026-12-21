"""Tests for canonical QPS waste metrics, cap utilization, and publisher coverage."""

from __future__ import annotations

from decimal import Decimal
import pytest

from services.qps_rates import qps_waste_metrics
from services.home_analytics_service import HomeAnalyticsService
from services.rtb_bidstream_service import RtbBidstreamService
from storage.postgres_repositories.rtb_bidstream_repo import RtbBidstreamRepository


class TestQpsWasteMetrics:
    def test_standard_metrics_and_four_stage_losses(self) -> None:
        # 1 day window = 86400 seconds
        result = qps_waste_metrics(
            reached=864_000,
            impressions=86_400,
            window_seconds=86_400,
            bids=500_000,
            bids_in_auction=400_000,
            auctions_won=100_000,
            maximum_qps=40,
        )
        assert result["wasted_queries"] == 777_600
        assert result["avg_qps"] == 10.0
        assert result["wasted_qps"] == 9.0
        assert result["cap_utilization_pct"] == 25.0
        assert result["no_bid_queries"] == 364_000
        assert result["filtered_bids"] == 100_000
        assert result["auction_losses"] == 300_000
        assert result["render_losses"] == 13_600

    def test_clamps_negative_diffs_to_zero(self) -> None:
        result = qps_waste_metrics(
            reached=100,
            impressions=150,  # impressions > reached
            window_seconds=10,
            bids=200,
            bids_in_auction=250,
            auctions_won=300,
            maximum_qps=50,
        )
        assert result["wasted_queries"] == 0
        assert result["wasted_qps"] == 0.0
        assert result["no_bid_queries"] == 0
        assert result["filtered_bids"] == 0
        assert result["auction_losses"] == 0
        assert result["render_losses"] == 150  # 300 - 150

    def test_null_and_zero_handling(self) -> None:
        result = qps_waste_metrics(
            reached=None,
            impressions=None,
            window_seconds=0,
            bids=None,
            bids_in_auction=None,
            auctions_won=None,
            maximum_qps=None,
        )
        assert result["wasted_queries"] == 0
        assert result["avg_qps"] == 0.0
        assert result["wasted_qps"] == 0.0
        assert result["cap_utilization_pct"] is None
        assert result["no_bid_queries"] is None
        assert result["filtered_bids"] is None
        assert result["auction_losses"] is None
        assert result["render_losses"] is None

    def test_zero_or_negative_maximum_qps_returns_none_utilization(self) -> None:
        r_zero = qps_waste_metrics(1000, 100, 100, maximum_qps=0)
        r_neg = qps_waste_metrics(1000, 100, 100, maximum_qps=-5)
        assert r_zero["cap_utilization_pct"] is None
        assert r_neg["cap_utilization_pct"] is None

    def test_decimal_and_string_inputs(self) -> None:
        result = qps_waste_metrics(
            reached=Decimal("86400"),
            impressions="17280",
            window_seconds=86400,
            bids=Decimal("50000"),
            bids_in_auction=Decimal("40000"),
            auctions_won=Decimal("20000"),
            maximum_qps=Decimal("2"),
        )
        assert result["wasted_queries"] == 69_120
        assert result["avg_qps"] == 1.0
        assert result["wasted_qps"] == 0.8
        assert result["cap_utilization_pct"] == 50.0
        assert result["no_bid_queries"] == 36_400
        assert result["filtered_bids"] == 10_000
        assert result["auction_losses"] == 20_000
        assert result["render_losses"] == 2_720


@pytest.mark.asyncio
async def test_home_configs_emits_wasted_qps_and_four_stage_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _StubRepo:
        async def get_config_rows(self, _days: int, _buyer_id: str | None) -> list[dict]:
            return [
                {
                    "billing_id": "cfg-high-waste",
                    "config_name": "High Waste",
                    "total_reached": 7 * 86_400 * 100,  # 100 QPS avg
                    "total_impressions": 7 * 86_400 * 10,  # 10 QPS imps -> 90 wasted QPS
                    "total_bids": 7 * 86_400 * 60,
                    "total_bids_in_auction": 7 * 86_400 * 50,
                    "total_auctions_won": 7 * 86_400 * 15,
                    "maximum_qps": 110,
                },
                {
                    "billing_id": "cfg-low-waste",
                    "config_name": "Low Waste",
                    "total_reached": 7 * 86_400 * 5,
                    "total_impressions": 7 * 86_400 * 4,
                    "total_bids": None,
                    "total_bids_in_auction": None,
                    "total_auctions_won": None,
                    "maximum_qps": None,
                },
            ]

    async def _stub_status(*_args, **_kwargs) -> dict:
        return {"table": "pretarg_daily", "exists": True, "has_rows": True, "row_count": 2}

    monkeypatch.setattr("services.home_analytics_service._get_precompute_status", _stub_status)
    svc = HomeAnalyticsService(repo=_StubRepo())
    payload = await svc.get_config_payload(days=7, buyer_id="1111111111")

    by_id = {c["billing_id"]: c for c in payload["configs"]}
    high = by_id["cfg-high-waste"]
    assert high["avg_qps"] == 100.0
    assert high["wasted_qps"] == 90.0
    assert high["wasted_queries"] == 7 * 86_400 * 90
    assert high["maximum_qps"] == 110
    assert high["cap_utilization_pct"] == 90.9
    assert high["no_bid_queries"] == 7 * 86_400 * 40
    assert high["filtered_bids"] == 7 * 86_400 * 10
    assert high["auction_losses"] == 7 * 86_400 * 35
    assert high["render_losses"] == 7 * 86_400 * 5

    low = by_id["cfg-low-waste"]
    assert low["avg_qps"] == 5.0
    assert low["wasted_qps"] == 1.0
    assert low["cap_utilization_pct"] is None
    assert low["no_bid_queries"] is None
    assert low["filtered_bids"] is None


@pytest.mark.asyncio
async def test_home_funnel_emits_wasted_qps_on_publishers_and_geos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _StubFunnelRepo:
        async def get_funnel_row(self, _days: int, _buyer_id: str | None) -> dict:
            return {
                "total_reached": 86_400 * 7,
                "total_impressions": 8_640 * 7,
                "total_bids": 50_000 * 7,
                "total_successful_responses": 40_000 * 7,
                "total_bid_requests": 100_000 * 7,
            }

        async def get_publisher_rows(self, _days: int, _buyer_id: str | None, _limit: int) -> list[dict]:
            return [
                {
                    "publisher_id": "pub-1",
                    "publisher_name": "Pub One",
                    "reached": 7 * 86_400 * 10,
                    "impressions": 7 * 86_400 * 2,
                    "total_bids": 7 * 86_400 * 5,
                    "auctions_won": 7 * 86_400 * 2,
                    "total_publishers": 1,
                }
            ]

        async def get_geo_rows(self, _days: int, _buyer_id: str | None, _limit: int) -> list[dict]:
            return [
                {
                    "country": "US",
                    "reached": 7 * 86_400 * 20,
                    "impressions": 7 * 86_400 * 5,
                    "total_bids": 7 * 86_400 * 10,
                    "auctions_won": 7 * 86_400 * 5,
                    "total_countries": 1,
                }
            ]

    async def _stub_status(table_name: str, *_args, **_kwargs) -> dict:
        return {"table": table_name, "exists": True, "has_rows": True, "row_count": 5}

    monkeypatch.setattr("services.home_analytics_service._get_precompute_status", _stub_status)
    svc = HomeAnalyticsService(repo=_StubFunnelRepo())
    payload = await svc.get_funnel_payload(days=7, buyer_id="buyer-1", limit=10)

    assert payload["publishers"][0]["wasted_queries"] == 7 * 86_400 * 8
    assert payload["publishers"][0]["wasted_qps"] == 8.0
    assert payload["geos"][0]["wasted_queries"] == 7 * 86_400 * 15
    assert payload["geos"][0]["wasted_qps"] == 15.0


@pytest.mark.asyncio
async def test_publisher_breakdown_reports_honest_attribution_coverage() -> None:
    class _StubPubRepo:
        async def table_exists(self, _name: str) -> bool:
            return True

        async def get_precompute_row_count(
            self, _name: str, _days: int, _filters=None, _params=None
        ) -> int:
            return 2

        async def get_config_breakdown_publisher(
            self,
            billing_id: str,
            days: int,
            buyer_account_id: str | None = None,
            limit: int = 50,
            sort_by: str = "reached",
            sort_dir: str = "desc",
        ) -> list[dict]:
            del billing_id, days, buyer_account_id, limit, sort_by, sort_dir
            return [
                {
                    "target_value": "pub-1",
                    "name": "App 1",
                    "total_reached": 7 * 86_400 * 10,
                    "total_impressions": 7 * 86_400 * 1,
                    "total_spend_micros": 1_000_000,
                    "data_scope": "billing",
                    "data_source": "precompute",
                }
            ]

        async def get_config_total_reached(
            self, _billing_id: str, _days: int, _buyer_account_id: str | None = None
        ) -> int:
            return 1_000_000

        async def get_config_publisher_attributed_reached(
            self, _billing_id: str, _days: int, _buyer_account_id: str | None = None
        ) -> int:
            # Simulates ~11.25% attribution coverage across ALL publisher rows (not just top 50)
            return 112_500

    svc = RtbBidstreamService(repo=_StubPubRepo())
    payload = await svc.get_config_breakdown(
        billing_id="197950773023",
        breakdown_type="publisher",
        days=7,
        buyer_account_id="7942355670",
        sort_by="wasted_qps",
        sort_dir="desc",
    )

    assert payload["config_total_reached"] == 1_000_000
    assert payload["attributed_reached"] == 112_500
    assert payload["unattributed_reached"] == 887_500
    assert payload["attribution_coverage_pct"] == 11.25
    assert payload["breakdown"][0]["wasted_queries"] == 7 * 86_400 * 9
    assert payload["breakdown"][0]["wasted_qps"] == 9.0


@pytest.mark.asyncio
async def test_config_total_and_publisher_attributed_queries_use_bounded_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed_sql: list[str] = []

    async def fake_table_exists(_self, table_name: str) -> bool:
        return table_name in ("home_config_daily", "pretarg_publisher_daily")

    async def fake_pg_query_one(sql: str, params: tuple = ()) -> dict | None:
        del params
        executed_sql.append(sql)
        if "FROM home_config_daily" in sql:
            return {"total_reached": 500_000}
        if "FROM pretarg_publisher_daily" in sql:
            return {"total_reached": 125_000}
        return None

    monkeypatch.setattr(RtbBidstreamRepository, "table_exists", fake_table_exists)
    monkeypatch.setattr(
        "storage.postgres_repositories.rtb_bidstream_repo.pg_query_one",
        fake_pg_query_one,
    )

    repo = RtbBidstreamRepository()
    total = await repo.get_config_total_reached("12345", 7, "buyer-1")
    attributed = await repo.get_config_publisher_attributed_reached("12345", 7, "buyer-1")

    assert total == 500_000
    assert attributed == 125_000
    assert any("FROM home_config_daily" in s for s in executed_sql)
    assert any("FROM pretarg_publisher_daily" in s for s in executed_sql)
