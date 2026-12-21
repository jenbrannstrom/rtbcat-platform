"""Regression tests for server-side sorting in config breakdown queries."""

from __future__ import annotations

import pytest

from services.rtb_bidstream_service import RtbBidstreamService
from storage.postgres_repositories.rtb_bidstream_repo import RtbBidstreamRepository


@pytest.mark.asyncio
async def test_creative_breakdown_orders_by_spend_before_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def fake_pg_query(sql: str, params: tuple = ()) -> list[dict]:
        captured["sql"] = sql
        captured["params"] = params
        return [
            {
                "name": "3107",
                "total_reached": 1000,
                "total_impressions": 400,
                "total_spend_micros": 9_500_000_000,
                "detected_language": "English",
                "detected_language_code": "en",
            }
        ]

    monkeypatch.setattr(
        "storage.postgres_repositories.rtb_bidstream_repo.pg_query",
        fake_pg_query,
    )

    repo = RtbBidstreamRepository()
    rows = await repo.get_config_breakdown_creative(
        billing_id="197950773023",
        days=7,
        buyer_account_id="7942355670",
        limit=50,
        sort_by="spend",
        sort_dir="desc",
    )

    assert len(rows) == 1
    assert rows[0]["name"] == "3107"
    sql = str(captured["sql"])
    assert "ORDER BY COALESCE(SUM(d.spend_micros), 0) DESC" in sql
    assert "LIMIT %s" in sql
    assert captured["params"] == ("197950773023", 7, "7942355670", 50)


@pytest.mark.asyncio
async def test_breakdown_service_forwards_sort_params_to_repo() -> None:
    recorded: list[tuple[str, str, str]] = []

    class StubRepo:
        async def table_exists(self, _table_name: str) -> bool:
            return True

        async def get_precompute_row_count(
            self, _table_name: str, _days: int, _filters=None, _params=None
        ) -> int:
            return 10

        async def get_precompute_date_range(
            self, _table_name: str, _days: int, _filters=None, _params=None
        ) -> tuple[str | None, str | None]:
            return ("2026-12-01", "2026-12-07")

        async def get_pretargeting_config_geos(self, _billing_id: str) -> str | None:
            return None

        async def get_config_breakdown_creative(
            self,
            billing_id: str,
            days: int,
            buyer_account_id: str | None = None,
            limit: int = 50,
            sort_by: str = "reached",
            sort_dir: str = "desc",
        ) -> list[dict]:
            recorded.append((billing_id, sort_by, sort_dir))
            return [
                {
                    "name": "3107",
                    "total_reached": 1000,
                    "total_impressions": 400,
                    "total_spend_micros": 9_500_000_000,
                    "detected_language": "English",
                    "detected_language_code": "en",
                }
            ]

    svc = RtbBidstreamService(repo=StubRepo())
    payload = await svc.get_config_breakdown(
        billing_id="197950773023",
        breakdown_type="creative",
        days=7,
        buyer_account_id="7942355670",
        sort_by="spend",
        sort_dir="desc",
    )

    assert recorded == [("197950773023", "spend", "desc")]
    assert payload["breakdown"][0]["name"] == "3107"
    assert payload["breakdown"][0]["spend_usd"] == 9500.0
    assert payload["breakdown"][0]["wasted_queries"] == 600
    assert payload["breakdown"][0]["wasted_qps"] == round(600 / (7 * 86400), 3)


@pytest.mark.parametrize(
    ("sort_by", "sort_dir", "expected_fragment"),
    [
        ("reached", "desc", "COALESCE(SUM(reached_queries), 0) DESC"),
        ("spend", "desc", "COALESCE(SUM(spend_micros), 0) DESC"),
        ("impressions", "asc", "COALESCE(SUM(impressions), 0) ASC"),
        ("win_rate", "desc", "CASE WHEN COALESCE(SUM(reached_queries), 0) > 0"),
        (
            "wasted_qps",
            "desc",
            "GREATEST(COALESCE(SUM(reached_queries), 0) - COALESCE(SUM(impressions), 0), 0) DESC",
        ),
        (
            "wasted_qps",
            "asc",
            "GREATEST(COALESCE(SUM(reached_queries), 0) - COALESCE(SUM(impressions), 0), 0) ASC",
        ),
        ("name", "asc", "creative_size ASC"),
        ("invalid_col", "desc", "COALESCE(SUM(reached_queries), 0) DESC"),
    ],
)
def test_build_breakdown_order_by_allowlist(
    sort_by: str, sort_dir: str, expected_fragment: str
) -> None:
    clause = RtbBidstreamRepository._build_breakdown_order_by(
        sort_by, sort_dir, name_expr="creative_size"
    )
    assert expected_fragment in clause


@pytest.mark.asyncio
async def test_publisher_breakdown_falls_back_to_pretarg_publisher_daily(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed_sql: list[str] = []

    async def fake_table_exists(_self, table_name: str) -> bool:
        return table_name in ("fact_delivery_daily", "pretarg_publisher_daily")

    async def fake_pg_query(sql: str, params: tuple = ()) -> list[dict]:
        executed_sql.append(sql)
        if "FROM fact_delivery_daily" in sql:
            return []
        if "FROM pretarg_publisher_daily" in sql:
            return [
                {
                    "target_value": "pub-123",
                    "name": "Example App",
                    "total_reached": 50000,
                    "total_impressions": 2500,
                    "total_spend_micros": 1_200_000,
                    "data_scope": "billing",
                    "data_source": "precompute",
                }
            ]
        return []

    monkeypatch.setattr(RtbBidstreamRepository, "table_exists", fake_table_exists)
    monkeypatch.setattr(
        "storage.postgres_repositories.rtb_bidstream_repo.pg_query",
        fake_pg_query,
    )

    repo = RtbBidstreamRepository()
    rows = await repo.get_config_breakdown_publisher(
        billing_id="168466702314",
        days=7,
        buyer_account_id="6634662463",
        sort_by="win_rate",
        sort_dir="asc",
    )

    assert len(rows) == 1
    assert rows[0]["target_value"] == "pub-123"
    assert rows[0]["data_source"] == "precompute"
    assert any("FROM fact_delivery_daily" in s for s in executed_sql)
    assert any("FROM pretarg_publisher_daily" in s for s in executed_sql)
    assert any("CASE WHEN COALESCE(SUM(reached_queries), 0) > 0" in s for s in executed_sql)


@pytest.mark.asyncio
async def test_geo_breakdown_falls_back_to_pretarg_geo_daily(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed_sql: list[str] = []

    async def fake_table_exists(_self, table_name: str) -> bool:
        return table_name in ("fact_delivery_daily", "pretarg_geo_daily")

    async def fake_pg_query(sql: str, params: tuple = ()) -> list[dict]:
        executed_sql.append(sql)
        if "FROM fact_delivery_daily" in sql:
            return []
        if "FROM pretarg_geo_daily" in sql:
            return [
                {
                    "name": "IND",
                    "total_reached": 156900000,
                    "total_impressions": 58200000,
                    "total_spend_micros": 5_000_000_000,
                    "data_scope": "billing",
                    "data_source": "precompute",
                }
            ]
        return []

    monkeypatch.setattr(RtbBidstreamRepository, "table_exists", fake_table_exists)
    monkeypatch.setattr(
        "storage.postgres_repositories.rtb_bidstream_repo.pg_query",
        fake_pg_query,
    )

    repo = RtbBidstreamRepository()
    rows = await repo.get_config_breakdown_geo(
        billing_id="168466702314",
        days=7,
        buyer_account_id="6634662463",
        sort_by="win_rate",
        sort_dir="asc",
    )

    assert len(rows) == 1
    assert rows[0]["name"] == "IND"
    assert any("FROM pretarg_geo_daily" in s for s in executed_sql)
