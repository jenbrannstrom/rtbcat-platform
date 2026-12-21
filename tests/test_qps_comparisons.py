from datetime import datetime, date
from unittest.mock import AsyncMock

import pytest

from services.snapshots_service import SnapshotsService
from services.actions_service import ActionsService


@pytest.mark.asyncio
async def test_equal_windows_skip_transition_and_zero_baseline():
    repo, perf = AsyncMock(), AsyncMock()
    repo.get_comparison.return_value = dict(billing_id="a", status="in_progress", created_at=datetime(2025, 1, 8))
    perf.get_performance_aggregates.side_effect = [
        dict(days_tracked=7, total_impressions=60480, total_reached_queries=604800, total_spend_usd=0),
        dict(days_tracked=7, total_impressions=60480, total_reached_queries=302400, total_spend_usd=1),
    ]
    service = SnapshotsService(performance_repo=perf, comparisons_repo=repo)
    await service.complete_comparison(1, "a")
    metrics = repo.complete_comparison.await_args.args[1]
    assert metrics["after_start_date"] == date(2025, 1, 9)
    assert metrics["after_end_date"] == date(2025, 1, 15)
    assert metrics["avg_qps_delta"] == -0.5
    assert metrics["waste_rate_delta_pct"] == -10
    assert metrics["spend_delta_pct"] is None


@pytest.mark.asyncio
async def test_rollback_detects_cap_geo_and_publisher_only():
    snapshots, targeting = AsyncMock(), AsyncMock()
    snapshots.get_snapshot.return_value = dict(billing_id="b", maximum_qps=0, excluded_geos=["1"],
        publisher_targeting_mode="EXCLUSIVE", publisher_targeting_values=["p"])
    targeting.get_config.return_value = dict(raw_config={"maximumQps": "20", "publisherTargeting": {"targetingMode": "INCLUSIVE"}})
    service = ActionsService(snapshots_service=snapshots, pretargeting_service=targeting)
    result = await service.rollback_to_snapshot("b", 1, True)
    assert {x.split(":")[0] for x in result["changes_made"]} == {
        "excluded_geos", "maximum_qps", "publisher_targeting_values", "publisher_targeting_mode"}
