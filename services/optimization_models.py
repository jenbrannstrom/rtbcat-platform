"""Read-only counterfactuals. A model is never an authorization to apply a change."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from services.optimization_evidence import ratio


class Review(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )
    buyer_id: str = Field(min_length=1, max_length=128)
    start_date: date | None = None
    end_date: date | None = None
    grain: Literal[
        "app", "app_creative", "app_country", "app_size", "web", "placement"
    ] = "app"
    seed_property_id: str | None = Field(None, min_length=1, max_length=300)
    dimension: Literal["geo", "publisher"] = "geo"
    segment: str | None = Field(None, min_length=1, max_length=300)
    destination: str | None = Field(None, min_length=1, max_length=300)
    percent: float = Field(5, gt=0, le=100)
    retain_pct: float = Field(99, gt=0, le=100)
    billing_id: str | None = Field(None, min_length=1, max_length=128)
    creative_id: str | None = Field(None, min_length=1, max_length=512)
    target_size: str | None = Field(None, min_length=1, max_length=128)
    campaign_id: str | None = Field(None, min_length=1, max_length=512)
    proposal_id: str | None = Field(None, min_length=1, max_length=256)
    days_each_side: int = Field(7, ge=1, le=45)
    offset: int = Field(0, ge=0, le=1000000)
    limit: int = Field(50, ge=1, le=500)
    min_spend_micros: int | None = Field(None, ge=0)
    property_ids: list[str] | None = Field(None, max_length=100)
    country: str | None = Field(None, min_length=1, max_length=128)
    source_type: str | None = Field(None, min_length=1, max_length=64)
    event_type: str | None = Field(None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def dates(self):
        if self.property_ids is not None:
            cleaned = [p.strip() for p in self.property_ids if p and p.strip()]
            if not cleaned:
                raise ValueError("property_ids must contain at least one non-empty ID")
            if any(len(p) > 300 for p in cleaned):
                raise ValueError("Each property_id must be at most 300 characters")
            self.property_ids = list(dict.fromkeys(cleaned))
        if (self.start_date is None) != (self.end_date is None):
            raise ValueError("Pass both inclusive dates or neither")
        if self.end_date is None:
            self.end_date = datetime.now(UTC).date() - timedelta(days=1)
            self.start_date = self.end_date - timedelta(days=29)
        if self.start_date < date(1970, 1, 1) or self.end_date >= date.max:
            raise ValueError("Unsupported report date")
        if not 0 <= (self.end_date - self.start_date).days < 90:
            raise ValueError("Choose 1 to 90 days")
        return self

    @property
    def window(self):
        return self.buyer_id, self.start_date, self.end_date


def candidate(row):
    return (
        row["segment"]
        and row["segment"].strip().lower() not in {"unknown", "other", "(unknown)"}
        and (row["requests"] or 0) > 0
    )


def rank(rows, operation):
    eligible = [r for r in rows if candidate(r)]
    if operation == "find_wasted_qps":
        eligible = [r for r in eligible if (r["gap_pp"] or 0) > 0 or r["idle_requests"]]
        return sorted(
            eligible,
            key=lambda r: (r["gap_pp"] or 0, r["idle_requests"] or 0),
            reverse=True,
        )
    if operation == "find_high_value_inventory":
        return sorted(
            eligible,
            key=lambda r: (
                bool(r.get("observed_qualified")),
                r["spend_micros"] or 0,
                r["impressions"] or 0,
            ),
            reverse=True,
        )
    return eligible


def simulate(req, rows, reallocate=False):
    by_id = {r["segment"]: r for r in rows if candidate(r)}
    src = by_id.get(req.segment)
    dst = by_id.get(req.destination) if reallocate else None
    if not src or (reallocate and (not dst or src is dst)):
        raise HTTPException(
            400,
            "Choose distinct observed segments with requests in the same dimension.",
        )
    days = (req.end_date - req.start_date).days + 1
    if any(r["impressions"] is None for r in (src, dst) if r):
        raise HTTPException(400, "Impression totals unavailable.")
    f = req.percent / 100
    moved = src["requests"] * f
    gain_factor = moved / dst["requests"] if dst else 0
    lost = src["impressions"] * f
    gained = dst["impressions"] * gain_factor if dst else 0
    total = sum(r["impressions"] or 0 for r in rows)
    cost_known = all(
        r["spend_micros"] is not None for r in rows if r["requests"] or r["impressions"]
    )
    cost = sum(r["spend_micros"] or 0 for r in rows)
    spend_loss = src["spend_micros"] * f if cost_known else None
    spend_gain = (
        (dst["spend_micros"] * gain_factor if dst else 0) if cost_known else None
    )
    retained = ratio(total - lost + gained, total, 100)
    spend_retained = (
        ratio(cost - spend_loss + spend_gain, cost, 100) if cost_known else None
    )
    limits = [1.0]
    for volume, at_risk in ((total, lost), (cost, spend_loss)):
        if volume and at_risk:
            limits.append(volume * (1 - req.retain_pct / 100) * f / at_risk)
    cap = min(limits)
    complete = all(r["signal"] == "complete" for r in (src, dst) if r)
    return {
        "source": src["segment"],
        "destination": dst["segment"] if dst else None,
        "scenario_pct": req.percent,
        "retain_pct": req.retain_pct,
        "requests_affected": round(moved),
        "moved_qps": round(moved / (days * 86400), 3),
        "freed_qps": 0 if dst else round(moved / (days * 86400), 3),
        "impressions_at_risk": round(lost),
        "replacement_impressions": round(gained),
        "net_impressions": round(gained - lost),
        "buyer_impressions_retained_pct": retained,
        "spend_at_risk_micros": round(spend_loss) if cost_known else None,
        "net_spend_micros": round(spend_gain - spend_loss) if cost_known else None,
        "buyer_spend_retained_pct": spend_retained,
        "max_reduction_qps_at_both_floors": round(
            src["requests"] * cap / (days * 86400), 3
        )
        if not dst and complete and cost_known and cost and total
        else None,
        "proxy_floors_met": retained >= req.retain_pct
        and spend_retained >= req.retain_pct
        if complete and retained is not None and spend_retained is not None
        else None,
        "qualified_conversion_floor_verified": False,
        "evidence": "full window" if complete else "partial window",
        "assumptions": "Linear historical rates at constant mix. Replacement inventory and budget must be confirmed. "
        "Buyer-level proxy floors cannot guarantee campaign conversions. Stop on any volume or CPA breach.",
    }


def size_case(req, original, sizes):
    target = next(
        (r for r in sizes if r["size"] == req.target_size and r["reached"]), None
    )
    if not target or not original or not original["reached"]:
        raise HTTPException(
            400, "Choose an observed creative and target size in this configuration."
        )
    if req.target_size in (original["size"], original["canonical_size"]):
        raise HTTPException(400, "Choose a different size.")
    tested = original["reached"] * req.percent / 100
    expected = tested * target["impressions"] / target["reached"]
    baseline = original["impressions"] * req.percent / 100
    return {
        "creative_id": req.creative_id,
        "original_size": original["canonical_size"] or original["size"],
        "target_size": req.target_size,
        "reached_in_test": round(tested),
        "reference_impressions": round(baseline),
        "scenario_impressions": round(expected),
        "difference": round(expected - baseline),
        "existing_creative_retained": True,
        "qualified_conversion_floor_verified": False,
        "assumptions": "Compare equal reached samples using the configuration size benchmark. "
        "Eligibility, incremental supply, CPM and conversion quality are unknown. Keep the original live.",
    }
