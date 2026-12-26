"""
Analyze size coverage: what sizes do we receive vs what sizes do we have?

This is THE core Cat-Scan analysis - identifying QPS waste from size mismatches.
"""

from dataclasses import dataclass
from typing import Optional
import os

import psycopg
from psycopg.rows import dict_row


@dataclass
class SizeCoverageGap:
    """A size we receive traffic for but can't bid on."""
    size: str
    format: str
    queries_received: int          # From rtb_daily.reached_queries or proxy
    impressions_won: int           # Delivered impressions in the reporting window
    estimated_daily_queries: int
    percent_of_total_traffic: float
    recommendation: str            # "BLOCK_IN_PRETARGETING", "CONSIDER_ADDING_CREATIVE", "LOW_PRIORITY"


@dataclass
class SizeCoverageSummary:
    """Overall size coverage analysis."""
    total_sizes_in_traffic: int
    sizes_with_creatives: int
    sizes_without_creatives: int
    coverage_rate: float           # % of traffic sizes we can bid on
    wasted_queries_daily: int      # Queries for sizes we can't bid on
    wasted_qps: float
    gaps: list[SizeCoverageGap]
    covered_sizes: list[dict]      # Sizes we have creatives for with their stats


class SizeCoverageAnalyzer:
    """Analyze size-based QPS waste."""

    def __init__(self, db_path_or_dsn: str):
        # Accept either path (ignored) or use env var for Postgres DSN
        self.dsn = os.getenv("POSTGRES_SERVING_DSN", db_path_or_dsn)

    @staticmethod
    def _table_exists(conn, table_name: str) -> bool:
        row = conn.execute(
            "SELECT to_regclass(%s) IS NOT NULL AS exists",
            (table_name,),
        ).fetchone()
        return bool(row and row.get("exists"))

    def _resolve_precompute_table(self, conn, *candidates: str) -> Optional[str]:
        for table_name in candidates:
            if self._table_exists(conn, table_name):
                return table_name
        return None

    def analyze(
        self,
        days: int = 7,
        billing_id: Optional[str] = None,
        billing_ids: Optional[list[str]] = None,
        buyer_id: Optional[str] = None,
    ) -> SizeCoverageSummary:
        """
        Compare sizes in traffic against creative inventory.

        Args:
            days: Number of days to analyze.
            billing_id: Optional billing account ID to filter by. If provided,
                       only analyzes traffic for that specific account.

        Returns:
            Summary of size coverage with specific gaps.
        """
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            # Get all sizes we have approved creatives for
            # Normalize sizes to just WxH format (strip descriptions like "(Mobile Banner)")
            creative_sizes = {}  # size -> {format, count}
            creative_params = []
            creative_filter = ""
            if billing_ids is not None and not buyer_id:
                creative_filter = """ AND buyer_id IN (
                    SELECT DISTINCT buyer_account_id FROM pretarg_daily WHERE billing_id = ANY(%s)
                )"""
                creative_params.append(billing_ids)
            if buyer_id:
                creative_filter = " AND buyer_id = %s"
                creative_params.append(buyer_id)

            cursor = conn.execute(f"""
                SELECT
                    CASE
                        WHEN width IS NOT NULL AND height IS NOT NULL AND width > 0 AND height > 0
                        THEN CAST(width AS TEXT) || 'x' || CAST(height AS TEXT)
                        ELSE
                            CASE
                                WHEN canonical_size LIKE '%%(%%'
                                THEN TRIM(SUBSTRING(canonical_size FROM 1 FOR POSITION('(' IN canonical_size) - 1))
                                ELSE canonical_size
                            END
                    END as normalized_size,
                    format,
                    COUNT(*) as count
                FROM creatives
                WHERE approval_status = 'APPROVED'
                  AND (
                      (width IS NOT NULL AND height IS NOT NULL AND width > 0 AND height > 0)
                      OR (canonical_size IS NOT NULL AND canonical_size != '')
                  ){creative_filter}
                GROUP BY 1, 2
            """, creative_params)
            for row in cursor:
                size = row['normalized_size']
                if not size or size.strip() == '':
                    continue
                size = size.strip()
                key = f"{size}|{row['format']}"
                creative_sizes[key] = {
                    'size': size,
                    'format': row['format'],
                    'creative_count': row['count'],
                }

            # Also get creatives without canonical_size (like VIDEO) by format
            cursor = conn.execute(f"""
                SELECT
                    format,
                    COUNT(*) as count
                FROM creatives
                WHERE approval_status = 'APPROVED'
                  AND (canonical_size IS NULL OR canonical_size = ''){creative_filter}
                GROUP BY format
            """, creative_params)
            for row in cursor:
                key = f"(any)|{row['format']}"
                creative_sizes[key] = {
                    'size': '(any)',
                    'format': row['format'],
                    'creative_count': row['count'],
                }

            # Get traffic by size from precomputed serving tables first to avoid
            # slow/failing raw rtb_daily scans in production.
            traffic_by_size = {}
            creative_counts_from_traffic = {}

            billing_filter = ""
            params: list = [days]
            if billing_ids == []:
                billing_filter = " AND FALSE"
            elif billing_ids:
                placeholders = ",".join("%s" for _ in billing_ids)
                billing_filter = f" AND billing_id IN ({placeholders})"
                params.extend(billing_ids)
            elif billing_id:
                billing_filter = " AND billing_id = %s"
                params.append(billing_id)
            buyer_filter = ""
            if buyer_id:
                buyer_filter = " AND buyer_account_id = %s"
                params.append(buyer_id)

            used_precompute = False
            pretarg_size_table = self._resolve_precompute_table(
                conn, "config_size_daily", "pretarg_size_daily"
            )
            if pretarg_size_table:
                cursor = conn.execute(f"""
                    SELECT
                        creative_size as size,
                        CASE WHEN COUNT(DISTINCT creative_format) > 1 THEN 'MIXED'
                             ELSE COALESCE(MAX(creative_format), 'UNKNOWN') END as format,
                        COALESCE(SUM(reached_queries), 0) as total_reached,
                        COALESCE(SUM(impressions), 0) as total_impressions,
                        COALESCE(SUM(spend_micros), 0) / 1000000.0 as spend_usd,
                        CASE WHEN COUNT(clicks) = COUNT(*) THEN SUM(clicks) END as clicks
                    FROM {pretarg_size_table}
                    WHERE metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                      AND creative_size IS NOT NULL
                      AND creative_size != ''
                    {billing_filter}
                    {buyer_filter}
                    GROUP BY creative_size
                    ORDER BY total_reached DESC
                """, params)
                for row in cursor:
                    key = f"{row['size']}|{row['format']}"
                    traffic_by_size[key] = {
                        'size': row['size'],
                        'format': row['format'],
                        'reached_queries': int(row['total_reached'] or 0),
                        'impressions': int(row['total_impressions'] or 0),
                        'spend_usd': float(row['spend_usd'] or 0),
                        'clicks': int(row['clicks']) if row['clicks'] is not None else None,
                    }
                if traffic_by_size:
                    used_precompute = True
                    pretarg_creative_table = self._resolve_precompute_table(
                        conn, "pretarg_creative_daily", "config_creative_daily"
                    )
                    if pretarg_creative_table:
                        cursor = conn.execute(f"""
                            SELECT
                                creative_size as size,
                                COUNT(DISTINCT creative_id) as creative_count
                            FROM {pretarg_creative_table}
                            WHERE metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                              AND creative_size IS NOT NULL
                              AND creative_size != ''
                            {billing_filter}
                            {buyer_filter}
                            GROUP BY creative_size
                        """, params)
                        for row in cursor:
                            creative_counts_from_traffic[row["size"]] = int(row["creative_count"] or 0)

            if not traffic_by_size and not billing_id and (buyer_id or billing_ids is None):
                seat_size_table = self._resolve_precompute_table(
                    conn, "home_size_daily", "seat_size_daily"
                )
                if seat_size_table:
                    seat_params: list = [days]
                    seat_buyer_filter = ""
                    if buyer_id:
                        seat_buyer_filter = " AND buyer_account_id = %s"
                        seat_params.append(buyer_id)
                    cursor = conn.execute(f"""
                        SELECT
                            creative_size as size,
                            CASE WHEN COUNT(DISTINCT creative_format) > 1 THEN 'MIXED'
                             ELSE COALESCE(MAX(creative_format), 'UNKNOWN') END as format,
                            COALESCE(SUM(reached_queries), 0) as total_reached,
                            COALESCE(SUM(impressions), 0) as total_impressions,
                            0.0 as spend_usd,
                            CASE WHEN COUNT(clicks) = COUNT(*) THEN SUM(clicks) END as clicks
                        FROM {seat_size_table}
                        WHERE metric_date::date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                          AND creative_size IS NOT NULL
                          AND creative_size != ''
                        {seat_buyer_filter}
                        GROUP BY creative_size
                        ORDER BY total_reached DESC
                    """, seat_params)
                    for row in cursor:
                        key = f"{row['size']}|{row['format']}"
                        traffic_by_size[key] = {
                            'size': row['size'],
                            'format': row['format'],
                            'reached_queries': int(row['total_reached'] or 0),
                            'impressions': int(row['total_impressions'] or 0),
                            'spend_usd': float(row['spend_usd'] or 0),
                            'clicks': int(row['clicks']) if row['clicks'] is not None else None,
                        }
                    if traffic_by_size:
                        used_precompute = True

            if not used_precompute and self._table_exists(conn, "rtb_daily"):
                cursor = conn.execute(f"""
                    SELECT
                        creative_size as size,
                        COALESCE(creative_format, 'BANNER') as format,
                        SUM(COALESCE(reached_queries, 0)) as total_reached,
                        SUM(COALESCE(impressions, 0)) as total_impressions,
                        SUM(COALESCE(spend_micros, 0)) / 1000000.0 as spend_usd,
                        SUM(COALESCE(clicks, 0)) as clicks
                    FROM rtb_daily
                    WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                      AND source_report = 'performance_detail'
                      AND creative_size IS NOT NULL
                      AND creative_size != ''
                    {billing_filter}
                    {buyer_filter}
                    GROUP BY creative_size, COALESCE(creative_format, 'BANNER')
                    ORDER BY total_impressions DESC
                """, params)

                for row in cursor:
                    key = f"{row['size']}|{row['format']}"
                    traffic_by_size[key] = {
                        'size': row['size'],
                        'format': row['format'],
                        'reached_queries': int(row['total_reached'] or 0),
                        'impressions': int(row['total_impressions'] or 0),
                        'spend_usd': float(row['spend_usd'] or 0),
                        'clicks': int(row['clicks']) if row['clicks'] is not None else None,
                    }

                cursor = conn.execute(f"""
                    SELECT
                        creative_size as size,
                        COALESCE(creative_format, 'BANNER') as format,
                        COUNT(DISTINCT creative_id) as creative_count
                    FROM rtb_daily
                    WHERE metric_date BETWEEN CURRENT_DATE - (%s::int - 1) AND CURRENT_DATE
                      AND source_report = 'performance_detail'
                      AND creative_size IS NOT NULL
                      AND creative_size != ''
                    {billing_filter}
                    {buyer_filter}
                    GROUP BY creative_size, COALESCE(creative_format, 'BANNER')
                """, params)
                for row in cursor:
                    creative_counts_from_traffic[row["size"]] = int(row["creative_count"] or 0)

        # Calculate coverage using reached_queries (the actual QPS metric)
        total_reached = sum(t['reached_queries'] for t in traffic_by_size.values())

        covered_sizes = []
        gaps = []

        creative_count_by_size: Optional[dict[str, int]] = None

        # Check each size in traffic
        for key, traffic in traffic_by_size.items():
            size_only = traffic['size']

            inventory = creative_sizes.get(key)
            if inventory is not None:
                creative_count = inventory['creative_count']
            else:
                if creative_count_by_size is None:
                    creative_count_by_size = {}
                    for inventory_key, item in creative_sizes.items():
                        size = inventory_key.partition('|')[0]
                        creative_count_by_size[size] = (
                            creative_count_by_size.get(size, 0) + item['creative_count']
                        )
                creative_count = creative_count_by_size.get(size_only)

                # Flexible creatives can also qualify through at least 1% observed delivery.
                if (
                    creative_count is None and traffic["reached_queries"] > 0
                    and traffic["impressions"] * 100 >= traffic["reached_queries"]
                ):
                    creative_count = 0
                    if '|' in size_only:
                        # A compound size can still match the full stored key prefix.
                        prefix = f"{size_only}|"
                        creative_count = sum(
                            item['creative_count'] for k, item in creative_sizes.items() if k.startswith(prefix)
                        )

            if creative_count is not None:
                if creative_count == 0:
                    creative_count = creative_counts_from_traffic.get(size_only, 0)

                covered_sizes.append({
                    'size': traffic['size'],
                    'format': traffic['format'],
                    'reached_queries': traffic['reached_queries'],
                    'impressions': traffic['impressions'],
                    'spend_usd': traffic['spend_usd'],
                    'creative_count': creative_count,
                    'ctr': (traffic['clicks'] / traffic['impressions'] * 100) if traffic['impressions'] > 0 and traffic['clicks'] is not None else None,
                })
            else:
                # This is a gap - traffic but no creatives
                daily_queries = traffic['reached_queries'] / max(days, 1)
                pct_of_total = (traffic['reached_queries'] / total_reached * 100) if total_reached > 0 else 0

                # Recommend based on daily query volume
                if daily_queries > 10000:
                    recommendation = "BLOCK_IN_PRETARGETING"
                elif daily_queries > 1000:
                    recommendation = "CONSIDER_ADDING_CREATIVE"
                else:
                    recommendation = "LOW_PRIORITY"

                gaps.append(SizeCoverageGap(
                    size=traffic['size'],
                    format=traffic['format'],
                    queries_received=traffic['reached_queries'],
                    impressions_won=traffic['impressions'],
                    estimated_daily_queries=daily_queries,
                    percent_of_total_traffic=pct_of_total,
                    recommendation=recommendation,
                ))

        # Sort gaps by volume descending
        gaps.sort(key=lambda g: g.queries_received, reverse=True)
        covered_sizes.sort(key=lambda s: s['reached_queries'], reverse=True)

        # Calculate summary stats based on reached_queries (QPS metric)
        covered_queries = total_reached - sum(g.queries_received for g in gaps)
        coverage_rate = (covered_queries / total_reached * 100) if total_reached > 0 else 0
        wasted_daily = sum(g.estimated_daily_queries for g in gaps)

        return SizeCoverageSummary(
            total_sizes_in_traffic=len(traffic_by_size),
            sizes_with_creatives=len(covered_sizes),
            sizes_without_creatives=len(gaps),
            coverage_rate=coverage_rate,
            wasted_queries_daily=wasted_daily,
            wasted_qps=wasted_daily / 86400,
            gaps=gaps,
            covered_sizes=covered_sizes,
        )
