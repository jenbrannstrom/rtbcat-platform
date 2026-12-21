"""Postgres repository for performance aggregates (SQL only)."""

from __future__ import annotations

from typing import Any, Optional

from storage.postgres_database import pg_query, pg_query_one, pg_execute


class PerformanceRepository:
    """SQL-only repository for performance aggregates."""

    async def upsert_performance_metric(
        self,
        creative_id: str,
        metric_date: str,
        impressions: int,
        clicks: int,
        spend_micros: int,
        reached_queries: int = 0,
        campaign_id: Optional[str] = None,
        geography: Optional[str] = None,
        device_type: Optional[str] = None,
        placement: Optional[str] = None,
    ) -> None:
        """Upsert a single performance metric row."""
        await pg_execute("""
            INSERT INTO performance_metrics (
                creative_id, campaign_id, metric_date,
                impressions, clicks, spend_micros,
                geography, device_type, placement, reached_queries
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (creative_id, metric_date, geography, device_type, placement)
            DO UPDATE SET
                impressions = performance_metrics.impressions + EXCLUDED.impressions,
                clicks = performance_metrics.clicks + EXCLUDED.clicks,
                spend_micros = performance_metrics.spend_micros + EXCLUDED.spend_micros,
                reached_queries = performance_metrics.reached_queries + EXCLUDED.reached_queries
        """, (
            creative_id,
            campaign_id,
            metric_date,
            impressions,
            clicks,
            spend_micros,
            geography,
            device_type,
            placement,
            reached_queries,
        ))

    async def get_performance_aggregates(self, billing_id: str, start=None, end=None) -> dict:
        """Use complete calendar days. Join only one row per date from each source."""
        row = await pg_query_one(
            """
            WITH bounds AS (
                SELECT %s::text AS billing_id, COALESCE(%s::date, CURRENT_DATE - 7) AS lo,
                       COALESCE(%s::date, CURRENT_DATE - 1) AS hi
            ), delivery AS (
                SELECT metric_date::date AS day, SUM(reached_queries) AS reached,
                       SUM(impressions) AS imps
                FROM pretarg_daily JOIN bounds USING (billing_id)
                WHERE metric_date::date BETWEEN lo AND hi GROUP BY 1
            ), costs AS (
                SELECT metric_date::date AS day, SUM(spend_micros) AS micros
                FROM pretarg_geo_daily JOIN bounds USING (billing_id)
                WHERE metric_date::date BETWEEN lo AND hi GROUP BY 1
            ), raw AS (
                SELECT metric_date::date AS day, SUM(reached_queries) AS reached, SUM(impressions) AS imps,
                       SUM(clicks) AS clicks, SUM(spend_micros) AS micros
                FROM rtb_daily JOIN bounds USING (billing_id)
                WHERE metric_date::date BETWEEN lo AND hi
                  AND COALESCE(source_report, 'performance_detail') = 'performance_detail'
                GROUP BY 1
            )
            SELECT COUNT(*) AS days_tracked,
                   COALESCE(SUM(COALESCE(d.reached, r.reached)), 0)::bigint AS total_reached_queries,
                   COALESCE(SUM(COALESCE(d.imps, r.imps)), 0)::bigint AS total_impressions,
                   CASE WHEN COUNT(r.clicks) = COUNT(*) THEN SUM(r.clicks)::bigint END AS total_clicks,
                   CASE WHEN COUNT(COALESCE(c.micros, r.micros)) = COUNT(*)
                        THEN (SUM(COALESCE(c.micros, r.micros)) / 1000000.0)::float END AS total_spend_usd
            FROM delivery d FULL JOIN raw r USING (day) LEFT JOIN costs c USING (day)
            """,
            (billing_id, start, end),
        )
        return dict(row or {})

    async def get_creative_buyer_ids(
        self, creative_ids: list[str]
    ) -> list[dict[str, Any]]:
        """Get creative IDs and their buyer_ids for access validation."""
        if not creative_ids:
            return []
        return await pg_query(
            "SELECT id, buyer_id FROM creatives WHERE id = ANY(%s)",
            (creative_ids,),
        )
