"""Postgres repository for campaign queries (SQL only)."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from storage.postgres_database import pg_query, pg_query_one, pg_execute


class CampaignRepository:
    """SQL-only repository for campaign data access."""

    # Bound each membership query even when callers request more than one page.
    CREATIVE_SUMMARY_BATCH_SIZE = 100

    async def get_all_campaigns(self) -> list[dict[str, Any]]:
        """Get all campaigns ordered by updated_at."""
        return await pg_query(
            """
            SELECT c.id, c.name, c.created_at, c.updated_at
            FROM campaigns c
            ORDER BY c.updated_at DESC
            """
        )

    async def get_campaign_by_id(self, campaign_id: str) -> dict[str, Any] | None:
        """Get a single campaign by ID."""
        return await pg_query_one(
            "SELECT id, name, created_at, updated_at FROM campaigns WHERE id = %s",
            (campaign_id,),
        )

    async def get_creative_ids_for_campaign(self, campaign_id: str) -> list[str]:
        """Get creative IDs linked to a campaign."""
        rows = await pg_query(
            "SELECT creative_id FROM creative_campaigns WHERE campaign_id = %s",
            (campaign_id,),
        )
        return [r["creative_id"] for r in rows]

    async def get_campaign_metrics(
        self, creative_ids: list[str], days: int
    ) -> dict[str, Any]:
        """Get aggregated metrics for creatives in timeframe."""
        if not creative_ids:
            return {
                "total_spend": 0,
                "total_impressions": 0,
                "total_clicks": 0,
                "total_reached": 0,
            }

        row = await pg_query_one(
            """
            SELECT
                COALESCE(SUM(spend_micros), 0) as total_spend,
                COALESCE(SUM(impressions), 0) as total_impressions,
                COALESCE(SUM(clicks), 0) as total_clicks,
                COALESCE(SUM(reached_queries), 0) as total_reached
            FROM rtb_daily
            WHERE creative_id = ANY(%s)
              AND metric_date >= CURRENT_DATE - make_interval(days => %s)
            """,
            (creative_ids, days),
        )
        return row or {
            "total_spend": 0,
            "total_impressions": 0,
            "total_clicks": 0,
            "total_reached": 0,
        }

    async def get_broken_video_count(self, creative_ids: list[str]) -> int:
        """Count broken video creatives."""
        if not creative_ids:
            return 0
        row = await pg_query_one(
            """
            SELECT COUNT(*) as count
            FROM thumbnail_status ts
            JOIN creatives c ON ts.creative_id = c.id
            WHERE c.id = ANY(%s)
              AND ts.status = 'failed'
              AND c.format = 'VIDEO'
            """,
            (creative_ids,),
        )
        return row["count"] if row else 0

    async def get_zero_engagement_count(
        self, creative_ids: list[str], days: int
    ) -> int:
        """Count creatives with zero engagement."""
        if not creative_ids:
            return 0
        row = await pg_query_one(
            """
            SELECT COUNT(DISTINCT creative_id) as count
            FROM (
                SELECT creative_id,
                       SUM(impressions) as total_imps,
                       SUM(clicks) as total_clicks,
                       COUNT(DISTINCT metric_date) as days_active
                FROM rtb_daily
                WHERE creative_id = ANY(%s)
                  AND metric_date >= CURRENT_DATE - make_interval(days => %s)
                GROUP BY creative_id
                HAVING SUM(impressions) > 1000 AND SUM(clicks) = 0 AND COUNT(DISTINCT metric_date) >= 3
            ) sub
            """,
            (creative_ids, days),
        )
        return row["count"] if row else 0

    async def get_high_spend_low_perf_count(
        self, creative_ids: list[str], days: int
    ) -> int:
        """Count high spend low performance creatives."""
        if not creative_ids:
            return 0
        row = await pg_query_one(
            """
            SELECT COUNT(DISTINCT creative_id) as count
            FROM (
                SELECT creative_id,
                       SUM(spend_micros) as total_spend,
                       SUM(impressions) as total_imps,
                       SUM(clicks) as total_clicks
                FROM rtb_daily
                WHERE creative_id = ANY(%s)
                  AND metric_date >= CURRENT_DATE - make_interval(days => %s)
                GROUP BY creative_id
                HAVING SUM(spend_micros) > 10000000
                   AND SUM(impressions) > 0
                   AND (CAST(SUM(clicks) AS FLOAT) / SUM(impressions)) < 0.0001
            ) sub
            """,
            (creative_ids, days),
        )
        return row["count"] if row else 0

    async def get_disapproved_count(self, creative_ids: list[str]) -> int:
        """Count disapproved creatives."""
        if not creative_ids:
            return 0
        row = await pg_query_one(
            """
            SELECT COUNT(*) as count
            FROM creatives
            WHERE id = ANY(%s)
              AND approval_status = 'DISAPPROVED'
            """,
            (creative_ids,),
        )
        return row["count"] if row else 0

    async def get_unclustered_with_activity(self, days: int) -> list[str]:
        """Get unclustered creative IDs that have activity in timeframe."""
        rows = await pg_query(
            """
            SELECT DISTINCT p.creative_id
            FROM rtb_daily p
            LEFT JOIN creative_campaigns cc ON p.creative_id = cc.creative_id
            WHERE cc.creative_id IS NULL
              AND p.metric_date >= CURRENT_DATE - make_interval(days => %s)
              AND (p.impressions > 0 OR p.clicks > 0 OR p.spend_micros > 0)
            ORDER BY p.creative_id
            """,
            (days,),
        )
        return [row["creative_id"] for row in rows]

    # ==================== Campaign CRUD ====================

    async def create_campaign(
        self,
        name: str,
        seat_id: Optional[int] = None,
        description: Optional[str] = None,
        ai_generated: bool = True,
        ai_confidence: Optional[float] = None,
        clustering_method: Optional[str] = None,
    ) -> str:
        """Create a new AI campaign. Returns campaign ID."""
        campaign_id = str(uuid.uuid4())[:8]
        await pg_execute(
            """
            INSERT INTO ai_campaigns
            (id, seat_id, name, description, ai_generated, ai_confidence,
             clustering_method, status, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (campaign_id, seat_id, name, description, ai_generated, ai_confidence, clustering_method),
        )
        return campaign_id

    async def find_existing_campaign_for_creatives(
        self,
        creative_ids: list[str],
        buyer_id: Optional[str] = None,
    ) -> Optional[str]:
        """Find an active campaign that already owns the creatives' canonical destination.

        Auto-cluster suggestions are built from unassigned creatives only. Without this
        lookup, later uploads for the same app/domain create a second campaign row with
        the same display name instead of adding to the existing cluster.
        """
        if not creative_ids:
            return None

        row = await pg_query_one(
            """
            WITH incoming AS (
                SELECT
                    id,
                    buyer_id,
                    CASE
                        WHEN NULLIF(BTRIM(LOWER(app_id)), '') IS NOT NULL
                            THEN 'app:' || NULLIF(BTRIM(LOWER(app_id)), '')
                        WHEN NULLIF(BTRIM(LOWER(display_url)), '') IS NOT NULL
                            THEN 'display:' || NULLIF(BTRIM(LOWER(display_url)), '')
                        WHEN NULLIF(BTRIM(LOWER(final_url)), '') IS NOT NULL
                            THEN 'final:' || NULLIF(BTRIM(LOWER(final_url)), '')
                        WHEN NULLIF(BTRIM(LOWER(app_name)), '') IS NOT NULL
                            THEN 'name:' || NULLIF(BTRIM(LOWER(app_name)), '')
                        ELSE NULL
                    END AS cluster_identity
                FROM creatives
                WHERE id = ANY(%s)
                  AND (%s::text IS NULL OR buyer_id = %s)
            ),
            single_identity AS (
                SELECT
                    MIN(cluster_identity) AS cluster_identity,
                    MIN(buyer_id) AS buyer_id,
                    COUNT(*) AS total_count,
                    COUNT(cluster_identity) AS identified_count,
                    COUNT(DISTINCT buyer_id) AS buyer_count,
                    COUNT(DISTINCT cluster_identity) AS identity_count
                FROM incoming
            ),
            candidate_creatives AS (
                SELECT
                    ac.id AS campaign_id,
                    ac.created_at,
                    cc.creative_id,
                    c.buyer_id,
                    CASE
                        WHEN NULLIF(BTRIM(LOWER(c.app_id)), '') IS NOT NULL
                            THEN 'app:' || NULLIF(BTRIM(LOWER(c.app_id)), '')
                        WHEN NULLIF(BTRIM(LOWER(c.display_url)), '') IS NOT NULL
                            THEN 'display:' || NULLIF(BTRIM(LOWER(c.display_url)), '')
                        WHEN NULLIF(BTRIM(LOWER(c.final_url)), '') IS NOT NULL
                            THEN 'final:' || NULLIF(BTRIM(LOWER(c.final_url)), '')
                        WHEN NULLIF(BTRIM(LOWER(c.app_name)), '') IS NOT NULL
                            THEN 'name:' || NULLIF(BTRIM(LOWER(c.app_name)), '')
                        ELSE NULL
                    END AS cluster_identity
                FROM ai_campaigns ac
                JOIN creative_campaigns cc ON cc.campaign_id = ac.id
                JOIN creatives c ON c.id = cc.creative_id
                WHERE ac.status = 'active'
                  AND (%s::text IS NULL OR c.buyer_id = %s)
            )
            SELECT candidate_creatives.campaign_id
            FROM candidate_creatives
            JOIN single_identity
              ON single_identity.cluster_identity = candidate_creatives.cluster_identity
             AND single_identity.buyer_id = candidate_creatives.buyer_id
            WHERE single_identity.identity_count = 1
              AND single_identity.identified_count = single_identity.total_count
              AND single_identity.buyer_count = 1
            GROUP BY candidate_creatives.campaign_id, candidate_creatives.created_at
            ORDER BY COUNT(DISTINCT candidate_creatives.creative_id) DESC,
                     candidate_creatives.created_at ASC
            LIMIT 1
            """,
            (creative_ids, buyer_id, buyer_id, buyer_id, buyer_id),
        )
        return row["campaign_id"] if row else None

    async def get_campaign(self, campaign_id: str) -> Optional[dict[str, Any]]:
        """Get a campaign by ID with creative count."""
        return await pg_query_one(
            """
            SELECT c.*,
                   (SELECT COUNT(*) FROM creative_campaigns WHERE campaign_id = c.id) as computed_count
            FROM ai_campaigns c
            WHERE c.id = %s
            """,
            (campaign_id,),
        )

    async def list_campaigns(
        self,
        seat_id: Optional[int] = None,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        buyer_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """List campaigns with optional filtering."""
        conditions = []
        params: list[Any] = []

        if seat_id is not None:
            conditions.append("c.seat_id = %s")
            params.append(seat_id)
        if status:
            conditions.append("c.status = %s")
            params.append(status)
        if buyer_id:
            conditions.append(
                """
                EXISTS (
                    SELECT 1
                    FROM creative_campaigns cc
                    JOIN creatives cr ON cr.id = cc.creative_id
                    WHERE cc.campaign_id = c.id
                      AND cr.buyer_id = %s
                )
                """
            )
            params.append(buyer_id)

        where_clause = " AND ".join(conditions) if conditions else "TRUE"
        params.extend([limit, offset])

        return await pg_query(
            f"""
            SELECT c.*,
                   (SELECT COUNT(*) FROM creative_campaigns WHERE campaign_id = c.id) as computed_count
            FROM ai_campaigns c
            WHERE {where_clause}
            ORDER BY c.updated_at DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params),
        )

    async def update_campaign(
        self,
        campaign_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        status: Optional[str] = None,
    ) -> bool:
        """Update campaign details. Returns True if updated."""
        updates = ["updated_at = CURRENT_TIMESTAMP"]
        params: list[Any] = []

        if name is not None:
            updates.append("name = %s")
            params.append(name)
        if description is not None:
            updates.append("description = %s")
            params.append(description)
        if status is not None:
            updates.append("status = %s")
            params.append(status)

        params.append(campaign_id)

        rowcount = await pg_execute(
            f"UPDATE ai_campaigns SET {', '.join(updates)} WHERE id = %s",
            tuple(params),
        )
        return rowcount > 0

    async def delete_campaign(self, campaign_id: str) -> bool:
        """Delete a campaign and its assignments. Returns True if deleted."""
        # Delete mappings first
        await pg_execute(
            "DELETE FROM creative_campaigns WHERE campaign_id = %s",
            (campaign_id,),
        )
        # Delete campaign
        rowcount = await pg_execute(
            "DELETE FROM ai_campaigns WHERE id = %s",
            (campaign_id,),
        )
        return rowcount > 0

    # ==================== Creative Assignment ====================

    async def assign_creative_to_campaign(
        self,
        creative_id: str,
        campaign_id: str,
        assigned_by: str = "ai",
        manually_assigned: bool = False,
    ) -> bool:
        """Assign a creative to a campaign. If already assigned, it will be moved."""
        rowcount = await pg_execute(
            """
            INSERT INTO creative_campaigns
            (creative_id, campaign_id, manually_assigned, assigned_at, assigned_by)
            VALUES (%s, %s, %s, CURRENT_TIMESTAMP, %s)
            ON CONFLICT (creative_id) DO UPDATE SET
                campaign_id = EXCLUDED.campaign_id,
                manually_assigned = EXCLUDED.manually_assigned,
                assigned_at = EXCLUDED.assigned_at,
                assigned_by = EXCLUDED.assigned_by
            """,
            (creative_id, campaign_id, manually_assigned, assigned_by),
        )
        return rowcount > 0

    async def assign_creatives_batch(
        self,
        creative_ids: list[str],
        campaign_id: str,
        assigned_by: str = "ai",
        manually_assigned: bool = False,
    ) -> int:
        """Batch assign multiple creatives to a campaign. Returns count."""
        unique_ids = list(dict.fromkeys(cid for cid in creative_ids if cid))
        if not unique_ids:
            return 0

        rowcount = await pg_execute(
            """
            WITH incoming AS (
                SELECT DISTINCT creative_id
                FROM unnest(%s::text[]) AS ids(creative_id)
                WHERE creative_id IS NOT NULL AND creative_id <> ''
            )
            INSERT INTO creative_campaigns
            (creative_id, campaign_id, manually_assigned, assigned_at, assigned_by)
            SELECT creative_id, %s, %s, CURRENT_TIMESTAMP, %s
            FROM incoming
            ON CONFLICT (creative_id) DO UPDATE SET
                campaign_id = EXCLUDED.campaign_id,
                manually_assigned = EXCLUDED.manually_assigned,
                assigned_at = EXCLUDED.assigned_at,
                assigned_by = EXCLUDED.assigned_by
            """,
            (unique_ids, campaign_id, manually_assigned, assigned_by),
        )
        return rowcount if rowcount >= 0 else len(unique_ids)

    async def remove_creative_from_campaign(self, creative_id: str) -> bool:
        """Remove a creative from its campaign. Returns True if removed."""
        rowcount = await pg_execute(
            "DELETE FROM creative_campaigns WHERE creative_id = %s",
            (creative_id,),
        )
        return rowcount > 0

    async def get_campaign_creatives(
        self, campaign_id: str, buyer_id: Optional[str] = None
    ) -> list[str]:
        """Get all creative IDs in a campaign."""
        if buyer_id:
            rows = await pg_query(
                """
                SELECT cc.creative_id
                FROM creative_campaigns cc
                JOIN creatives c ON c.id = cc.creative_id
                WHERE cc.campaign_id = %s
                  AND c.buyer_id = %s
                """,
                (campaign_id, buyer_id),
            )
            return [row["creative_id"] for row in rows]

        rows = await pg_query(
            "SELECT creative_id FROM creative_campaigns WHERE campaign_id = %s",
            (campaign_id,),
        )
        return [row["creative_id"] for row in rows]

    async def get_campaign_buyer_ids(self, campaign_id: str) -> list[str]:
        """Get the distinct buyer IDs owning creatives in a campaign.

        Campaign ownership is derived from its creatives rather than stored on
        the campaign, matching how list_campaigns filters by buyer_id.
        """
        rows = await pg_query(
            """
            SELECT DISTINCT cr.buyer_id
            FROM creative_campaigns cc
            JOIN creatives cr ON cr.id = cc.creative_id
            WHERE cc.campaign_id = %s
              AND cr.buyer_id IS NOT NULL
            """,
            (campaign_id,),
        )
        return [row["buyer_id"] for row in rows]

    async def get_campaign_creative_summaries(
        self, campaign_ids: list[str], buyer_id: Optional[str] = None
    ) -> dict[str, dict[str, Any]]:
        """Read membership and disapproval flags for only the requested campaigns.

        A left join retains orphan assignments for unscoped callers, matching
        get_campaign_creatives. Buyer-scoped callers still require an owned
        creative. Empty/missing campaigns keep an empty summary. Creative ID
        order, as in the single-campaign query, is unspecified.
        """
        unique_ids = list(dict.fromkeys(campaign_ids))
        summaries: dict[str, dict[str, Any]] = {
            campaign_id: {"creative_ids": [], "disapproved_count": 0}
            for campaign_id in unique_ids
        }
        for start in range(0, len(unique_ids), self.CREATIVE_SUMMARY_BATCH_SIZE):
            batch = unique_ids[start : start + self.CREATIVE_SUMMARY_BATCH_SIZE]
            buyer_clause = "AND c.buyer_id = %s" if buyer_id else ""
            params: tuple = (batch, buyer_id) if buyer_id else (batch,)
            rows = await pg_query(
                f"""
                SELECT cc.campaign_id, array_agg(cc.creative_id) AS creative_ids,
                       COUNT(*) FILTER (
                           WHERE c.approval_status = 'DISAPPROVED'
                              OR c.disapproval_reasons IS NOT NULL
                              OR c.serving_restrictions IS NOT NULL
                       ) AS disapproved_count
                FROM creative_campaigns cc
                LEFT JOIN creatives c ON c.id = cc.creative_id
                WHERE cc.campaign_id = ANY(%s)
                  {buyer_clause}
                GROUP BY cc.campaign_id
                """,
                params,
            )
            for row in rows:
                summaries[row["campaign_id"]] = {
                    "creative_ids": row["creative_ids"],
                    "disapproved_count": row["disapproved_count"],
                }
        return summaries

    # ==================== Performance ====================

    async def get_campaign_country_breakdown(
        self, campaign_id: str, days: int = 7, buyer_id: Optional[str] = None
    ) -> dict[str, dict[str, Any]]:
        """Get country breakdown for a campaign's creatives."""
        buyer_join = ""
        buyer_clause = ""
        params: list[Any] = [campaign_id, days]
        if buyer_id:
            buyer_join = "JOIN creatives c ON c.id = cc.creative_id"
            buyer_clause = "AND c.buyer_id = %s"
            params.append(buyer_id)

        rows = await pg_query(
            f"""
            SELECT pm.creative_id, pm.geography,
                   SUM(pm.spend_micros) as spend_micros,
                   SUM(pm.impressions) as impressions
            FROM creative_campaigns cc
            {buyer_join}
            JOIN performance_metrics pm ON cc.creative_id = pm.creative_id
            WHERE cc.campaign_id = %s
              AND pm.geography IS NOT NULL
              AND pm.metric_date >= CURRENT_DATE - make_interval(days => %s)
              {buyer_clause}
            GROUP BY pm.creative_id, pm.geography
            """,
            tuple(params),
        )

        breakdown: dict[str, dict[str, Any]] = {}
        for row in rows:
            country = row["geography"]
            if country not in breakdown:
                breakdown[country] = {"creative_ids": [], "spend_micros": 0, "impressions": 0}
            breakdown[country]["creative_ids"].append(row["creative_id"])
            breakdown[country]["spend_micros"] += row["spend_micros"] or 0
            breakdown[country]["impressions"] += row["impressions"] or 0

        # De-duplicate creative_ids
        for country in breakdown:
            breakdown[country]["creative_ids"] = list(set(breakdown[country]["creative_ids"]))

        return breakdown

    async def get_campaign_performance(
        self, campaign_id: str, days: int = 7, buyer_id: Optional[str] = None
    ) -> dict[str, Any]:
        """Get aggregated performance for a campaign.

        Use the live creative fact tables instead of campaign_daily_summary.
        campaign_daily_summary is a derived cache and can be stale when cluster
        membership changes; the cluster page needs the current spend for sorting.
        """
        buyer_join = ""
        buyer_clause = ""
        params: list[Any] = [campaign_id]
        if buyer_id:
            buyer_join = "JOIN creatives c ON c.id = cc.creative_id"
            buyer_clause = "AND c.buyer_id = %s"
            params.append(buyer_id)
        params.extend([days, days, days])

        row = await pg_query_one(
            f"""
            WITH campaign_creatives AS (
                SELECT cc.creative_id
                FROM creative_campaigns cc
                {buyer_join}
                WHERE cc.campaign_id = %s
                  {buyer_clause}
            ),
            rtb_by_creative AS (
                SELECT rd.creative_id,
                       COALESCE(SUM(rd.impressions), 0)::bigint AS impressions,
                       COALESCE(SUM(rd.clicks), 0)::bigint AS clicks,
                       COALESCE(SUM(rd.spend_micros), 0)::bigint AS spend_micros,
                       COALESCE(SUM(rd.reached_queries), 0)::bigint AS queries
                FROM rtb_daily rd
                JOIN campaign_creatives cc ON cc.creative_id = rd.creative_id
                WHERE rd.metric_date >= CURRENT_DATE - make_interval(days => %s)
                GROUP BY rd.creative_id
            ),
            config_by_creative AS (
                SELECT cd.creative_id,
                       COALESCE(SUM(cd.impressions), 0)::bigint AS impressions,
                       0::bigint AS clicks,
                       COALESCE(SUM(cd.spend_micros), 0)::bigint AS spend_micros,
                       COALESCE(SUM(cd.reached_queries), 0)::bigint AS queries
                FROM config_creative_daily cd
                JOIN campaign_creatives cc ON cc.creative_id = cd.creative_id
                WHERE cd.metric_date >= CURRENT_DATE - make_interval(days => %s)
                  AND NOT EXISTS (
                      SELECT 1
                      FROM rtb_by_creative rtb
                      WHERE rtb.creative_id = cd.creative_id
                  )
                GROUP BY cd.creative_id
            ),
            performance_by_creative AS (
                SELECT pm.creative_id,
                       COALESCE(SUM(pm.impressions), 0)::bigint AS impressions,
                       COALESCE(SUM(pm.clicks), 0)::bigint AS clicks,
                       COALESCE(SUM(pm.spend_micros), 0)::bigint AS spend_micros,
                       COALESCE(SUM(pm.reached_queries), 0)::bigint AS queries
                FROM performance_metrics pm
                JOIN campaign_creatives cc ON cc.creative_id = pm.creative_id
                WHERE pm.metric_date >= CURRENT_DATE - make_interval(days => %s)
                  AND NOT EXISTS (
                      SELECT 1
                      FROM rtb_by_creative rtb
                      WHERE rtb.creative_id = pm.creative_id
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM config_by_creative cfg
                      WHERE cfg.creative_id = pm.creative_id
                  )
                GROUP BY pm.creative_id
            ),
            combined AS (
                SELECT * FROM rtb_by_creative
                UNION ALL
                SELECT * FROM config_by_creative
                UNION ALL
                SELECT * FROM performance_by_creative
            )
            SELECT
                COALESCE(SUM(impressions), 0)::bigint AS impressions,
                COALESCE(SUM(clicks), 0)::bigint AS clicks,
                COALESCE(SUM(spend_micros), 0)::bigint AS spend_micros,
                COALESCE(SUM(queries), 0)::bigint AS queries
            FROM combined
            """,
            tuple(params),
        )

        impressions = int(row["impressions"] or 0) if row else 0
        clicks = int(row["clicks"] or 0) if row else 0
        spend_micros = int(row["spend_micros"] or 0) if row else 0
        queries = int(row["queries"] or 0) if row else 0

        return {
            "impressions": impressions,
            "clicks": clicks,
            "spend": spend_micros / 1_000_000.0,
            "spend_micros": spend_micros,
            "queries": queries,
            "win_rate": (impressions / queries * 100) if queries > 0 else None,
            "ctr": (clicks / impressions * 100) if impressions > 0 else None,
            "cpm": ((spend_micros / 1_000_000.0) / impressions * 1000)
            if impressions > 0
            else None,
        }

    async def get_campaign_daily_trend(self, campaign_id: str, days: int = 30) -> list[dict[str, Any]]:
        """Get daily performance trend for a campaign."""
        rows = await pg_query(
            """
            SELECT date, total_impressions, total_clicks, total_spend,
                   avg_win_rate, avg_ctr, avg_cpm, unique_geos
            FROM campaign_daily_summary
            WHERE campaign_id = %s
              AND date >= CURRENT_DATE - make_interval(days => %s)
            ORDER BY date DESC
            """,
            (campaign_id, days),
        )
        return [dict(row) for row in rows]

    async def update_campaign_summary(self, campaign_id: str, date: str) -> None:
        """Recalculate and store campaign daily summary from performance_metrics."""
        row = await pg_query_one(
            """
            SELECT
                COUNT(DISTINCT pm.creative_id) as total_creatives,
                COUNT(DISTINCT CASE WHEN pm.impressions > 0 THEN pm.creative_id END) as active_creatives,
                COALESCE(SUM(pm.reached_queries), 0) as total_queries,
                COALESCE(SUM(pm.impressions), 0) as total_impressions,
                COALESCE(SUM(pm.clicks), 0) as total_clicks,
                COALESCE(SUM(pm.spend_micros), 0) / 1000000.0 as total_spend,
                COUNT(DISTINCT pm.geography) as unique_geos
            FROM performance_metrics pm
            JOIN creative_campaigns cc ON pm.creative_id = cc.creative_id
            WHERE cc.campaign_id = %s AND pm.metric_date = %s
            """,
            (campaign_id, date),
        )

        if row:
            total_impressions = row["total_impressions"] or 0
            total_clicks = row["total_clicks"] or 0
            total_queries = row["total_queries"] or 0

            avg_ctr = (total_clicks / total_impressions * 100) if total_impressions > 0 else None
            avg_win_rate = (total_impressions / total_queries * 100) if total_queries > 0 else None
            avg_cpm = (row["total_spend"] / total_impressions * 1000) if total_impressions > 0 else None

            await pg_execute(
                """
                INSERT INTO campaign_daily_summary
                (campaign_id, date, total_creatives, active_creatives,
                 total_queries, total_impressions, total_clicks, total_spend,
                 avg_win_rate, avg_ctr, avg_cpm, unique_geos)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (campaign_id, date) DO UPDATE SET
                    total_creatives = EXCLUDED.total_creatives,
                    active_creatives = EXCLUDED.active_creatives,
                    total_queries = EXCLUDED.total_queries,
                    total_impressions = EXCLUDED.total_impressions,
                    total_clicks = EXCLUDED.total_clicks,
                    total_spend = EXCLUDED.total_spend,
                    avg_win_rate = EXCLUDED.avg_win_rate,
                    avg_ctr = EXCLUDED.avg_ctr,
                    avg_cpm = EXCLUDED.avg_cpm,
                    unique_geos = EXCLUDED.unique_geos
                """,
                (
                    campaign_id,
                    date,
                    row["total_creatives"] or 0,
                    row["active_creatives"] or 0,
                    total_queries,
                    total_impressions,
                    total_clicks,
                    row["total_spend"] or 0,
                    avg_win_rate,
                    avg_ctr,
                    avg_cpm,
                    row["unique_geos"] or 0,
                ),
            )

    async def count_disapproved_in_list(self, creative_ids: list[str]) -> int:
        """Count creatives in list that are disapproved or have restrictions."""
        if not creative_ids:
            return 0
        row = await pg_query_one(
            """
            SELECT COUNT(*) as count
            FROM creatives
            WHERE id = ANY(%s)
              AND (approval_status = 'DISAPPROVED'
                   OR disapproval_reasons IS NOT NULL
                   OR serving_restrictions IS NOT NULL)
            """,
            (creative_ids,),
        )
        return row["count"] if row else 0

    async def get_distinct_metric_dates(self, limit: int = 30) -> list[str]:
        """Get distinct metric dates for summary refresh."""
        rows = await pg_query(
            """
            SELECT DISTINCT metric_date FROM performance_metrics
            ORDER BY metric_date DESC LIMIT %s
            """,
            (limit,),
        )
        return [str(row["metric_date"]) for row in rows]

    # ==================== Unclustered Creatives ====================

    async def get_unclustered_creatives(
        self, buyer_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        """Get unclustered creatives with app/URL info for auto-clustering."""
        if buyer_id:
            return await pg_query(
                """
                SELECT c.id as creative_id, c.final_url, c.buyer_id,
                       c.app_id, c.app_name, c.app_store, c.advertiser_name
                FROM creatives c
                LEFT JOIN creative_campaigns cc ON c.id = cc.creative_id
                WHERE cc.creative_id IS NULL
                  AND c.buyer_id = %s
                ORDER BY c.id
                """,
                (buyer_id,),
            )
        return await pg_query(
            """
            SELECT c.id as creative_id, c.final_url, c.buyer_id,
                   c.app_id, c.app_name, c.app_store, c.advertiser_name
            FROM creatives c
            LEFT JOIN creative_campaigns cc ON c.id = cc.creative_id
            WHERE cc.creative_id IS NULL
            ORDER BY c.id
            """
        )

    async def get_unclustered_creative_ids(
        self, buyer_id: Optional[str] = None
    ) -> list[str]:
        """Get IDs of unclustered creatives."""
        if buyer_id:
            rows = await pg_query(
                """
                SELECT c.id as creative_id
                FROM creatives c
                LEFT JOIN creative_campaigns cc ON c.id = cc.creative_id
                WHERE cc.creative_id IS NULL
                  AND c.buyer_id = %s
                ORDER BY c.id
                """,
                (buyer_id,),
            )
        else:
            rows = await pg_query(
                """
                SELECT c.id as creative_id
                FROM creatives c
                LEFT JOIN creative_campaigns cc ON c.id = cc.creative_id
                WHERE cc.creative_id IS NULL
                ORDER BY c.id
                """
            )
        return [str(row["creative_id"]) for row in rows]

    async def get_creative_countries(
        self, creative_ids: list[str], days: int = 30
    ) -> dict[str, str]:
        """Get primary country (by spend) for each creative."""
        if not creative_ids:
            return {}

        rows = await pg_query(
            """
            WITH ranked AS (
                SELECT creative_id, geography,
                       SUM(spend_micros) as total_spend,
                       ROW_NUMBER() OVER (
                           PARTITION BY creative_id
                           ORDER BY SUM(spend_micros) DESC
                       ) as rn
                FROM performance_metrics
                WHERE creative_id = ANY(%s)
                  AND geography IS NOT NULL
                  AND metric_date >= CURRENT_DATE - make_interval(days => %s)
                GROUP BY creative_id, geography
            )
            SELECT creative_id, geography
            FROM ranked
            WHERE rn = 1
            """,
            (creative_ids, days),
        )

        return {row["creative_id"]: row["geography"] for row in rows}
