"""
Analyze geographic QPS waste.

Question: Are we receiving traffic from geos our advertisers don't want?
This helps identify geos that should be excluded from pretargeting.
"""

from dataclasses import dataclass
from typing import Optional
import os

import psycopg
from psycopg.rows import dict_row
from utils.country_codes import COUNTRY_NAMES, normalize_country_code
from services.qps_rates import _safe_rate


@dataclass
class GeoStats:
    """Statistics for a single geography."""
    country_code: str
    country_name: str
    impressions: int
    reached_queries: int
    qps_waste_pct: float
    clicks: int
    spend_usd: float
    ctr: float                   # clicks / impressions
    cpm: float                   # cost per thousand impressions
    creative_count: int          # number of creatives active in this geo
    recommendation: str          # "EXCLUDE", "MONITOR", "OK", "EXPAND"


@dataclass
class GeoWasteSummary:
    """Geographic waste analysis."""
    total_geos: int
    geos_with_traffic: int
    geos_to_exclude: int         # Low performance geos
    geos_to_monitor: int         # Borderline geos
    geos_performing_well: int    # Good geos
    estimated_waste_pct: float   # Share of reach in exclusion candidates
    total_spend_usd: float
    wasted_spend_usd: float
    geo_breakdown: list[GeoStats]


class GeoWasteAnalyzer:
    """Analyze geographic QPS waste."""

    def __init__(self, db_path_or_dsn: str):
        # Accept either path (ignored) or use env var for Postgres DSN
        self.dsn = os.getenv("POSTGRES_SERVING_DSN", db_path_or_dsn)

    def analyze(
        self,
        days: int = 7,
        min_impressions: int = 100,
        low_ctr_threshold: float = 0.5,
        low_cpm_threshold: float = 0.3,
        billing_ids: Optional[list[str]] = None,
        buyer_id: Optional[str] = None,
    ) -> GeoWasteSummary:
        """Use reach for sample size so zero-delivery countries remain visible."""
        filters = ["metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE"]
        params = [days]
        if buyer_id:
            filters.append("buyer_account_id = %s")
            params.append(buyer_id)
        if billing_ids is not None:
            filters.append("billing_id = ANY(%s)")
            params.append(billing_ids)
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            rows = conn.execute(f"""
                SELECT country, SUM(reached_queries) AS reached, SUM(impressions) AS imps,
                       SUM(spend_micros) AS micros
                FROM pretarg_geo_daily
                WHERE {" AND ".join(filters)}
                GROUP BY country HAVING SUM(reached_queries) > 0
                ORDER BY SUM(reached_queries) DESC
            """, params).fetchall()
        stats = []
        for row in rows:
            reached, imps = int(row["reached"]), int(row["imps"] or 0)
            spend = float(row["micros"] or 0) / 1_000_000
            code = normalize_country_code(row["country"])
            rate = _safe_rate(imps, reached)
            recommendation = "MONITOR"
            if reached >= min_impressions and code in COUNTRY_NAMES:
                recommendation = "EXCLUDE" if not imps else "OK"
            stats.append(GeoStats(
                country_code=code, country_name=COUNTRY_NAMES.get(code, row["country"]),
                reached_queries=reached, impressions=imps, qps_waste_pct=round(100-rate, 2),
                spend_usd=spend, cpm=spend * 1000 / imps if imps else 0,
                clicks=0, ctr=0, creative_count=0, recommendation=recommendation,
            ))
        excluded = [g for g in stats if g.recommendation == "EXCLUDE"]
        return GeoWasteSummary(
            total_geos=len(stats), geos_with_traffic=len(stats), geos_to_exclude=len(excluded),
            geos_to_monitor=sum(g.recommendation == "MONITOR" for g in stats),
            geos_performing_well=sum(g.recommendation == "OK" for g in stats),
            estimated_waste_pct=_safe_rate(sum(g.reached_queries for g in excluded), sum(g.reached_queries for g in stats)),
            total_spend_usd=sum(g.spend_usd for g in stats),
            wasted_spend_usd=sum(g.spend_usd for g in excluded), geo_breakdown=stats,
        )

    def get_pretargeting_geo_config(self, days: int = 7, *, buyer_id: str) -> dict:
        summary = self.analyze(days, buyer_id=buyer_id)

        include_geos = []
        exclude_geos = []

        for geo in summary.geo_breakdown:
            if geo.recommendation == "EXCLUDE":
                exclude_geos.append({
                    'code': geo.country_code,
                    'name': geo.country_name,
                    'reason': f"No impressions from {geo.reached_queries:,} reached queries",
                })
            elif geo.recommendation in ["OK", "EXPAND"]:
                include_geos.append({
                    'code': geo.country_code,
                    'name': geo.country_name,
                    'impressions': geo.impressions,
                    'ctr': geo.ctr,
                })

        return {
            'include': include_geos,
            'exclude': exclude_geos,
            'estimated_savings_usd': summary.wasted_spend_usd,
        }
