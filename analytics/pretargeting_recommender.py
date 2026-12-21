"""
Generate optimal pretargeting configuration recommendations.

Constraint: Only 10 pretargeting configs available per account.
Goal: Maximize QPS efficiency with minimal configs.
"""

from dataclasses import dataclass, field
import os


import psycopg
from psycopg.rows import dict_row

from .geo_waste_analyzer import GeoWasteAnalyzer


@dataclass
class PretargetingConfig:
    """A recommended pretargeting configuration."""
    name: str
    description: str
    priority: int  # 1 = highest

    # Size targeting
    included_sizes: list[str] = field(default_factory=list)
    excluded_sizes: list[str] = field(default_factory=list)

    # Geo targeting
    included_geos: list[str] = field(default_factory=list)
    excluded_geos: list[str] = field(default_factory=list)

    # Format targeting
    included_formats: list[str] = field(default_factory=list)

    # Estimated impact
    estimated_impressions: int = 0
    estimated_spend_usd: float = 0
    estimated_waste_reduction_pct: float = 0


@dataclass
class PretargetingRecommendation:
    """Overall pretargeting recommendation."""
    config_limit: int
    configs: list[PretargetingConfig]
    total_estimated_waste_reduction_pct: float
    summary: str


class PretargetingRecommender:
    """Generate optimal pretargeting configs."""

    def __init__(self, db_path_or_dsn: str):
        # Accept either path (ignored) or use env var for Postgres DSN
        self.dsn = os.getenv("POSTGRES_SERVING_DSN", db_path_or_dsn)

    def generate_recommendations(
        self,
        days: int = 7,
        max_configs: int = 10,
        *, buyer_id: str,
    ) -> PretargetingRecommendation:
        if not buyer_id:
            raise ValueError("buyer_id is required")
        summary = GeoWasteAnalyzer(self.dsn).analyze(days, buyer_id=buyer_id)
        excluded = sorted({g.country_code for g in summary.geo_breakdown if g.recommendation == "EXCLUDE"})
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            rows = conn.execute("""
                WITH delivered AS (
                    SELECT creative_id, SUM(impressions) AS imps, SUM(spend_micros) AS micros
                    FROM pretarg_creative_daily
                    WHERE buyer_account_id = %s
                      AND metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                    GROUP BY creative_id
                )
                SELECT c.format, ARRAY_AGG(DISTINCT c.canonical_size ORDER BY c.canonical_size) AS sizes,
                       SUM(d.imps) AS imps, SUM(d.micros) AS micros
                FROM creatives c LEFT JOIN delivered d ON c.id = d.creative_id
                WHERE c.buyer_id = %s AND c.approval_status = 'APPROVED' AND c.format IS NOT NULL
                GROUP BY c.format ORDER BY COUNT(*) DESC, c.format LIMIT %s
            """, (buyer_id, days, buyer_id, max_configs)).fetchall()
        configs = [
            PretargetingConfig(
                name=f"{row['format']} traffic", priority=index,
                description="Approved sizes with seat-wide zero-delivery geos for review.",
                included_sizes=[size for size in row["sizes"] if size],
                excluded_geos=excluded, included_formats=[row["format"]],
                estimated_impressions=int(row["imps"] or 0),
                estimated_spend_usd=float(row["micros"] or 0) / 1_000_000,
                estimated_waste_reduction_pct=summary.estimated_waste_pct,
            ) for index, row in enumerate(rows, 1)
        ]
        return PretargetingRecommendation(
            config_limit=max_configs, configs=configs,
            total_estimated_waste_reduction_pct=summary.estimated_waste_pct if configs else 0,
            summary=f"{len(configs)} formats available. Review {len(excluded)} zero-delivery countries.",
        )

    def get_config_as_json(self, config: PretargetingConfig) -> dict:
        """Convert a config to JSON-serializable format for API response."""
        return {
            'name': config.name,
            'description': config.description,
            'priority': config.priority,
            'targeting': {
                'formats': config.included_formats,
                'sizes': {
                    'included': config.included_sizes[:10],  # First 10 for display
                    'total_count': len(config.included_sizes),
                },
                'geos': {
                    'included': config.included_geos[:10],
                    'excluded': config.excluded_geos,
                    'included_count': len(config.included_geos),
                },
            },
            'estimated_impact': {
                'impressions': config.estimated_impressions,
                'spend_usd': round(config.estimated_spend_usd, 2),
                'waste_reduction_pct': round(config.estimated_waste_reduction_pct, 1),
            },
        }
