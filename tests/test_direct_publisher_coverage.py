from decimal import Decimal

import pytest

from importers.unified_importer import _traffic_row_hash, compute_row_hash
from services.rtb_bidstream_service import publisher_coverage
from storage.postgres_repositories import rtb_bidstream_repo


def test_platform_distinguishes_rows_and_preserves_legacy_keys():
    keys = ["country"]
    row = {"country": "US"}
    assert _traffic_row_hash(row, keys) == compute_row_hash(row, keys)
    assert _traffic_row_hash(dict(row, platform="unknown"), keys) == compute_row_hash(row, keys)
    assert _traffic_row_hash(dict(row, platform="Desktop"), keys) != _traffic_row_hash(
        dict(row, platform="Mobile"), keys
    )


def test_direct_coverage_includes_unattributed_and_distinguishes_absent():
    assert publisher_coverage(None) is None
    assert publisher_coverage({"total": 0}) is None
    row = dict(total=Decimal(1000968868), attributed=Decimal(112637171), days_with_data=7)
    assert publisher_coverage(row)["unattributed"] == 888331697
    assert publisher_coverage(row)["coverage_pct"] == 11.25
    assert publisher_coverage(dict(row, attributed=0))["coverage_pct"] == 0


@pytest.mark.asyncio
async def test_coverage_scoped_before_pagination(monkeypatch):
    async def query(sql, params):
        if "information_schema" in sql:
            return {"exists": True}
        assert "buyer_account_id = %s" in sql and params == (7, "a")
        assert "LIMIT" not in sql and "JOIN" not in sql
        return {"total": 10, "attributed": 5, "days_with_data": 3}

    monkeypatch.setattr(rtb_bidstream_repo, "pg_query_one", query)
    result = await rtb_bidstream_repo.RtbBidstreamRepository().get_publisher_coverage(7, "a")
    assert publisher_coverage(result)["unattributed"] == 5
