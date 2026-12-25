"""Membership batching regressions; optional real SQL checks use disposable Postgres.

TENWH_TEST_POSTGRES_DSN must explicitly name a /tmp Unix socket. No application
DSN is read and all fixtures live in connection-local TEMP tables.
"""
import asyncio
import os

import pytest
from fastapi import HTTPException

import api.campaigns_router as router
from services.campaigns_service import CampaignsService
import storage.postgres_repositories.campaign_repo as repo_module
from storage.postgres_repositories.campaign_repo import CampaignRepository
from scripts.benchmark_campaign_list import LocalPostgres, invoke, load_code, read_sources


@pytest.mark.asyncio
async def test_empty_summary_does_not_query(monkeypatch):
    async def forbidden(*_args):
        raise AssertionError("empty campaign list must not query")

    monkeypatch.setattr(repo_module, "pg_query", forbidden)
    assert await CampaignsService().get_campaign_creative_summaries([]) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("buyer_id", [None, "", "buyer-1"])
async def test_summary_bounds_batches_deduplicates_ids_and_preserves_scope(monkeypatch, buyer_id):
    calls = []

    async def query(sql, params):
        calls.append((sql, params))
        return [{"campaign_id": cid, "creative_ids": ["creative-" + cid],
                 "disapproved_count": 0} for cid in params[0]]

    monkeypatch.setattr(repo_module, "pg_query", query)
    ids = [f"campaign-{i}" for i in range(251)]
    result = await CampaignsService().get_campaign_creative_summaries(
        ids + ids[:5], buyer_id=buyer_id
    )
    assert list(result) == ids
    assert [len(params[0]) for _, params in calls] == [100, 100, 51]
    assert result[ids[0]] == {"creative_ids": ["creative-" + ids[0]], "disapproved_count": 0}
    for sql, params in calls:
        assert "LEFT JOIN creatives c ON c.id = cc.creative_id" in sql
        assert "cc.campaign_id = ANY(%s)" in sql
        assert ("AND c.buyer_id = %s" in sql) == bool(buyer_id)
        assert params[1:] == ((buyer_id,) if buyer_id else ())
        assert "rtb_daily" not in sql


@pytest.mark.asyncio
async def test_dropped_query_stops_before_remaining_batches(monkeypatch):
    calls = []

    async def query(_sql, params):
        calls.append(params)
        if len(calls) == 2:
            raise ConnectionError("dropped connection")
        return []

    monkeypatch.setattr(repo_module, "pg_query", query)
    with pytest.raises(ConnectionError, match="dropped connection"):
        await CampaignRepository().get_campaign_creative_summaries([str(i) for i in range(301)])
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_cancellation_does_not_start_more_batches(monkeypatch):
    started = asyncio.Event()
    calls = []

    async def query(_sql, params):
        calls.append(params)
        started.set()
        await asyncio.Future()

    monkeypatch.setattr(repo_module, "pg_query", query)
    task = asyncio.create_task(CampaignRepository().get_campaign_creative_summaries(
        [str(i) for i in range(301)]
    ))
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_router_resolves_authorization_before_service_access(monkeypatch):
    async def denied(*_args, **_kwargs):
        raise HTTPException(status_code=403, detail="denied")

    def forbidden():
        raise AssertionError("service accessed before buyer resolution")

    monkeypatch.setattr(router, "resolve_buyer_id", denied)
    monkeypatch.setattr(router, "get_campaigns_service", forbidden)
    with pytest.raises(HTTPException) as error:
        await invoke(vars(router))
    assert error.value.status_code == 403


@pytest.fixture
def postgres(monkeypatch):
    dsn = os.environ.get("TENWH_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("set TENWH_TEST_POSTGRES_DSN to a disposable /tmp Unix socket")
    boundary = LocalPostgres(dsn)
    monkeypatch.setattr(repo_module, "pg_query", boundary.query)
    monkeypatch.setattr(repo_module, "pg_query_one", boundary.query_one)
    monkeypatch.setattr(router, "get_campaigns_service", lambda: CampaignsService())

    async def resolve(buyer_id, **_kwargs):
        return buyer_id

    monkeypatch.setattr(router, "resolve_buyer_id", resolve)
    try:
        yield boundary
    finally:
        boundary.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("buyer_id", [None, "", "buyer", "other", "absent"])
async def test_real_sql_matches_legacy_membership_and_disapproval(postgres, buyer_id):
    postgres.conn.execute("""
        INSERT INTO creatives VALUES
            ('approved', 'buyer', 'APPROVED', NULL, NULL),
            ('disapproved', 'buyer', 'DISAPPROVED', NULL, NULL),
            ('null-approval', 'buyer', NULL, NULL, NULL),
            ('empty-array', 'buyer', NULL, '[]', NULL),
            ('empty-object', 'buyer', 'APPROVED', NULL, '{}'),
            ('json-null', 'buyer', 'APPROVED', 'null', NULL),
            ('other-buyer', 'other', 'DISAPPROVED', NULL, NULL),
            ('null-owner', NULL, 'DISAPPROVED', NULL, NULL);
        INSERT INTO creative_campaigns
            SELECT id, 'mixed' FROM creatives;
        INSERT INTO creative_campaigns VALUES ('orphan', 'mixed');
    """)
    repo = CampaignRepository()
    actual = await repo.get_campaign_creative_summaries(
        ["mixed", "missing", "mixed"], buyer_id=buyer_id
    )
    assert list(actual) == ["mixed", "missing"]
    for cid in actual:
        ids = await repo.get_campaign_creatives(cid, buyer_id=buyer_id)
        count = await repo.count_disapproved_in_list(ids)
        assert set(actual[cid]["creative_ids"]) == set(ids)
        assert actual[cid]["disapproved_count"] == count
    expected_count = {None: 6, "": 6, "buyer": 4, "other": 1, "absent": 0}[buyer_id]
    assert actual["mixed"]["disapproved_count"] == expected_count
    assert ("orphan" in actual["mixed"]["creative_ids"]) == (not buyer_id)
    assert actual["missing"] == {"creative_ids": [], "disapproved_count": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("size,expected_calls", [(0, 1), (1, 2), (100, 2), (10000, 2)])
async def test_real_endpoint_keeps_page_size_order_and_null_flags(postgres, size, expected_calls):
    postgres.seed(size)
    rows = await invoke(vars(router))
    assert len(rows) == min(size, 100)
    assert [row["id"] for row in rows] == [f"campaign-{i}" for i in range(size, max(size - 100, 0), -1)]
    assert len(postgres.calls) == expected_calls
    for row in rows:
        assert row["performance"] is None and row["country_breakdown"] is None
        assert row["creative_count"] == 1
        assert row["disapproved_count"] == 0 and row["has_disapproved"] is False


@pytest.mark.asyncio
async def test_real_list_filter_pagination_and_single_campaign_metric_semantics(postgres):
    postgres.seed(4)
    postgres.conn.execute("""
        UPDATE ai_campaigns SET seat_id = 2 WHERE id = 'campaign-4';
        UPDATE ai_campaigns SET status = 'paused' WHERE id = 'campaign-3';
        INSERT INTO rtb_daily VALUES ('creative-1-1', CURRENT_DATE, 0, 0, 0, 0);
        INSERT INTO config_creative_daily VALUES
            ('creative-1-1', CURRENT_DATE, 999, 0, 999, 999),
            ('creative-2-1', CURRENT_DATE, 20, 0, 2000000, 100);
        INSERT INTO performance_metrics VALUES
            ('creative-1-1', CURRENT_DATE, 999, 999, 999, 999, 'US'),
            ('creative-2-1', CURRENT_DATE, 999, 999, 999, 999, 'CA'),
            ('creative-3-1', CURRENT_DATE, 10, 2, 1000000, 50, 'US');
    """)
    service = CampaignsService()
    page = await service.list_campaigns(seat_id=1, status="active", limit=1, offset=1, buyer_id="buyer")
    assert [row.id for row in page] == ["campaign-1"]
    for period, days in [("1d", 1), ("7d", 7), ("30d", 30), ("all", 365), ("unknown", 7)]:
        rows = await invoke(vars(router), buyer_id="buyer", period=period,
                            include_performance=True, include_country_breakdown=True)
        assert rows[0]["performance"]["win_rate"] is None
        assert rows[-1]["performance"]["impressions"] == 0  # RTB zero still beats config.
        assert rows[-1]["performance"]["ctr"] is None
        for row in rows:
            expected = await service.get_campaign_performance(row["id"], days=days, buyer_id="buyer")
            assert row["performance"] == expected
            expected_country = await service.get_campaign_country_breakdown(row["id"], days=days, buyer_id="buyer")
            assert row["country_breakdown"] == expected_country


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_at", [1, 2])
async def test_real_endpoint_fails_without_partial_response_or_retry(postgres, failure_at):
    postgres.seed(100)
    postgres.fail_at = failure_at
    with pytest.raises(HTTPException) as error:
        await invoke(vars(router))
    assert error.value.status_code == 500
    assert "connection dropped" in error.value.detail
    assert len(postgres.calls) == failure_at


@pytest.mark.asyncio
async def test_closed_postgres_connection_returns_error_without_retry(postgres, monkeypatch):
    postgres.seed(100)
    original_query = postgres.query

    async def close_before_membership(sql, params=()):
        if postgres.calls:
            postgres.conn.close()
        return await original_query(sql, params)

    monkeypatch.setattr(repo_module, "pg_query", close_before_membership)
    with pytest.raises(HTTPException) as error:
        await invoke(vars(router))
    assert error.value.status_code == 500
    assert len(postgres.calls) == 2


@pytest.mark.asyncio
async def test_benchmark_loader_matches_imported_endpoint_and_response_models(postgres):
    postgres.seed(2)
    _, env = load_code(read_sources(), postgres)
    assert await invoke(env) == await invoke(vars(router))


@pytest.mark.asyncio
async def test_real_sql_reads_more_than_one_batch_without_multiplying_duplicates(postgres):
    postgres.seed(251)
    ids = [f"campaign-{i}" for i in range(1, 252)]
    result = await CampaignsService().get_campaign_creative_summaries(ids + ids, buyer_id="buyer")
    assert len(result) == 251
    assert [len(params[0]) for _, params in postgres.calls] == [100, 100, 51]
    for cid, summary in result.items():
        assert summary == {"creative_ids": [cid.replace("campaign-", "creative-") + "-1"],
                           "disapproved_count": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("performance,country", [(False, False), (False, True), (True, False), (True, True)])
async def test_real_endpoint_keeps_optional_metric_queries_and_nulls(postgres, performance, country):
    postgres.seed(2)
    rows = await invoke(vars(router), include_performance=performance, include_country_breakdown=country)
    assert len(postgres.calls) == 2 + 2 * performance + 2 * country
    for row in rows:
        assert (row["performance"] is not None) == performance
        assert row["country_breakdown"] == ({} if country else None)
