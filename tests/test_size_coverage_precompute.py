"""Regression tests for precomputed size coverage queries."""

from __future__ import annotations

import pytest

from analytics.size_coverage_analyzer import SizeCoverageAnalyzer


class _FakeCursor:
    def __init__(self, rows: list[dict]):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _FakeConn:
    def __init__(self, existing_tables: set[str]):
        self.existing_tables = existing_tables
        self.executed: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql: str, params=None):
        self.executed.append(sql)
        if "to_regclass" in sql:
            table_name = params[0]
            return _FakeCursor([{"exists": table_name in self.existing_tables}])
        if "FROM creatives" in sql and "canonical_size IS NULL" not in sql:
            return _FakeCursor([
                {"normalized_size": "300x250", "format": "HTML", "count": 4},
            ])
        if "FROM creatives" in sql:
            return _FakeCursor([])
        if "FROM pretarg_size_daily" in sql:
            return _FakeCursor([
                {
                    "size": "300x250",
                    "format": "BANNER",
                    "total_reached": 100000,
                    "total_impressions": 40000,
                    "spend_usd": 120.5,
                    "clicks": 0,
                },
                {
                    "size": "320x480",
                    "format": "BANNER",
                    "total_reached": 250000,
                    "total_impressions": 0,
                    "spend_usd": 0.0,
                    "clicks": 0,
                },
            ])
        if "FROM pretarg_creative_daily" in sql:
            return _FakeCursor([
                {"size": "300x250", "creative_count": 4},
            ])
        raise AssertionError(f"Unexpected SQL executed: {sql}")


def test_size_coverage_uses_precomputed_tables_without_scanning_rtb_daily(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_conn = _FakeConn(
        {"pretarg_size_daily", "pretarg_creative_daily", "rtb_daily"}
    )
    monkeypatch.setattr(
        "analytics.size_coverage_analyzer.psycopg.connect",
        lambda *_args, **_kwargs: fake_conn,
    )

    analyzer = SizeCoverageAnalyzer("postgresql://test")
    summary = analyzer.analyze(
        days=7,
        billing_ids=["168466702314"],
        buyer_id="6634662463",
    )

    assert summary.total_sizes_in_traffic == 2
    assert summary.sizes_with_creatives == 1
    assert summary.sizes_without_creatives == 1
    assert summary.gaps[0].size == "320x480"
    assert summary.gaps[0].queries_received == 250000
    assert not any("FROM rtb_daily" in sql for sql in fake_conn.executed)
