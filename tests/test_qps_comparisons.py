from datetime import datetime, date, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.dependencies import get_current_user, get_store, require_seat_admin_or_sudo
from api.routers.settings import snapshots as snapshots_router_module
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


@pytest.mark.asyncio
async def test_cap_only_restore_does_not_rewrite_targeting():
    snapshots, targeting, client = AsyncMock(), AsyncMock(), AsyncMock()
    snapshots.get_snapshot.return_value = dict(billing_id="b", maximum_qps=0, qps_captured=True)
    targeting.get_config.return_value = dict(raw_config={"maximumQps": "123"})
    service = ActionsService(snapshots_service=snapshots, pretargeting_service=targeting)
    service._get_pretargeting_client = AsyncMock(return_value=(client, "cfg", "bidder"))
    service._refresh_local_config = AsyncMock(return_value=True)
    await service.rollback_to_snapshot("b", 1, False, initiated_by="admin")
    client.patch_pretargeting_config.assert_awaited_once_with(
        config_id="cfg", update_body={"maximumQps": 0}, update_mask="maximumQps"
    )


@pytest.mark.asyncio
async def test_incomplete_coverage_leaves_experiment_open():
    comparisons, perf = AsyncMock(), AsyncMock()
    comparisons.get_comparison.return_value = dict(
        billing_id="b", status="in_progress", created_at=datetime(2025, 1, 8)
    )
    perf.get_performance_aggregates.return_value = {"days_tracked": 6}
    service = SnapshotsService(performance_repo=perf, comparisons_repo=comparisons)
    with pytest.raises(ValueError, match="Incomplete coverage"):
        await service.complete_comparison(1, "b")
    comparisons.complete_comparison.assert_not_awaited()


@pytest.mark.asyncio
async def test_publisher_batch_folds_changes_in_order():
    client = AsyncMock()
    client.get_pretargeting_config_by_id.return_value = {
        "billingId": "b", "configId": "c",
        "publisherTargeting": {"targetingMode": "INCLUSIVE", "values": ["old"]},
    }
    changes = [
        {"change_type": "set_publisher_mode", "value": "EXCLUSIVE"},
        {"change_type": "add_publisher", "value": "a"},
        {"change_type": "add_publisher", "value": "b"},
        {"change_type": "remove_publisher", "value": "a"},
    ]
    await ActionsService._patch_changes(changes, client, "c", "b")
    client.get_pretargeting_config_by_id.assert_awaited_once()
    client.patch_pretargeting_config.assert_awaited_once_with(
        config_id="c", update_mask="publisherTargeting",
        update_body={"publisherTargeting": {"targetingMode": "EXCLUSIVE", "values": ["b"]}},
    )


@pytest.mark.asyncio
async def test_complete_comparison_skips_zero_reached_queries_in_after_window():
    comparisons, perf = AsyncMock(), AsyncMock()
    comparisons.get_comparison.return_value = dict(
        id=10, billing_id="b", status="in_progress", created_at=datetime(2025, 1, 8)
    )
    perf.get_performance_aggregates.side_effect = [
        dict(days_tracked=7, total_impressions=5000, total_reached_queries=50000, total_spend_usd=10.0),
        dict(days_tracked=7, total_impressions=0, total_reached_queries=0, total_spend_usd=0.0),
    ]
    service = SnapshotsService(performance_repo=perf, comparisons_repo=comparisons)
    with pytest.raises(ValueError, match="No reached queries in after window"):
        await service.complete_comparison(10, "b")
    comparisons.complete_comparison.assert_not_awaited()


@pytest.mark.asyncio
async def test_auto_complete_due_comparisons_completes_valid_and_skips_invalid():
    comparisons, perf = AsyncMock(), AsyncMock()
    due_rows = [
        dict(id=1, billing_id="cfg-ok", status="in_progress", created_at=datetime(2025, 1, 8)),
        dict(id=2, billing_id="cfg-zero", status="in_progress", created_at=datetime(2025, 1, 8)),
        dict(id=3, billing_id="cfg-incomplete", status="in_progress", created_at=datetime(2025, 1, 8)),
    ]
    comparisons.list_due_in_progress_comparisons.return_value = due_rows
    comparisons.get_comparison.side_effect = due_rows
    comparisons.complete_comparison.return_value = dict(id=1, billing_id="cfg-ok", status="completed")

    perf.get_performance_aggregates.side_effect = [
        # cfg-ok: before & after both have 7 days and non-zero reached queries
        dict(days_tracked=7, total_impressions=60480, total_reached_queries=604800, total_spend_usd=100.0),
        dict(days_tracked=7, total_impressions=60480, total_reached_queries=302400, total_spend_usd=95.0),
        # cfg-zero: after window has 0 reached queries -> skip
        dict(days_tracked=7, total_impressions=1000, total_reached_queries=10000, total_spend_usd=10.0),
        dict(days_tracked=7, total_impressions=0, total_reached_queries=0, total_spend_usd=0.0),
        # cfg-incomplete: only 5 days tracked -> skip
        dict(days_tracked=5, total_impressions=1000, total_reached_queries=10000, total_spend_usd=10.0),
    ]

    service = SnapshotsService(performance_repo=perf, comparisons_repo=comparisons)
    result = await service.auto_complete_due_comparisons(min_age_days=7, allowed_buyer_ids=["buyer-1"])

    assert result == {"checked": 3, "completed": 1, "skipped": 2}
    comparisons.list_due_in_progress_comparisons.assert_awaited_once_with(
        min_age_days=7, allowed_buyer_ids=["buyer-1"]
    )
    comparisons.complete_comparison.assert_awaited_once()
    assert comparisons.complete_comparison.await_args.args[0] == 1


@pytest.mark.asyncio
async def test_get_reclaimed_qps_summary_reports_net_and_wasted_qps():
    comparisons = AsyncMock()
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    completed_rows = [
        dict(
            id=i,
            billing_id=f"cfg-{i}",
            comparison_name=f"Push #{i}",
            before_snapshot_id=i,
            avg_qps_delta=qps_delta,
            reached_queries_delta=reached_delta,
            waste_rate_delta_pct=waste_delta,
            status="completed",
            created_at=now,
            completed_at=now,
            auto_created=True,
            changes_summary=f"remove_size: {i}x{i}",
        )
        for i, (qps_delta, reached_delta, waste_delta) in enumerate(
            [
                (-12.5, -1000000, -5.0),
                (2.5, 200000, 1.0),
                (-4.0, -300000, -2.0),
                (-1.0, -50000, None),
                (-0.5, -25000, -4.0),
                (-0.5, -25000, -2.0),
            ],
            start=1,
        )
    ]
    comparisons.list_completed_comparisons_for_buyer.return_value = completed_rows
    comparisons.count_in_progress_comparisons_for_buyer.return_value = 3

    service = SnapshotsService(comparisons_repo=comparisons)
    summary = await service.get_reclaimed_qps_summary(buyer_id="buyer-42", days=30)

    assert summary["buyer_id"] == "buyer-42"
    assert summary["days"] == 30
    assert summary["completed_count"] == 6
    assert summary["in_progress_count"] == 3
    # Reclaimed sums only reductions: 12.5 + 4.0 + 1.0 + 0.5 + 0.5 = 18.5
    assert summary["wasted_qps_reclaimed"] == 18.5
    assert summary["total_qps_reclaimed"] == 18.5
    # Net includes the +2.5 increase: -18.5 + 2.5 = -16.0
    assert summary["net_qps_delta"] == -16.0
    assert summary["total_reached_queries_delta"] == -1200000
    # Avg of [-5.0, 1.0, -2.0, -4.0, -2.0] = -12.0 / 5 = -2.4
    assert summary["avg_waste_rate_delta_pct"] == -2.4
    assert len(summary["recent_completed"]) == 5


@pytest.mark.asyncio
async def test_create_comparison_forwards_auto_created_metadata():
    snapshots, comparisons = AsyncMock(), AsyncMock()
    snapshots.get_snapshot.return_value = dict(
        id=99, billing_id="b-1", created_at=datetime(2025, 1, 8, tzinfo=timezone.utc)
    )
    comparisons.create_comparison.return_value = 42
    comparisons.get_comparison.return_value = dict(
        id=42,
        billing_id="b-1",
        before_snapshot_id=99,
        status="in_progress",
        auto_created=True,
        changes_summary="remove_size: 320x480",
    )

    service = SnapshotsService(snapshots_repo=snapshots, comparisons_repo=comparisons)
    row = await service.create_comparison(
        billing_id="b-1",
        comparison_name="Push (1 change)",
        before_snapshot_id=99,
        auto_created=True,
        changes_summary="remove_size: 320x480",
        buyer_account_id="buyer-7",
    )

    assert row["id"] == 42
    assert comparisons.create_comparison.await_args.kwargs["auto_created"] is True
    assert comparisons.create_comparison.await_args.kwargs["changes_summary"] == "remove_size: 320x480"
    assert comparisons.create_comparison.await_args.kwargs["buyer_account_id"] == "buyer-7"


def test_comparison_summary_and_auto_complete_endpoints(monkeypatch):
    app = FastAPI()
    app.include_router(snapshots_router_module.router)
    sudo_user = SimpleNamespace(id="u-1", role="sudo", email="admin@example.com")
    app.dependency_overrides[get_current_user] = lambda: sudo_user
    app.dependency_overrides[require_seat_admin_or_sudo] = lambda: sudo_user
    app.dependency_overrides[get_store] = lambda: object()

    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    fake_service = SimpleNamespace(
        get_reclaimed_qps_summary=AsyncMock(
            return_value={
                "buyer_id": "buyer-1",
                "days": 30,
                "completed_count": 1,
                "in_progress_count": 2,
                "total_qps_reclaimed": 8.25,
                "wasted_qps_reclaimed": 8.25,
                "net_qps_delta": -8.25,
                "total_reached_queries_delta": -500000,
                "avg_waste_rate_delta_pct": -3.5,
                "recent_completed": [
                    {
                        "id": 7,
                        "billing_id": "12345",
                        "comparison_name": "Push (2 changes)",
                        "before_snapshot_id": 5,
                        "avg_qps_delta": -8.25,
                        "waste_rate_delta_pct": -3.5,
                        "status": "completed",
                        "created_at": now,
                        "completed_at": now,
                        "auto_created": True,
                        "changes_summary": "remove_size: 320x480",
                    }
                ],
            }
        ),
        auto_complete_due_comparisons=AsyncMock(
            return_value={"checked": 3, "completed": 2, "skipped": 1}
        ),
    )

    monkeypatch.setattr(snapshots_router_module, "SnapshotsService", lambda: fake_service)
    monkeypatch.setattr(snapshots_router_module, "resolve_buyer_id", AsyncMock(return_value="buyer-1"))
    monkeypatch.setattr(snapshots_router_module, "get_admin_buyer_ids", AsyncMock(return_value=["buyer-1"]))

    client = TestClient(app)

    summary_resp = client.get("/settings/pretargeting/comparisons/summary?buyer_id=buyer-1&days=30")
    assert summary_resp.status_code == 200
    body = summary_resp.json()
    assert body["completed_count"] == 1
    assert body["in_progress_count"] == 2
    assert body["total_qps_reclaimed"] == 8.25
    assert body["wasted_qps_reclaimed"] == 8.25
    assert body["net_qps_delta"] == -8.25
    assert body["recent_completed"][0]["auto_created"] is True
    assert body["recent_completed"][0]["changes_summary"] == "remove_size: 320x480"

    auto_resp = client.post("/settings/pretargeting/comparisons/auto-complete?min_age_days=7")
    assert auto_resp.status_code == 200
    assert auto_resp.json() == {"checked": 3, "completed": 2, "skipped": 1}
    fake_service.auto_complete_due_comparisons.assert_awaited_once_with(
        min_age_days=7, allowed_buyer_ids=["buyer-1"]
    )
