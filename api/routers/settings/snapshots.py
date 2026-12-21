"""Pretargeting snapshot and comparison routes."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import (
    get_admin_buyer_ids,
    get_current_user,
    get_store,
    require_billing_id_admin,
    require_seat_admin_or_sudo,
    resolve_buyer_id,
)
from services.auth_service import User
from services.snapshots_service import SnapshotsService

from .models import (
    AutoCompleteComparisonsResponse,
    ComparisonCreate,
    ComparisonResponse,
    ComparisonSummaryResponse,
    SnapshotCreate,
    SnapshotResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["RTB Settings"])


@router.post("/settings/pretargeting/snapshot", response_model=SnapshotResponse)
async def create_pretargeting_snapshot(
    request: SnapshotCreate,
    _user: User = Depends(require_seat_admin_or_sudo),
    store=Depends(get_store),
) -> SnapshotResponse:
    """
    Create a snapshot of a pretargeting config's current state and performance.

    This captures:
    - Current config settings (geos, sizes, formats, etc.)
    - Performance over the last seven completed days
    - Computed averages (daily impressions, spend, CTR, CPM)

    Use this before making changes to track the "before" state.
    """
    try:
        await require_billing_id_admin(request.billing_id, store=store, user=_user)
        snapshot_service = SnapshotsService()
        row = await snapshot_service.create_snapshot(
            billing_id=request.billing_id,
            snapshot_name=request.snapshot_name,
            snapshot_type=request.snapshot_type,
            notes=request.notes,
        )

        return SnapshotResponse(**row)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create snapshot: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create snapshot: {str(e)}")


@router.get("/settings/pretargeting/snapshots", response_model=list[SnapshotResponse])
async def list_pretargeting_snapshots(
    billing_id: Optional[str] = Query(
        None,
        description="Filter by pretargeting config ID (billing_id)",
    ),
    limit: int = Query(50, ge=1, le=200),
    _user: User = Depends(get_current_user),
) -> list[SnapshotResponse]:
    """List pretargeting snapshots, optionally filtered by pretargeting config ID."""
    try:
        snapshot_service = SnapshotsService()
        rows = await snapshot_service.list_snapshots(billing_id=billing_id, limit=limit)

        return [
            SnapshotResponse(**row)
            for row in rows
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list snapshots: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list snapshots: {str(e)}")


@router.post("/settings/pretargeting/comparison", response_model=ComparisonResponse)
async def create_comparison(
    request: ComparisonCreate,
    _user: User = Depends(require_seat_admin_or_sudo),
    store=Depends(get_store),
) -> ComparisonResponse:
    """
    Start a new A/B comparison for a pretargeting config.

    This creates a comparison record linking to a "before" snapshot.
    After making changes to the config, use the complete endpoint to
    compute deltas from the matching post-change window.
    """
    try:
        await require_billing_id_admin(request.billing_id, store=store, user=_user)
        snapshot_service = SnapshotsService()
        row = await snapshot_service.create_comparison(
            billing_id=request.billing_id,
            comparison_name=request.comparison_name,
            before_snapshot_id=request.before_snapshot_id,
            before_start_date=request.before_start_date,
            before_end_date=request.before_end_date,
        )

        return ComparisonResponse(**row)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create comparison: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create comparison: {str(e)}")


@router.get("/settings/pretargeting/comparisons", response_model=list[ComparisonResponse])
async def list_comparisons(
    billing_id: Optional[str] = Query(
        None,
        description="Filter by pretargeting config ID (billing_id)",
    ),
    status: Optional[str] = Query(None, description="Filter by status (in_progress, completed)"),
    limit: int = Query(50, ge=1, le=200),
    _user: User = Depends(get_current_user),
) -> list[ComparisonResponse]:
    """List A/B comparisons, optionally filtered by pretargeting config ID or status."""
    try:
        snapshot_service = SnapshotsService()
        rows = await snapshot_service.list_comparisons(
            billing_id=billing_id,
            status=status,
            limit=limit,
        )

        return [
            ComparisonResponse(**row)
            for row in rows
        ]

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to list comparisons: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list comparisons: {str(e)}")


# =============================================================================

@router.get("/settings/pretargeting/comparisons/summary", response_model=ComparisonSummaryResponse)
async def get_comparisons_summary(
    buyer_id: Optional[str] = Query(None, description="Buyer/seat ID to scope ROI summary"),
    days: int = Query(30, ge=1, le=365, description="Lookback window in days for completed comparisons"),
    user: User = Depends(get_current_user),
    store=Depends(get_store),
) -> ComparisonSummaryResponse:
    """Return seat-level QPS Reclaimed ROI summary across pretargeting comparisons."""
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        snapshot_service = SnapshotsService()
        summary = await snapshot_service.get_reclaimed_qps_summary(
            buyer_id=resolved_buyer_id,
            days=days,
        )
        return ComparisonSummaryResponse(**summary)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to compute comparisons summary: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to compute comparisons summary: {str(e)}")


@router.post("/settings/pretargeting/comparisons/auto-complete", response_model=AutoCompleteComparisonsResponse)
async def auto_complete_comparisons(
    min_age_days: int = Query(7, ge=1, le=90, description="Minimum age in days before auto-completing"),
    user: User = Depends(require_seat_admin_or_sudo),
) -> AutoCompleteComparisonsResponse:
    """Auto-complete due in-progress comparisons scoped to the caller's administered seats."""
    try:
        allowed_buyer_ids = await get_admin_buyer_ids(user)
        snapshot_service = SnapshotsService()
        result = await snapshot_service.auto_complete_due_comparisons(
            min_age_days=min_age_days,
            allowed_buyer_ids=allowed_buyer_ids,
        )
        return AutoCompleteComparisonsResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to auto-complete comparisons: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to auto-complete comparisons: {str(e)}")


@router.post("/settings/pretargeting/comparisons/{comparison_id}/complete", response_model=ComparisonResponse)
async def complete_comparison(
    comparison_id: int,
    user: User = Depends(require_seat_admin_or_sudo),
    store=Depends(get_store),
):
    service = SnapshotsService()
    row = await service.get_comparison(comparison_id)
    if not row:
        raise HTTPException(status_code=404, detail="Comparison not found")
    await require_billing_id_admin(row["billing_id"], store=store, user=user)
    try:
        return ComparisonResponse(**await service.complete_comparison(comparison_id, row["billing_id"]))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
