"""Bounded percentages and QPS waste metrics shared by Home and bidstream analytics."""

from __future__ import annotations

import math
from typing import Any


def _safe_rate(numerator: object, denominator: object) -> float:
    """Return (numerator / denominator * 100) clamped to [0, 100].

    Safely coerces Decimal, string, or None inputs to float and guards
    against division by zero, NaN, and Infinity.
    """
    try:
        n = float(numerator) if numerator is not None else 0.0
        d = float(denominator) if denominator is not None else 0.0
    except (TypeError, ValueError):
        return 0.0
    if d <= 0 or n < 0:
        return 0.0
    rate = n / d * 100
    if not math.isfinite(rate):
        return 0.0
    return min(rate, 100.0)


def _safe_non_negative_int(value: object) -> int | None:
    """Coerce numeric value to a non-negative int, or None if unavailable/invalid."""
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    return max(int(numeric), 0)


def qps_rates(impressions, reached, wins=None, bids_in_auction=None):
    delivery = round(_safe_rate(impressions, reached), 2)
    return {
        "delivery_win_rate_pct": delivery,
        "qps_waste_pct": round(100 - delivery, 2),
        "auction_win_rate_pct": round(_safe_rate(wins, bids_in_auction), 2) if bids_in_auction else None,
    }


def qps_waste_metrics(
    reached: object,
    impressions: object,
    window_seconds: object,
    *,
    bids: object = None,
    bids_in_auction: object = None,
    auctions_won: object = None,
    maximum_qps: object = None,
) -> dict[str, Any]:
    """Compute canonical QPS waste, cap utilization, and 4-stage loss counts."""
    reached_int = _safe_non_negative_int(reached) or 0
    impressions_int = _safe_non_negative_int(impressions) or 0
    wasted_queries = max(reached_int - impressions_int, 0)

    try:
        ws = float(window_seconds) if window_seconds is not None else 0.0
    except (TypeError, ValueError):
        ws = 0.0
    if not math.isfinite(ws) or ws <= 0:
        avg_qps = 0.0
        wasted_qps = 0.0
    else:
        avg_qps = round(reached_int / ws, 3)
        wasted_qps = round(wasted_queries / ws, 3)

    cap_utilization_pct: float | None = None
    if maximum_qps is not None:
        try:
            max_qps_float = float(maximum_qps)
        except (TypeError, ValueError):
            max_qps_float = 0.0
        if math.isfinite(max_qps_float) and max_qps_float > 0:
            cap_utilization_pct = round(avg_qps / max_qps_float * 100, 1)

    bids_int = _safe_non_negative_int(bids)
    bids_in_auction_int = _safe_non_negative_int(bids_in_auction)
    auctions_won_int = _safe_non_negative_int(auctions_won)

    no_bid_queries = (
        max(reached_int - bids_int, 0) if bids_int is not None else None
    )
    filtered_bids = (
        max(bids_int - bids_in_auction_int, 0)
        if bids_int is not None and bids_in_auction_int is not None
        else None
    )
    auction_losses = (
        max(bids_in_auction_int - auctions_won_int, 0)
        if bids_in_auction_int is not None and auctions_won_int is not None
        else None
    )
    render_losses = (
        max(auctions_won_int - impressions_int, 0)
        if auctions_won_int is not None
        else None
    )

    return {
        "wasted_queries": wasted_queries,
        "avg_qps": avg_qps,
        "wasted_qps": wasted_qps,
        "cap_utilization_pct": cap_utilization_pct,
        "no_bid_queries": no_bid_queries,
        "filtered_bids": filtered_bids,
        "auction_losses": auction_losses,
        "render_losses": render_losses,
    }
