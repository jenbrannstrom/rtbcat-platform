"""Postgres repository for RTB bidstream analytics (SQL only).

Handles all SQL queries for:
- RTB funnel summary
- Publisher breakdown
- Geo breakdown
- Config performance
- Config breakdown (size/geo/publisher/creative)
- App drilldown
"""

from __future__ import annotations

from typing import Any, Optional

from storage.postgres_database import pg_query, pg_query_one


class RtbBidstreamRepository:
    """SQL-only repository for RTB bidstream analytics tables."""

    # =========================================================================
    # Precompute Status
    # =========================================================================

    async def table_exists(self, table_name: str) -> bool:
        """Check if a table exists in the database."""
        row = await pg_query_one(
            """
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_name = %s
            ) as exists
            """,
            (table_name,),
        )
        return row["exists"] if row else False

    async def get_precompute_row_count(
        self,
        table_name: str,
        days: int,
        filters: Optional[list[str]] = None,
        params: Optional[list] = None,
    ) -> int:
        """Get row count for a precompute table within date range."""
        where_clauses = ["metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE"]
        query_params: list = [days]

        if filters:
            where_clauses.extend(filters)
            if params:
                query_params.extend(params)

        row = await pg_query_one(
            f"""
            SELECT COUNT(*) as cnt
            FROM {table_name}
            WHERE {" AND ".join(where_clauses)}
            """,
            tuple(query_params),
        )
        return row["cnt"] or 0 if row else 0

    # =========================================================================
    # RTB Funnel Summary
    # =========================================================================

    async def get_funnel_summary(
        self,
        days: int,
        buyer_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Get aggregated funnel metrics from rtb_funnel_daily."""
        where = ["metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE"]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        return await pg_query_one(
            f"""
            SELECT
                SUM(reached_queries) as total_reached,
                SUM(impressions) as total_impressions,
                SUM(bids) as total_bids,
                SUM(successful_responses) as total_successful_responses,
                SUM(bid_requests) as total_bid_requests
            FROM rtb_funnel_daily
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )

    # =========================================================================
    # Publisher Breakdown
    # =========================================================================

    async def get_publisher_breakdown(
        self,
        days: int,
        buyer_id: Optional[str] = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Get publisher breakdown from rtb_publisher_daily."""
        where = [
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "publisher_id != ''",
        ]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        params.append(limit)
        if offset:
            params.append(offset)

        return await pg_query(
            f"""
            SELECT
                publisher_id,
                MAX(publisher_name) AS publisher_name,
                COUNT(DISTINCT metric_date) AS days_with_data,
                CASE WHEN COUNT(bids_in_auction) = COUNT(*) THEN SUM(bids_in_auction) END AS bids_in_auction,
                SUM(reached_queries) as reached,
                SUM(impressions) as impressions,
                SUM(bids) as total_bids,
                SUM(auctions_won) as auctions_won,
                SUM(
                    COALESCE(
                        NULLIF(
                            to_jsonb(rtb_publisher_daily)->>'spend_micros',
                            ''
                        )::bigint,
                        0
                    )
                ) as spend_micros,
                SUM(successful_responses) as successful_responses,
                SUM(bid_requests) as bid_requests
            FROM rtb_publisher_daily
            WHERE {" AND ".join(where)}
            GROUP BY publisher_id
            ORDER BY SUM(reached_queries) DESC, publisher_id
            LIMIT %s {"OFFSET %s" if offset else ""}
            """,
            tuple(params),
        )

    async def get_publisher_coverage(self, days: int, buyer_id: Optional[str], billing_id: Optional[str] = None):
        """Use the same calendar window as the publisher list, independent of pagination."""
        if not await self.table_exists("config_publisher_coverage_daily"):
            return None
        scope = " AND buyer_account_id = %s" if buyer_id else ""
        params = [days, buyer_id] if buyer_id else [days]
        if billing_id:
            scope += " AND billing_id = %s"
            params.append(billing_id)
        return await pg_query_one(
            f"""
            SELECT SUM(total) AS total, SUM(attributed) AS attributed,
                   COUNT(DISTINCT metric_date) AS days_with_data
            FROM config_publisher_coverage_daily
            WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE{scope}
            """, tuple(params),
        )

    async def get_publisher_count(
        self,
        days: int,
        buyer_id: Optional[str] = None,
    ) -> int:
        """Get distinct publisher count."""
        where = [
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "publisher_id != ''",
        ]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        row = await pg_query_one(
            f"""
            SELECT COUNT(DISTINCT publisher_id) as cnt
            FROM rtb_publisher_daily
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )
        return row["cnt"] or 0 if row else 0

    # =========================================================================
    # Geo Breakdown
    # =========================================================================

    async def get_geo_breakdown(
        self,
        days: int,
        buyer_id: Optional[str] = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Get geo breakdown from rtb_geo_daily."""
        where = [
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "country != ''",
        ]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        params.append(limit)
        if offset:
            params.append(offset)

        return await pg_query(
            f"""
            SELECT
                country,
                COUNT(DISTINCT metric_date) AS days_with_data,
                CASE WHEN COUNT(bids_in_auction) = COUNT(*) THEN SUM(bids_in_auction) END AS bids_in_auction,
                SUM(reached_queries) as reached,
                SUM(impressions) as impressions,
                SUM(bids) as total_bids,
                SUM(auctions_won) as auctions_won,
                SUM(successful_responses) as successful_responses,
                SUM(bid_requests) as bid_requests
            FROM rtb_geo_daily
            WHERE {" AND ".join(where)}
            GROUP BY country
            ORDER BY SUM(reached_queries) DESC, country
            LIMIT %s {"OFFSET %s" if offset else ""}
            """,
            tuple(params),
        )

    async def get_country_count(
        self,
        days: int,
        buyer_id: Optional[str] = None,
    ) -> int:
        """Get distinct country count."""
        where = [
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "country != ''",
        ]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        row = await pg_query_one(
            f"""
            SELECT COUNT(DISTINCT country) as cnt
            FROM rtb_geo_daily
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )
        return row["cnt"] or 0 if row else 0

    # =========================================================================
    # Creative Win Performance
    # =========================================================================

    async def get_creative_win_breakdown(
        self,
        days: int,
        buyer_id: Optional[str] = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Get creative win-rate breakdown from rtb_app_creative_daily."""
        where = [
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "creative_id != ''",
        ]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        params.append(limit)

        return await pg_query(
            f"""
            SELECT
                creative_id,
                SUM(reached_queries) as reached,
                SUM(impressions) as impressions
            FROM rtb_app_creative_daily
            WHERE {" AND ".join(where)}
            GROUP BY creative_id
            ORDER BY SUM(reached_queries) DESC
            LIMIT %s
            """,
            tuple(params),
        )

    async def get_creative_count(
        self,
        days: int,
        buyer_id: Optional[str] = None,
    ) -> int:
        """Get distinct creative count from rtb_app_creative_daily."""
        where = [
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "creative_id != ''",
        ]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        row = await pg_query_one(
            f"""
            SELECT COUNT(DISTINCT creative_id) as cnt
            FROM rtb_app_creative_daily
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )
        return row["cnt"] or 0 if row else 0

    async def get_creative_bid_totals(
        self,
        creative_ids: list[str],
        days: int,
        buyer_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Get total bids by creative from rtb_bid_filtering."""
        if not creative_ids:
            return []

        where = [
            "creative_id = ANY(%s)",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "creative_id IS NOT NULL",
            "creative_id != ''",
        ]
        params: list = [creative_ids, days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        return await pg_query(
            f"""
            SELECT
                creative_id,
                SUM(bids) as total_bids
            FROM rtb_bid_filtering
            WHERE {" AND ".join(where)}
            GROUP BY creative_id
            """,
            tuple(params),
        )

    # =========================================================================
    # Config Performance (by billing_id)
    # =========================================================================

    async def get_config_size_data(
        self,
        days: int,
        buyer_id: Optional[str] = None,
        valid_billing_ids: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        """Get config performance by billing_id and size from pretarg_size_daily."""
        where = ["metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE"]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        if valid_billing_ids:
            where.append("billing_id = ANY(%s)")
            params.append(valid_billing_ids)
        else:
            where.append("billing_id IS NOT NULL")
            where.append("BTRIM(billing_id) <> ''")

        return await pg_query(
            f"""
            SELECT
                billing_id,
                creative_size,
                SUM(reached_queries) as total_reached,
                SUM(impressions) as total_impressions
            FROM pretarg_size_daily
            WHERE {" AND ".join(where)}
            GROUP BY billing_id, creative_size
            ORDER BY SUM(reached_queries) DESC
            """,
            tuple(params),
        )

    async def get_config_geo_data(
        self,
        days: int,
        buyer_id: Optional[str] = None,
        valid_billing_ids: Optional[list[str]] = None,
    ) -> list[dict[str, Any]]:
        """Get config geo data for country lists from canonical facts."""
        if not await self.table_exists("fact_delivery_daily"):
            return []

        where = ["metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE"]
        params: list = [days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)

        if valid_billing_ids:
            where.append("billing_id = ANY(%s)")
            params.append(valid_billing_ids)
        else:
            where.append("billing_id IS NOT NULL")
            where.append("BTRIM(billing_id) <> ''")
        where.append("country != ''")
        where.append("data_scope = 'billing'")

        return await pg_query(
            f"""
            SELECT billing_id, country
            FROM fact_delivery_daily
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )

    # =========================================================================
    # Config Breakdown (by type: size/geo/publisher/creative)
    # =========================================================================

    @staticmethod
    def _build_breakdown_order_by(
        sort_by: str,
        sort_dir: str,
        *,
        name_expr: str,
        reached_expr: str = "COALESCE(SUM(reached_queries), 0)",
        impressions_expr: str = "COALESCE(SUM(impressions), 0)",
        spend_expr: str = "COALESCE(SUM(spend_micros), 0)",
    ) -> str:
        """Build a safe SQL ORDER BY clause for config breakdown queries."""
        direction = "ASC" if sort_dir == "asc" else "DESC"
        if sort_by == "spend":
            return f"{spend_expr} {direction}, {reached_expr} DESC, {name_expr} ASC"
        if sort_by == "impressions":
            return f"{impressions_expr} {direction}, {reached_expr} DESC, {name_expr} ASC"
        if sort_by == "win_rate":
            win_rate_expr = (
                f"CASE WHEN {reached_expr} > 0 "
                f"THEN ({impressions_expr}::double precision / {reached_expr}) "
                f"ELSE 0 END"
            )
            return f"{win_rate_expr} {direction}, {reached_expr} DESC, {name_expr} ASC"
        if sort_by == "wasted_qps":
            return f"GREATEST({reached_expr} - {impressions_expr}, 0) {direction}, {reached_expr} DESC, {name_expr} ASC"
        if sort_by == "name":
            return f"{name_expr} {direction}, {reached_expr} DESC"
        return f"{reached_expr} {direction}, {spend_expr} DESC, {name_expr} ASC"

    async def get_config_breakdown_geo(
        self,
        billing_id: str,
        days: int,
        buyer_account_id: Optional[str] = None,
        limit: int = 50,
        sort_by: str = "reached",
        sort_dir: str = "desc",
    ) -> list[dict[str, Any]]:
        """Get geo breakdown for a config with precompute fallback."""
        order_by = self._build_breakdown_order_by(
            sort_by, sort_dir, name_expr="country"
        )

        if await self.table_exists("fact_delivery_daily"):
            primary_where = [
                "billing_id = %s",
                "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
                "country != ''",
                "data_scope = 'billing'",
            ]
            primary_params: list = [billing_id, days]
            if buyer_account_id:
                primary_where.append("buyer_account_id = %s")
                primary_params.append(buyer_account_id)
            primary_params.append(limit)

            rows = await pg_query(
                f"""
                SELECT
                    country as name,
                    COALESCE(SUM(reached_queries), 0) as total_reached,
                    COALESCE(SUM(impressions), 0) as total_impressions,
                    COALESCE(SUM(spend_micros), 0) as total_spend_micros,
                    'billing' as data_scope,
                    source_used as data_source
                FROM fact_delivery_daily
                WHERE {" AND ".join(primary_where)}
                GROUP BY country, source_used
                ORDER BY {order_by}
                LIMIT %s
                """,
                tuple(primary_params),
            )
            if rows:
                return rows

        fallback_table = None
        for candidate in ("pretarg_geo_daily", "config_geo_daily"):
            if await self.table_exists(candidate):
                fallback_table = candidate
                break
        if not fallback_table:
            return []

        fallback_where = [
            "billing_id = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "country IS NOT NULL",
            "country != ''",
        ]
        fallback_params: list = [billing_id, days]
        if buyer_account_id:
            fallback_where.append("buyer_account_id = %s")
            fallback_params.append(buyer_account_id)
        fallback_params.append(limit)

        return await pg_query(
            f"""
            SELECT
                country as name,
                COALESCE(SUM(reached_queries), 0) as total_reached,
                COALESCE(SUM(impressions), 0) as total_impressions,
                COALESCE(SUM(spend_micros), 0) as total_spend_micros,
                'billing' as data_scope,
                'precompute' as data_source
            FROM {fallback_table}
            WHERE {" AND ".join(fallback_where)}
            GROUP BY country
            ORDER BY {order_by}
            LIMIT %s
            """,
            tuple(fallback_params),
        )

    async def get_config_breakdown_publisher(
        self,
        billing_id: str,
        days: int,
        buyer_account_id: Optional[str] = None,
        limit: int = 50,
        sort_by: str = "reached",
        sort_dir: str = "desc",
    ) -> list[dict[str, Any]]:
        """Get publisher breakdown for a config with precompute fallback."""
        order_by = self._build_breakdown_order_by(
            sort_by,
            sort_dir,
            name_expr="COALESCE(NULLIF(MAX(publisher_name), ''), publisher_id)",
        )

        if await self.table_exists("fact_delivery_daily"):
            primary_where = [
                "billing_id = %s",
                "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
                "publisher_id != ''",
                "data_scope = 'billing'",
            ]
            primary_params: list = [billing_id, days]
            if buyer_account_id:
                primary_where.append("buyer_account_id = %s")
                primary_params.append(buyer_account_id)
            primary_params.append(limit)

            rows = await pg_query(
                f"""
                SELECT
                    publisher_id as target_value,
                    COALESCE(NULLIF(MAX(publisher_name), ''), publisher_id) as name,
                    COALESCE(SUM(reached_queries), 0) as total_reached,
                    COALESCE(SUM(impressions), 0) as total_impressions,
                    COALESCE(SUM(spend_micros), 0) as total_spend_micros,
                    'billing' as data_scope,
                    source_used as data_source
                FROM fact_delivery_daily
                WHERE {" AND ".join(primary_where)}
                GROUP BY publisher_id, source_used
                ORDER BY {order_by}
                LIMIT %s
                """,
                tuple(primary_params),
            )
            if rows:
                return rows

        fallback_table = None
        for candidate in ("pretarg_publisher_daily", "config_publisher_daily"):
            if await self.table_exists(candidate):
                fallback_table = candidate
                break
        if not fallback_table:
            return []

        fallback_where = [
            "billing_id = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "publisher_id IS NOT NULL",
            "publisher_id != ''",
        ]
        fallback_params: list = [billing_id, days]
        if buyer_account_id:
            fallback_where.append("buyer_account_id = %s")
            fallback_params.append(buyer_account_id)
        fallback_params.append(limit)

        return await pg_query(
            f"""
            SELECT
                publisher_id as target_value,
                COALESCE(NULLIF(MAX(publisher_name), ''), publisher_id) as name,
                COALESCE(SUM(reached_queries), 0) as total_reached,
                COALESCE(SUM(impressions), 0) as total_impressions,
                COALESCE(SUM(spend_micros), 0) as total_spend_micros,
                'billing' as data_scope,
                'precompute' as data_source
            FROM {fallback_table}
            WHERE {" AND ".join(fallback_where)}
            GROUP BY publisher_id
            ORDER BY {order_by}
            LIMIT %s
            """,
            tuple(fallback_params),
        )

    async def get_config_total_reached(
        self,
        billing_id: str,
        days: int,
        buyer_account_id: Optional[str] = None,
    ) -> int:
        """Get total reached queries for a config from home_config_daily / pretarg_daily."""
        source_table = None
        for candidate in ("home_config_daily", "pretarg_daily"):
            if await self.table_exists(candidate):
                source_table = candidate
                break
        if not source_table:
            return 0

        where = [
            "billing_id = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list[Any] = [billing_id, days]
        if buyer_account_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_account_id)

        row = await pg_query_one(
            f"""
            SELECT COALESCE(SUM(reached_queries), 0) AS total_reached
            FROM {source_table}
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )
        return int((row or {}).get("total_reached") or 0)

    async def get_config_publisher_attributed_reached(
        self,
        billing_id: str,
        days: int,
        buyer_account_id: Optional[str] = None,
    ) -> int:
        """Get total publisher-attributed reached queries across ALL publisher rows for a config."""
        if await self.table_exists("fact_delivery_daily"):
            primary_where = [
                "billing_id = %s",
                "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
                "publisher_id != ''",
                "data_scope = 'billing'",
            ]
            primary_params: list[Any] = [billing_id, days]
            if buyer_account_id:
                primary_where.append("buyer_account_id = %s")
                primary_params.append(buyer_account_id)

            row = await pg_query_one(
                f"""
                SELECT
                    COUNT(*) AS row_count,
                    COALESCE(SUM(reached_queries), 0) AS total_reached
                FROM fact_delivery_daily
                WHERE {" AND ".join(primary_where)}
                """,
                tuple(primary_params),
            )
            if row and int(row.get("row_count") or 0) > 0:
                return int(row.get("total_reached") or 0)

        fallback_table = None
        for candidate in ("pretarg_publisher_daily", "config_publisher_daily"):
            if await self.table_exists(candidate):
                fallback_table = candidate
                break
        if not fallback_table:
            return 0

        fallback_where = [
            "billing_id = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "publisher_id IS NOT NULL",
            "publisher_id != ''",
        ]
        fallback_params: list[Any] = [billing_id, days]
        if buyer_account_id:
            fallback_where.append("buyer_account_id = %s")
            fallback_params.append(buyer_account_id)

        row = await pg_query_one(
            f"""
            SELECT COALESCE(SUM(reached_queries), 0) AS total_reached
            FROM {fallback_table}
            WHERE {" AND ".join(fallback_where)}
            """,
            tuple(fallback_params),
        )
        return int((row or {}).get("total_reached") or 0)

    async def get_config_breakdown_creative(
        self,
        billing_id: str,
        days: int,
        buyer_account_id: Optional[str] = None,
        limit: int = 50,
        sort_by: str = "reached",
        sort_dir: str = "desc",
    ) -> list[dict[str, Any]]:
        """Get creative breakdown for a specific config with language info."""
        where = [
            "d.billing_id = %s",
            "d.metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [billing_id, days]

        if buyer_account_id:
            where.append("d.buyer_account_id = %s")
            params.append(buyer_account_id)

        params.append(limit)
        order_by = self._build_breakdown_order_by(
            sort_by,
            sort_dir,
            name_expr="d.creative_id",
            reached_expr="COALESCE(SUM(d.reached_queries), 0)",
            impressions_expr="COALESCE(SUM(d.impressions), 0)",
            spend_expr="COALESCE(SUM(d.spend_micros), 0)",
        )

        return await pg_query(
            f"""
            SELECT
                d.creative_id as name,
                COALESCE(SUM(d.reached_queries), 0) as total_reached,
                COALESCE(SUM(d.impressions), 0) as total_impressions,
                COALESCE(SUM(d.spend_micros), 0) as total_spend_micros,
                MAX(d.creative_size) AS creative_size,
                MAX(c.advertiser_name) AS advertiser_name,
                MAX(c.detected_language) as detected_language,
                MAX(c.detected_language_code) as detected_language_code
            FROM pretarg_creative_daily d
            LEFT JOIN creatives c ON c.id = d.creative_id AND c.buyer_id = d.buyer_account_id
            WHERE {" AND ".join(where)}
            GROUP BY d.creative_id
            ORDER BY {order_by}
            LIMIT %s
            """,
            tuple(params),
        )

    async def get_config_breakdown_size(
        self,
        billing_id: str,
        days: int,
        buyer_account_id: Optional[str] = None,
        limit: int = 50,
        sort_by: str = "reached",
        sort_dir: str = "desc",
    ) -> list[dict[str, Any]]:
        """Get size breakdown for a specific config."""
        where = [
            "billing_id = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [billing_id, days]

        if buyer_account_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_account_id)

        params.append(limit)
        order_by = self._build_breakdown_order_by(
            sort_by, sort_dir, name_expr="creative_size"
        )

        return await pg_query(
            f"""
            SELECT
                creative_size as name,
                SUM(reached_queries) as total_reached,
                SUM(impressions) as total_impressions,
                COALESCE(SUM(spend_micros), 0) as total_spend_micros
            FROM pretarg_size_daily
            WHERE {" AND ".join(where)}
            GROUP BY creative_size
            ORDER BY {order_by}
            LIMIT %s
            """,
            tuple(params),
        )

    # =========================================================================
    # Config Creatives
    # =========================================================================

    async def get_config_creative_ids(
        self,
        billing_id: str,
        days: int,
        buyer_account_id: Optional[str] = None,
        size: Optional[str] = None,
        limit: int = 200,
    ) -> list[str]:
        """Get distinct creative IDs for a config."""
        where = [
            "billing_id = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
            "creative_id IS NOT NULL",
            "creative_id != ''",
        ]
        params: list = [billing_id, days]

        if size:
            where.append("creative_size = %s")
            params.append(size)

        if buyer_account_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_account_id)

        params.append(limit)

        rows = await pg_query(
            f"""
            SELECT DISTINCT creative_id
            FROM pretarg_creative_daily
            WHERE {" AND ".join(where)}
            LIMIT %s
            """,
            tuple(params),
        )
        return [row["creative_id"] for row in rows if row["creative_id"]]

    async def get_creatives_by_ids(
        self,
        creative_ids: list[str],
    ) -> list[dict[str, Any]]:
        """Get creative details by IDs."""
        if not creative_ids:
            return []

        return await pg_query(
            """
            SELECT id, name, format, width, height
            FROM creatives
            WHERE id = ANY(%s)
            """,
            (creative_ids,),
        )

    # =========================================================================
    # Pretargeting Config Lookup
    # =========================================================================

    async def get_pretargeting_config_geos(
        self,
        billing_id: str,
    ) -> Optional[str]:
        """Get included_geos JSON for a pretargeting config."""
        row = await pg_query_one(
            """
            SELECT included_geos
            FROM pretargeting_configs
            WHERE billing_id = %s
            LIMIT 1
            """,
            (billing_id,),
        )
        return row["included_geos"] if row and "included_geos" in row else None

    async def get_country_codes_for_geo_ids(
        self,
        geo_ids: list[str],
    ) -> list[str]:
        """Get country codes for Google geo IDs."""
        if not geo_ids:
            return []

        rows = await pg_query(
            """
            SELECT google_geo_id, country_code
            FROM geographies
            WHERE google_geo_id = ANY(%s)
            """,
            (geo_ids,),
        )
        return sorted({row["country_code"] for row in rows if row.get("country_code")})

    # =========================================================================
    # Billing ID Lookup
    # =========================================================================

    async def get_current_bidder_id(self) -> Optional[str]:
        """Get the most recently synced bidder_id."""
        row = await pg_query_one(
            """
            SELECT bidder_id FROM pretargeting_configs
            WHERE bidder_id IS NOT NULL
            ORDER BY synced_at DESC
            LIMIT 1
            """
        )
        return row["bidder_id"] if row else None

    async def get_billing_ids_for_bidder(
        self,
        bidder_id: Optional[str] = None,
    ) -> list[str]:
        """Get billing IDs for a bidder (or all if not specified)."""
        if bidder_id:
            rows = await pg_query(
                """
                SELECT DISTINCT TRIM(billing_id) as billing_id
                FROM pretargeting_configs
                WHERE billing_id IS NOT NULL
                  AND BTRIM(billing_id) <> ''
                  AND bidder_id = %s
                """,
                (bidder_id,),
            )
        else:
            rows = await pg_query(
                """
                SELECT DISTINCT TRIM(billing_id) as billing_id
                FROM pretargeting_configs
                WHERE billing_id IS NOT NULL
                  AND BTRIM(billing_id) <> ''
                """
            )
        return [row["billing_id"] for row in rows]

    async def get_bidder_id_for_buyer(
        self,
        buyer_id: str,
    ) -> Optional[str]:
        """Get bidder_id for a buyer seat."""
        row = await pg_query_one(
            """
            SELECT bidder_id FROM buyer_seats WHERE buyer_id = %s
            """,
            (buyer_id,),
        )
        return row["bidder_id"] if row and row["bidder_id"] else None

    # =========================================================================
    # App Drilldown
    # =========================================================================

    async def get_app_summary(
        self,
        app_name: str,
        days: int,
        billing_id: Optional[str] = None,
        buyer_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Get app summary from rtb_app_daily."""
        where = [
            "app_name = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [app_name, days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)
        if billing_id:
            where.append("billing_id = %s")
            params.append(billing_id)

        return await pg_query_one(
            f"""
            SELECT
                app_name,
                MAX(app_id) as app_id,
                COUNT(DISTINCT metric_date) as days_with_data,
                SUM(reached_queries) as total_reached,
                SUM(impressions) as total_impressions,
                SUM(clicks) as total_clicks,
                SUM(spend_micros) as total_spend_micros
            FROM rtb_app_daily
            WHERE {" AND ".join(where)}
            GROUP BY app_name
            """,
            tuple(params),
        )

    async def get_app_creative_count(
        self,
        app_name: str,
        days: int,
        billing_id: Optional[str] = None,
        buyer_id: Optional[str] = None,
    ) -> int:
        """Get distinct creative count for an app."""
        where = [
            "app_name = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [app_name, days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)
        if billing_id:
            where.append("billing_id = %s")
            params.append(billing_id)

        row = await pg_query_one(
            f"""
            SELECT COUNT(DISTINCT creative_id) as creative_count
            FROM rtb_app_creative_daily
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )
        return row["creative_count"] if row else 0

    async def get_app_country_count(
        self,
        app_name: str,
        days: int,
        billing_id: Optional[str] = None,
        buyer_id: Optional[str] = None,
    ) -> int:
        """Get distinct country count for an app."""
        where = [
            "app_name = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [app_name, days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)
        if billing_id:
            where.append("billing_id = %s")
            params.append(billing_id)

        row = await pg_query_one(
            f"""
            SELECT COUNT(DISTINCT country) as country_count
            FROM rtb_app_country_daily
            WHERE {" AND ".join(where)}
            """,
            tuple(params),
        )
        return row["country_count"] if row else 0

    async def get_app_size_breakdown(
        self,
        app_name: str,
        days: int,
        billing_id: Optional[str] = None,
        buyer_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Get size breakdown for an app."""
        where = [
            "app_name = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [app_name, days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)
        if billing_id:
            where.append("billing_id = %s")
            params.append(billing_id)

        return await pg_query(
            f"""
            SELECT
                creative_size,
                creative_format,
                SUM(reached_queries) as reached,
                SUM(impressions) as impressions,
                SUM(clicks) as clicks,
                SUM(spend_micros) as spend_micros
            FROM rtb_app_size_daily
            WHERE {" AND ".join(where)}
            GROUP BY creative_size, creative_format
            ORDER BY SUM(reached_queries) DESC
            """,
            tuple(params),
        )

    async def get_app_country_breakdown(
        self,
        app_name: str,
        days: int,
        billing_id: Optional[str] = None,
        buyer_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Get country breakdown for an app."""
        where = [
            "app_name = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [app_name, days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)
        if billing_id:
            where.append("billing_id = %s")
            params.append(billing_id)

        return await pg_query(
            f"""
            SELECT
                country,
                SUM(reached_queries) as reached,
                SUM(impressions) as impressions,
                SUM(clicks) as clicks,
                SUM(spend_micros) as spend_micros
            FROM rtb_app_country_daily
            WHERE {" AND ".join(where)}
            GROUP BY country
            ORDER BY SUM(reached_queries) DESC
            """,
            tuple(params),
        )

    async def get_app_creative_breakdown(
        self,
        app_name: str,
        days: int,
        billing_id: Optional[str] = None,
        buyer_id: Optional[str] = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Get creative breakdown for an app."""
        where = [
            "app_name = %s",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [app_name, days]

        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)
        if billing_id:
            where.append("billing_id = %s")
            params.append(billing_id)

        params.append(limit)

        return await pg_query(
            f"""
            SELECT
                creative_id,
                creative_size,
                creative_format,
                SUM(reached_queries) as reached,
                SUM(impressions) as impressions,
                SUM(clicks) as clicks,
                SUM(spend_micros) as spend_micros
            FROM rtb_app_creative_daily
            WHERE {" AND ".join(where)}
            GROUP BY creative_id, creative_size, creative_format
            ORDER BY SUM(reached_queries) DESC
            LIMIT %s
            """,
            tuple(params),
        )

    async def get_bid_filtering_for_creatives(
        self,
        creative_ids: list[str],
        days: int,
        buyer_id: Optional[str] = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Get bid filtering data for creatives."""
        if not creative_ids:
            return []

        where = [
            "creative_id = ANY(%s)",
            "metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE",
        ]
        params: list = [creative_ids, days]
        if buyer_id:
            where.append("buyer_account_id = %s")
            params.append(buyer_id)
        params.append(limit)

        return await pg_query(
            f"""
            SELECT
                filtering_reason,
                SUM(bids) as total_bids,
                SUM(bids_in_auction) as bids_passed,
                SUM(opportunity_cost_micros) as opportunity_cost_micros
            FROM rtb_bid_filtering
            WHERE {" AND ".join(where)}
            GROUP BY filtering_reason
            ORDER BY SUM(bids) DESC
            LIMIT %s
            """,
            tuple(params),
        )
