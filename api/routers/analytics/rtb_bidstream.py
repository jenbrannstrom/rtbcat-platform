"""RTB Funnel & Drilldowns Router.

Handles RTB funnel analysis, publisher/geo breakdowns, config performance,
creative win performance, and app drill-down endpoints.
"""

import logging
from datetime import date, timedelta
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from fastapi import APIRouter, HTTPException, Query, Depends

from api.dependencies import get_store, get_current_user, resolve_buyer_id, require_buyer_access_level
from storage.postgres_database import pg_execute
from services.auth_service import User
from services.rtb_bidstream_service import RtbBidstreamService
from .common import validate_identifier_integrity, validate_billing_id_ownership

logger = logging.getLogger(__name__)

router = APIRouter(tags=["RTB Analytics"])

# Singleton service instance
_service: Optional[RtbBidstreamService] = None


def get_rtb_bidstream_service() -> RtbBidstreamService:
    """Get or create the RTB bidstream service singleton."""
    global _service
    if _service is None:
        _service = RtbBidstreamService()
    return _service


@router.get("/analytics/rtb-funnel", tags=["RTB Analytics"])
async def get_rtb_bidstream(
    days: int = Query(7, ge=1, le=90),
    buyer_id: Optional[str] = Query(None, description="Filter by buyer seat ID"),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get RTB funnel analysis from database.

    Provides:
    - Funnel summary: Reached Queries -> Impressions
    - Publisher performance with win rates
    - Geographic breakdown

    Args:
        days: Number of days to analyze
        buyer_id: Optional buyer seat ID to filter results
    """
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        svc = get_rtb_bidstream_service()
        return await svc.get_rtb_funnel(days, resolved_buyer_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get RTB funnel data: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/rtb-funnel/publishers", tags=["RTB Analytics"])
async def get_rtb_publishers(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    days: int = Query(7, ge=1, le=90),
    buyer_id: Optional[str] = Query(None, description="Filter by buyer seat ID"),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get publisher performance breakdown from database.

    Shows win rates and pretargeting filter rates by publisher.
    """
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        svc = get_rtb_bidstream_service()
        return await svc.get_publishers(days=days, limit=limit, offset=offset, buyer_id=resolved_buyer_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get publisher performance: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/rtb-funnel/geos", tags=["RTB Analytics"])
async def get_rtb_geos(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    days: int = Query(7, ge=1, le=90),
    buyer_id: Optional[str] = Query(None, description="Filter by buyer seat ID"),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get geographic performance breakdown from database.

    Shows win rates and auction participation by country.
    """
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        svc = get_rtb_bidstream_service()
        return await svc.get_geos(days=days, limit=limit, offset=offset, buyer_id=resolved_buyer_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get geo performance: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/rtb-funnel/configs", tags=["RTB Analytics"])
async def get_config_performance(
    days: int = Query(7, ge=1, le=30),
    buyer_id: Optional[str] = Query(None, description="Filter by buyer seat ID"),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get performance breakdown by pretargeting config (billing_id).

    Reads from precomputed config breakdown tables and aggregates by
    pretargeting config ID (`billing_id`) to show:
    - Reached queries and impressions per config
    - Size-level performance within each config
    - Win rate vs waste percentages
    - Settings derived from the data (format, geos, platforms)

    Only returns data for `billing_id` values that belong to the specified buyer seat
    (or current account if not specified).

    Args:
        days: Number of days to analyze (default 7, max 30)
        buyer_id: Optional buyer seat ID to filter results
    """
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        svc = get_rtb_bidstream_service()
        return await svc.get_config_performance(days, resolved_buyer_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get config performance: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/rtb-funnel/configs/{billing_id}/breakdown", tags=["RTB Analytics"])
async def get_config_breakdown(
    billing_id: str,
    by: str = Query("size", pattern="^(size|geo|publisher|creative)$"),
    days: int = Query(7, ge=1, le=30),
    buyer_id: Optional[str] = Query(None, description="Filter by buyer seat ID"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    sort_by: str = Query("reached", pattern="^(reached|spend|impressions|win_rate|wasted_qps|name)$"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get detailed breakdown for a specific pretargeting config.

    Breakdown types:
    - size: By creative size (300x250, 320x50, etc.)
    - geo: By country/region
    - publisher: By app/publisher
    - creative: By individual creative ID
    """
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        validate_identifier_integrity(buyer_id=resolved_buyer_id, billing_id=billing_id)
        await validate_billing_id_ownership(billing_id, resolved_buyer_id)
        svc = get_rtb_bidstream_service()
        return await svc.get_config_breakdown(
            billing_id,
            by,
            days,
            resolved_buyer_id,
            limit=limit, offset=offset,
            sort_by=sort_by,
            sort_dir=sort_dir,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get config breakdown: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/rtb-funnel/configs/{billing_id}/creatives", tags=["RTB Analytics"])
async def get_config_creatives(
    billing_id: str,
    size: Optional[str] = Query(None, description="Filter by creative size (e.g. 320x50)"),
    days: int = Query(30, ge=1, le=90),
    buyer_id: Optional[str] = Query(None, description="Filter by buyer seat ID"),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """List creatives for a config (optionally filtered by size)."""
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        validate_identifier_integrity(buyer_id=resolved_buyer_id, billing_id=billing_id)
        await validate_billing_id_ownership(billing_id, resolved_buyer_id)
        svc = get_rtb_bidstream_service()
        return await svc.get_config_creatives(billing_id, days, resolved_buyer_id, size)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get creatives for config {billing_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/rtb-funnel/creatives", tags=["RTB Analytics"])
async def get_creative_win_performance(
    days: int = Query(7, ge=1, le=30),
    limit: int = Query(50, ge=1, le=200),
    buyer_id: Optional[str] = Query(None, description="Filter by buyer seat ID"),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get creative performance using WIN RATE metrics.

    Shows: reached, bids, impressions won, win rate, waste
    NOT: clicks, CTR, conversions (that's media buyer's job)

    Status classification:
    - great: >50% win rate
    - ok: 20-50% win rate
    - review: <20% win rate
    """
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        svc = get_rtb_bidstream_service()
        return await svc.get_creative_win_performance(
            days=days,
            limit=limit,
            buyer_id=resolved_buyer_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get creative win performance: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/app-drilldown", tags=["RTB Analytics"])
async def get_app_drilldown(
    app_name: str = Query(..., description="App name to analyze"),
    billing_id: Optional[str] = Query(None, description="Filter by pretargeting config"),
    days: int = Query(7, ge=1, le=90),
    buyer_id: Optional[str] = Query(
        None,
        description="Filter by buyer seat ID",
    ),
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Get detailed breakdown for a specific app/publisher.

    Returns:
    - Summary stats
    - Breakdown by creative size/format (identifies wasteful formats)
    - Breakdown by country
    - Breakdown by creative ID (with links to creative details)

    `buyer_id` scopes the app precompute queries. When `billing_id` is also provided,
    it is additionally used for ownership validation.
    """
    try:
        resolved_buyer_id = await resolve_buyer_id(buyer_id, store=store, user=user)
        if billing_id:
            validate_identifier_integrity(buyer_id=resolved_buyer_id, billing_id=billing_id)
            await validate_billing_id_ownership(billing_id, resolved_buyer_id)
        svc = get_rtb_bidstream_service()
        return await svc.get_app_drilldown(
            app_name, days, billing_id, resolved_buyer_id
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get app drilldown: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/analytics/rtb-funnel/configs/{billing_id}/investigation")
async def get_config_investigation(
    billing_id: str,
    buyer_id: str,
    days: int = Query(7, ge=1, le=30),
    creative_id: str | None = None,
    store=Depends(get_store),
    user: User = Depends(get_current_user),
) -> dict[str, Any]:
    from services.config_investigation_service import investigate_config

    resolved = await resolve_buyer_id(buyer_id, store=store, user=user)
    if not resolved:
        raise HTTPException(400, "buyer_id is required.")
    validate_identifier_integrity(buyer_id=resolved, billing_id=billing_id)
    await validate_billing_id_ownership(billing_id, resolved)
    end = date.today()
    return await investigate_config(resolved, billing_id, end - timedelta(days=days - 1), end, creative_id)


class CampaignDeliveryGoal(BaseModel):
    event_type: Literal[
        "install", "open", "registration", "tutorial_complete", "level_achieved",
        "first_purchase", "first_deposit", "purchase", "subscription",
        "add_to_cart", "checkout", "custom",
    ]
    target_cpa: float = Field(lt=1e12, ge=0.000001, allow_inf_nan=False)
    min_daily_conversions: int = Field(ge=1, le=2147483647)


@router.put("/analytics/campaigns/{campaign_id}/delivery-goal")
async def save_campaign_delivery_goal(
    campaign_id: str,
    buyer_id: str,
    goal: CampaignDeliveryGoal,
    user: User = Depends(get_current_user),
) -> dict:
    """Record the manager's target without staging any pretargeting changes."""
    await require_buyer_access_level(buyer_id, "admin", user)
    written = await pg_execute("""
        INSERT INTO campaign_delivery_goals
            (buyer_id, campaign_id, event_type, target_cpa, min_daily_conversions, updated_by)
        SELECT %s, %s, %s, %s, %s, %s
        WHERE EXISTS (
          SELECT 1 FROM creative_campaigns cc JOIN creatives c ON c.id = cc.creative_id
          WHERE cc.campaign_id = %s AND c.buyer_id = %s
        )
        ON CONFLICT (buyer_id, campaign_id) DO UPDATE SET
            event_type = EXCLUDED.event_type, target_cpa = EXCLUDED.target_cpa,
            min_daily_conversions = EXCLUDED.min_daily_conversions,
            updated_by = EXCLUDED.updated_by, updated_at = CURRENT_TIMESTAMP
    """, (buyer_id, campaign_id, goal.event_type, goal.target_cpa,
          goal.min_daily_conversions, user.id, campaign_id, buyer_id))
    if not written:
        raise HTTPException(404, "Campaign not found.")
    return goal.model_dump()
