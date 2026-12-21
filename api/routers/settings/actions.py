"""Pretargeting apply/suspend/activate/rollback routes."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from api.dependencies import (
    get_store,
    require_billing_id_admin,
    require_seat_admin_or_sudo,
)
from services.auth_service import User
from services.actions_service import ActionsService
from storage.postgres_store import PostgresStore

from .models import (
    ApplyAllResponse,
    ApplyChangeRequest,
    ApplyChangeResponse,
    RollbackRequest,
    RollbackResponse,
    SuspendActivateResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["RTB Settings"])


@router.post("/settings/pretargeting/{billing_id}/apply", response_model=ApplyChangeResponse)
async def apply_pending_change(
    billing_id: str,
    request: ApplyChangeRequest,
    user: User = Depends(require_seat_admin_or_sudo),
    store: PostgresStore = Depends(get_store),
) -> ApplyChangeResponse:
    """
    Apply a single pending change to Google Authorized Buyers.

    WARNING: This modifies your live pretargeting configuration!
    Use dry_run=True (default) to preview changes first.

    Supports:
    - add_size / remove_size
    - add_geo / remove_geo
    - add_format / remove_format
    - set_maximum_qps
    - add_publisher / remove_publisher
    - set_publisher_mode
    """
    await require_billing_id_admin(billing_id, store=store, user=user)
    try:
        service = ActionsService()
        result = await service.apply_pending_change(
            billing_id=billing_id,
            change_id=request.change_id,
            dry_run=request.dry_run,
            actor=str(user.id),
        )
        return ApplyChangeResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to apply change: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to apply change: {str(e)}")


@router.post("/settings/pretargeting/{billing_id}/apply-all", response_model=ApplyAllResponse)
async def apply_all_pending_changes(
    billing_id: str,
    dry_run: bool = Query(True, description="Preview changes without applying"),
    user: User = Depends(require_seat_admin_or_sudo),
    store: PostgresStore = Depends(get_store),
) -> ApplyAllResponse:
    """
    Apply all pending changes for a pretargeting config ID (`billing_id`) to Google.

    WARNING: This modifies your live pretargeting configuration!
    Use dry_run=True (default) to preview changes first.
    """
    await require_billing_id_admin(billing_id, store=store, user=user)
    try:
        service = ActionsService()
        result = await service.apply_all_pending_changes(
            billing_id=billing_id,
            dry_run=dry_run,
            actor=str(user.id),
        )
        return ApplyAllResponse(**result)

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to apply all changes: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to apply all changes: {str(e)}")


@router.post("/settings/pretargeting/{billing_id}/suspend", response_model=SuspendActivateResponse)
async def suspend_pretargeting_config(
    billing_id: str,
    user: User = Depends(require_seat_admin_or_sudo),
    store: PostgresStore = Depends(get_store),
) -> SuspendActivateResponse:
    """
    Suspend a pretargeting configuration.

    This immediately stops QPS from being consumed by this config.
    Creates an auto-snapshot before suspending for easy rollback.

    WARNING: This affects live bidding!
    """
    await require_billing_id_admin(billing_id, store=store, user=user)
    try:
        service = ActionsService()
        result = await service.suspend_config(billing_id=billing_id, actor=str(user.id))
        return SuspendActivateResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to suspend config: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to suspend config: {str(e)}")


@router.post("/settings/pretargeting/{billing_id}/activate", response_model=SuspendActivateResponse)
async def activate_pretargeting_config(
    billing_id: str,
    user: User = Depends(require_seat_admin_or_sudo),
    store: PostgresStore = Depends(get_store),
) -> SuspendActivateResponse:
    """
    Activate a suspended pretargeting configuration.

    This resumes QPS consumption for this config.

    WARNING: This affects live bidding!
    """
    await require_billing_id_admin(billing_id, store=store, user=user)
    try:
        service = ActionsService()
        result = await service.activate_config(billing_id=billing_id, actor=str(user.id))
        return SuspendActivateResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to activate config: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to activate config: {str(e)}")


@router.post("/settings/pretargeting/{billing_id}/rollback", response_model=RollbackResponse)
async def rollback_to_snapshot(
    billing_id: str,
    request: RollbackRequest,
    user: User = Depends(require_seat_admin_or_sudo),
    store: PostgresStore = Depends(get_store),
) -> RollbackResponse:
    """
    Rollback a pretargeting config to a previous snapshot state.

    This restores the config to its state at the time of the snapshot.
    Use dry_run=True (default) to preview what would change.

    WARNING: This modifies your live pretargeting configuration!
    """
    await require_billing_id_admin(billing_id, store=store, user=user)
    try:
        service = ActionsService()
        result = await service.rollback_to_snapshot(
            billing_id=billing_id,
            snapshot_id=request.snapshot_id,
            dry_run=request.dry_run,
            reason=request.reason,
            proposal_id=request.proposal_id,
            initiated_by=getattr(user, "id", None),
        )
        return RollbackResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to rollback: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to rollback: {str(e)}")
