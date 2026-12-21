"""Tests for platform dimension mapping and rtb_platform_daily precompute fallback."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from importers.flexible_mapper import map_columns
from services import rtb_precompute


@pytest.mark.parametrize(
    "header",
    [
        "Platform",
        "#Platform",
        "Device type",
        "Device category",
        "Operating system",
        "Mobile OS",
        "OS",
    ],
)
def test_flexible_mapper_maps_platform_aliases(header: str) -> None:
    result = map_columns(["Day", header, "Reached queries", "Impressions"])
    assert result.has_field("platform")
    assert result.get_csv_column("platform") == header


@pytest.mark.asyncio
async def test_platform_precompute_falls_back_to_preferred_bidstream_without_fabricating_spend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_sql: list[str] = []
    inserted_tables: dict[str, list[tuple]] = {}

    fallback_row = SimpleNamespace(
        metric_date=date(2026, 8, 1),
        buyer_account_id="buyer-a",
        platform="Mobile",
        reached_queries=120_000,
        impressions=18_000,
        clicks=450,
        spend_micros=0,
    )

    def fake_run_query(client, *, sql, params, **kwargs):
        captured_sql.append(sql)
        if "bidstream_platform" in sql:
            return [fallback_row]
        return []

    def fake_execute_many(conn, *, sql, rows):
        if "INSERT INTO rtb_platform_daily" in sql:
            inserted_tables["rtb_platform_daily"] = list(rows)

    class FakeConnection:
        def execute(self, sql, params=()):
            return None

    async def fake_transaction(callback):
        return callback(FakeConnection())

    monkeypatch.setattr(rtb_precompute, "get_bigquery_client", lambda: object())
    monkeypatch.setattr(
        rtb_precompute,
        "build_table_ref",
        lambda client, *, table_env, default_table: f"proj.ds.{default_table}",
    )
    monkeypatch.setattr(rtb_precompute, "run_query", fake_run_query)
    monkeypatch.setattr(rtb_precompute, "execute_many", fake_execute_many)
    monkeypatch.setattr(
        rtb_precompute,
        "record_refresh_log_postgres",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        rtb_precompute,
        "record_refresh_run_postgres",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(rtb_precompute, "pg_transaction_async", fake_transaction)

    result = await rtb_precompute.refresh_rtb_summaries(
        "2026-08-01",
        "2026-08-01",
        buyer_account_id="buyer-a",
    )

    platform_sql = next(sql for sql in captured_sql if "bidstream_platform" in sql)
    # Primary path reads buyer_spend from winning-batch rtb_daily.
    assert "report_type = 'buyer_spend'" in platform_sql
    assert "FROM (SELECT * FROM `proj.ds.rtb_daily`" in platform_sql
    # Fallback path reads preferred_bidstream from winning-batch rtb_bidstream
    # with explicit zero spend_micros (never fabricating spend).
    assert "rtb_bidstream_publisher" in platform_sql
    assert "rtb_bidstream_geo" in platform_sql
    assert "CAST(0 AS INT64) AS spend_micros" in platform_sql
    # Fallback applies only when buyer_spend yields no platform rows for that buyer-day.
    assert "WHERE sp.buyer_account_id IS NULL" in platform_sql
    assert "QUALIFY RANK() OVER (" in platform_sql

    rows = inserted_tables["rtb_platform_daily"]
    assert rows == [
        ("2026-08-01", "buyer-a", "Mobile", 120_000, 18_000, 450, 0),
    ]
    assert result["buyer_account_id"] == "buyer-a"
