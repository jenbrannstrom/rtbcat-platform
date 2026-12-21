"""Contracts for buyer-safe recommendation precompute inputs."""

from __future__ import annotations

import pytest

from services import rtb_precompute


@pytest.mark.asyncio
async def test_rtb_refresh_builds_buyer_platform_precompute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bigquery_sql: list[str] = []
    postgres_sql: list[str] = []

    def fake_run_query(client, *, sql, params, **kwargs):
        bigquery_sql.append(sql)
        return []

    class FakeConnection:
        def execute(self, sql, params=()):
            postgres_sql.append(sql)

    async def fake_transaction(callback):
        return callback(FakeConnection())

    monkeypatch.setattr(rtb_precompute, "get_bigquery_client", lambda: object())
    monkeypatch.setattr(
        rtb_precompute,
        "build_table_ref",
        lambda client, *, table_env, default_table: default_table,
    )
    monkeypatch.setattr(rtb_precompute, "run_query", fake_run_query)
    monkeypatch.setattr(rtb_precompute, "execute_many", lambda *args, **kwargs: None)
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

    platform_query = next(sql for sql in bigquery_sql if "platform" in sql.lower())
    assert "report_type = 'buyer_spend'" in platform_query
    assert "buyer_account_id = @buyer_account_id" in platform_query
    assert any(
        "CREATE TABLE IF NOT EXISTS rtb_platform_daily" in sql for sql in postgres_sql
    )
    assert any("DELETE FROM rtb_platform_daily" in sql for sql in postgres_sql)
    assert result["buyer_account_id"] == "buyer-a"
    spend_queries = [q for q in bigquery_sql if "report_type = 'buyer_spend'" in q]
    assert len(spend_queries) == 2
    assert all("billing_id" not in q and "QUALIFY RANK()" in q for q in spend_queries)
    assert all("billing_id" in q for q in bigquery_sql if "report_type = 'performance_detail'" in q)


def test_reconcile_missing_spend_and_swapped_days():
    from services.precompute_validation import _reconcile

    def row(label, day, spend):
        return dict(summary=label, metric_date=day, buyer_account_id="a",
                    reached_queries=0, impressions=0, spend_micros=spend)

    source = [row("spend", 1, 0), row("spend", 2, 7)]
    table = "rtb_buyer_spend_daily"
    checks = _reconcile(source, [])
    assert checks[table]["status"] == "unexpected_empty"
    assert checks["rtb_platform_daily"]["status"] == "empty_source"
    assert _reconcile(source, [row(table, 1, 7), row(table, 2, 0)])[table]["discrepancies"] == 2
    assert _reconcile(source, [row(table, 1, 0), row(table, 2, 7)])[table]["status"] == "ok"
