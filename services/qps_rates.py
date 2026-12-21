"""Bounded percentages shared by Home and bidstream analytics."""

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
    import math
    if not math.isfinite(rate):
        return 0.0
    return min(rate, 100.0)


def qps_rates(impressions, reached, wins=None, bids_in_auction=None):
    delivery = round(_safe_rate(impressions, reached), 2)
    return {
        "delivery_win_rate_pct": delivery,
        "qps_waste_pct": round(100 - delivery, 2),
        "auction_win_rate_pct": round(_safe_rate(wins, bids_in_auction), 2) if bids_in_auction else None,
    }
