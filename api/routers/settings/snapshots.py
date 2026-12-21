"""Pretargeting snapshot and comparison routes."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import get_store, require_billing_id_admin, get_current_user, require_seat_admin_or_sudo
from services.auth_service import User
from services.snapshots_service import SnapshotsService

from .models import ComparisonCreate, ComparisonResponse, SnapshotCreate, SnapshotResponse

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
