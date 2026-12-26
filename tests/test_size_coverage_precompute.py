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


def _traffic(
    size: str, creative_format: str, impressions: int, *, reached: int = 100,
    spend_usd: float = 0.0, clicks: int | None = None,
) -> dict:
    return {
        "size": size,
        "format": creative_format,
        "total_reached": reached,
        "total_impressions": impressions,
        "spend_usd": spend_usd,
        "clicks": clicks,
    }


class _FakeConn:
    def __init__(self, existing_tables: set[str]):
        self.existing_tables = existing_tables
        self.executed: list[str] = []

        self.inventory = [{"normalized_size": "300x250", "format": "HTML", "count": 4}]
        self.unsized_inventory = []
        self.traffic = [
            _traffic("300x250", "BANNER", 40000, reached=100000, spend_usd=120.5, clicks=0),
            _traffic("320x480", "BANNER", 0, reached=250000, clicks=0),
        ]
        self.observed_counts = [{"size": "300x250", "creative_count": 4}]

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
            return _FakeCursor(self.inventory)
        if "FROM creatives" in sql:
            return _FakeCursor(self.unsized_inventory)
        if "FROM pretarg_size_daily" in sql:
            return _FakeCursor(self.traffic)
        if "FROM pretarg_creative_daily" in sql:
            return _FakeCursor(self.observed_counts)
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


def test_inventory_fallback_preserves_counts_and_coverage(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = _FakeConn({"pretarg_size_daily", "pretarg_creative_daily"})
    conn.inventory = [
        {"normalized_size": "300x250", "format": "HTML", "count": 4},
        {"normalized_size": "300x250", "format": "VIDEO", "count": 7},
        # Trimming collapses these HTML rows onto the same final inventory key.
        {"normalized_size": "320x50", "format": "HTML", "count": 1},
        {"normalized_size": " 320x50 ", "format": "HTML", "count": 3},
        {"normalized_size": "320x50", "format": "VIDEO", "count": 2},
        {"normalized_size": "(any)", "format": "VIDEO", "count": 5},
        # The delimiter can occur in either component of the stored key.
        {"normalized_size": "odd|left", "format": "HTML", "count": 4},
        {"normalized_size": "odd", "format": "left|VIDEO", "count": 3},
        {"normalized_size": "odd|right", "format": "HTML", "count": 2},
        {"normalized_size": "zero", "format": "HTML", "count": 0},
        {"normalized_size": "zero", "format": "VIDEO", "count": 2},
        {"normalized_size": " ", "format": "HTML", "count": 9},
    ]
    conn.unsized_inventory = [{"format": "VIDEO", "count": 8}]
    conn.traffic = [
        _traffic("300x250", "HTML", 0),
        _traffic("320x50", "MIXED", 0),
        _traffic("(any)", "UNKNOWN", 0),
        _traffic("odd", "MIXED", 0),
        _traffic("odd|left", "MIXED", 1),
        _traffic("odd|right", "MIXED", 0),
        _traffic("delivered", "MIXED", 1),
        _traffic("uncounted", "MIXED", 1),
        _traffic("zero", "HTML", 0),
        _traffic("below", "HTML", 1, reached=101),
        _traffic(" ", "HTML", 0),
        _traffic("no-reach", "VIDEO", 1, reached=0),
    ]
    conn.observed_counts = [
        {"size": size, "creative_count": 99}
        for size in ("300x250", "320x50", "delivered", "below", "zero")
    ]
    monkeypatch.setattr("analytics.size_coverage_analyzer.psycopg.connect", lambda *a, **kw: conn)

    summary = SizeCoverageAnalyzer("postgresql://test").analyze()
    assert [(row["size"], row["creative_count"]) for row in summary.covered_sizes] == [
        ("300x250", 4),
        ("320x50", 5),
        ("(any)", 8),
        ("odd", 9),
        ("odd|left", 7),
        ("delivered", 99),
        ("uncounted", 0),
        ("zero", 99),
    ]
    assert [gap.size for gap in summary.gaps] == ["below", "odd|right", " ", "no-reach"]
