"""Unit tests for retention service conversion cleanup coverage."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from services.retention_service import RetentionService


class _StubRetentionRepo:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None, str | None]] = []

    async def get_retention_config(self, seat_id: str | None = None) -> dict:
        return {
            "raw_retention_days": 90,
            "summary_retention_days": 365,
            "auto_aggregate_after_days": 30,
        }

    async def get_raw_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 10, "earliest": "2026-01-01", "latest": "2026-03-01"}

    async def get_summary_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 5, "earliest": "2026-01-01", "latest": "2026-03-01"}

    async def get_conversion_event_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 42, "earliest": "2026-02-01T00:00:00+00:00", "latest": "2026-03-03T00:00:00+00:00"}

    async def get_conversion_failure_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 7, "earliest": "2026-02-15T00:00:00+00:00", "latest": "2026-03-03T00:00:00+00:00"}

    async def get_conversion_join_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 19, "earliest": "2026-02-10T00:00:00+00:00", "latest": "2026-03-03T00:00:00+00:00"}

    async def get_conversion_raw_event_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 61, "earliest": "2026-02-20T00:00:00+00:00", "latest": "2026-03-03T00:00:00+00:00"}

    async def get_buyer_click_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 32, "earliest": "2026-02-19T00:00:00+00:00", "latest": "2026-03-01T00:00:00+00:00"}

    async def get_buyer_placement_stats(self, seat_id: str | None = None) -> dict:
        return {"cnt": 12, "earliest": "2026-01-01", "latest": "2026-03-01"}

    async def aggregate_old_data(self, cutoff_date: str, seat_id: str | None = None) -> None:
        self.calls.append(("aggregate_old_data", cutoff_date, seat_id))

    async def delete_raw_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_raw_before", cutoff_date, seat_id))
        return 11

    async def delete_conversion_joins_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_conversion_joins_before", cutoff_date, seat_id))
        return 3

    async def delete_conversion_events_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_conversion_events_before", cutoff_date, seat_id))
        return 13

    async def delete_conversion_failures_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_conversion_failures_before", cutoff_date, seat_id))
        return 2

    async def delete_conversion_raw_events_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_conversion_raw_events_before", cutoff_date, seat_id))
        return 5

    async def delete_summary_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_summary_before", cutoff_date, seat_id))
        return 17

    async def delete_buyer_clicks_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_buyer_clicks_before", cutoff_date, seat_id))
        return 4

    async def delete_buyer_placements_before(self, cutoff_date: str, seat_id: str | None = None) -> int:
        self.calls.append(("delete_buyer_placements_before", cutoff_date, seat_id))
        return 8


@pytest.mark.asyncio
async def test_get_storage_stats_includes_conversion_tables() -> None:
    repo = _StubRetentionRepo()
    service = RetentionService(repo=repo)

    stats = await service.get_storage_stats(seat_id="1111111111")

    assert stats["raw_rows"] == 10
    assert stats["summary_rows"] == 5
    assert stats["conversion_event_rows"] == 42
    assert stats["conversion_failure_rows"] == 7
    assert stats["conversion_join_rows"] == 19
    assert stats["conversion_raw_event_rows"] == 61
    assert stats["buyer_click_rows"] == 32
    assert stats["buyer_placement_rows"] == 12
    assert stats["buyer_click_latest_ts"] == "2026-03-01T00:00:00+00:00"
    assert stats["buyer_placement_earliest_date"] == "2026-01-01"
    assert stats["conversion_event_latest_ts"] == "2026-03-03T00:00:00+00:00"
    assert stats["conversion_failure_latest_ts"] == "2026-03-03T00:00:00+00:00"
    assert stats["conversion_join_latest_ts"] == "2026-03-03T00:00:00+00:00"
    assert stats["conversion_raw_event_latest_ts"] == "2026-03-03T00:00:00+00:00"


@pytest.mark.asyncio
async def test_run_retention_job_deletes_conversion_tables() -> None:
    repo = _StubRetentionRepo()
    service = RetentionService(repo=repo)

    result = await service.run_retention_job(seat_id="1111111111")

    assert result["deleted_raw_rows"] == 11
    assert result["deleted_conversion_join_rows"] == 3
    assert result["deleted_conversion_event_rows"] == 13
    assert result["deleted_conversion_failure_rows"] == 2
    assert result["deleted_summary_rows"] == 17
    assert result["deleted_conversion_raw_event_rows"] == 5
    assert result["deleted_buyer_click_rows"] == 4
    assert result["deleted_buyer_placement_rows"] == 8
    cutoffs = {name: (day, seat) for name, day, seat in repo.calls}
    assert cutoffs["delete_buyer_clicks_before"] == cutoffs["delete_raw_before"]
    assert cutoffs["delete_buyer_placements_before"] == cutoffs["delete_summary_before"]

    called_names = [name for name, _, _ in repo.calls]
    assert "delete_conversion_joins_before" in called_names
    assert "delete_conversion_events_before" in called_names
    assert "delete_conversion_failures_before" in called_names
    assert "delete_conversion_raw_events_before" in called_names


@pytest.mark.asyncio
async def test_short_raw_retention_and_unlimited_summaries():
    class ShortRetention(_StubRetentionRepo):
        async def get_retention_config(self, seat_id=None):
            return {"raw_retention_days": 7, "summary_retention_days": -1, "auto_aggregate_after_days": 3}

    repo = ShortRetention()
    result = await RetentionService(repo=repo).run_retention_job()
    cutoff = (datetime.now(UTC).date() - timedelta(days=7)).isoformat()
    assert ("delete_buyer_clicks_before", cutoff, None) in repo.calls
    assert all(name != "delete_buyer_placements_before" for name, _, _ in repo.calls)
    assert result["deleted_buyer_placement_rows"] == 0


@pytest.mark.asyncio
async def test_retention_isolated_buyer_and_reused_click_id(disposable_buyer):
    import psycopg

    with psycopg.connect(disposable_buyer) as conn:
        conn.execute("""
            INSERT INTO retention_config(seat_id,raw_retention_days,summary_retention_days)
            VALUES (101,7,15)
        """)
        conn.execute("""
            INSERT INTO buyer_clicks(buyer_id,click_id,click_ts,billing_id,creative_id)
            VALUES ('101','reuse',current_date-8,'301','hero'),
                   ('102','reuse',current_date-8,'301','hero'),
                   ('101','boundary',current_date-7,'301','hero')
        """)
        conn.execute("""
            INSERT INTO conversion_events(buyer_id,source_type,event_id,event_ts,event_type,click_id,attribution_type,event_time_inferred,buyer_verified)
            VALUES ('101','manual_csv','event1',current_date-6,'purchase','reuse','last_click',false,true),
                   ('102','manual_csv','event2',current_date-6,'purchase','reuse','last_click',false,true)
        """)
        conn.execute("""
            INSERT INTO buyer_placement_daily(buyer_id,metric_date,billing_id,creative_id,publisher_id,
                 inventory_type,property_id,placement_id,country,ad_format,requests,impressions,spend_micros)
            SELECT buyer,day,'301','hero','p1','app','demo','top','PHL','banner',1,1,1
            FROM (VALUES ('101',current_date-16),('101',current_date-15),('102',current_date-16)) x(buyer,day)
        """)
    service = RetentionService()
    result = await service.run_retention_job("101")
    assert result["deleted_buyer_click_rows"] == result["deleted_buyer_placement_rows"] == 1
    stats = await service.get_storage_stats("101")
    assert stats["buyer_click_rows"] == stats["buyer_placement_rows"] == 1
    assert (await service.get_storage_stats("102"))["buyer_placement_rows"] == 1
    assert (await service.get_storage_stats())["buyer_click_rows"] == 2
    with psycopg.connect(disposable_buyer) as conn:
        conn.execute("""
            INSERT INTO buyer_clicks(buyer_id,click_id,click_ts,billing_id,creative_id)
            VALUES ('101','reuse',current_date-7,'301','banner')
        """)
        assert conn.execute("""
            SELECT e.buyer_id, e.click_id, j.matched_creative_id FROM conversion_events e
            JOIN conversion_attribution_joins j ON j.conversion_event_id=e.id
            WHERE e.source_type='manual_csv' AND j.join_mode='exact_clickid'
            ORDER BY e.buyer_id
        """).fetchall() == [('101', None, 'hero'), ('102', 'reuse', 'hero')]


@pytest.mark.asyncio
async def test_long_buyer_id_uses_fallback_without_widening_scope(disposable_buyer):
    import psycopg

    with psycopg.connect(disposable_buyer) as conn:
        conn.execute("""
            INSERT INTO buyer_seats(buyer_id,bidder_id,display_name,currency_code)
            VALUES ('9000000000','9000000001','Large buyer ID','USD')
        """)
        conn.execute("""
            INSERT INTO buyer_clicks(buyer_id,click_id,click_ts,billing_id,creative_id)
            VALUES ('9000000000','expired',current_date-99,'301','hero'),
                   ('101','expired',current_date-99,'301','hero')
        """)
        conn.execute("""
            INSERT INTO performance_metrics(seat_id,creative_id,metric_date)
            VALUES (101,'hero',current_date-99)
        """)
    service = RetentionService()
    assert (await service.get_storage_stats("9000000000"))["buyer_click_rows"] == 1
    assert (await service.run_retention_job("9000000000"))["deleted_buyer_click_rows"] == 1
    assert (await service.get_storage_stats("9000000000"))["buyer_click_rows"] == 0
    other = await service.get_storage_stats("101")
    assert other["raw_rows"] == other["buyer_click_rows"] == 1
    assert (await service.run_retention_job(""))["deleted_raw_rows"] == 0
    assert (await service.run_retention_job())["deleted_buyer_click_rows"] == 1
