"""RTB funnel + drilldown precompute helpers.

Creates and refreshes daily summary tables for RTB analytics endpoints.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from functools import partial
from typing import Optional

from google.cloud import bigquery

from storage.bigquery import build_table_ref, get_bigquery_client, run_query
from storage.postgres import execute_many, pg_transaction_async
from services.precompute_utils import (
    preferred_bidstream, winning_batch_source,
    normalize_refresh_dates,
    record_refresh_log_postgres,
    record_refresh_run_postgres,
)

logger = logging.getLogger(__name__)

# Upload background tasks and the queue worker share this process. Allow only
# one RTB BigQuery read at a time, including when a caller is cancelled mid-read.
_RTB_READ_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rtb-bigquery")


RTB_TABLES_SQL = [
    """
    CREATE TABLE IF NOT EXISTS rtb_funnel_daily (
        metric_date TEXT NOT NULL,
        buyer_account_id TEXT NOT NULL,
        reached_queries INTEGER DEFAULT 0,
        impressions INTEGER DEFAULT 0,
        bids INTEGER DEFAULT 0,
        successful_responses INTEGER DEFAULT 0,
        bid_requests INTEGER DEFAULT 0,
        auctions_won INTEGER DEFAULT 0,
        PRIMARY KEY (metric_date, buyer_account_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_publisher_daily (
        metric_date TEXT NOT NULL,
        buyer_account_id TEXT NOT NULL,
        publisher_id TEXT NOT NULL,
        publisher_name TEXT,
        reached_queries INTEGER DEFAULT 0,
        impressions INTEGER DEFAULT 0,
        bids INTEGER DEFAULT 0,
        successful_responses INTEGER DEFAULT 0,
        bid_requests INTEGER DEFAULT 0,
        auctions_won INTEGER DEFAULT 0,
        bids_in_auction BIGINT,
        PRIMARY KEY (metric_date, buyer_account_id, publisher_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_geo_daily (
        metric_date TEXT NOT NULL,
        buyer_account_id TEXT NOT NULL,
        country TEXT NOT NULL,
        reached_queries INTEGER DEFAULT 0,
        impressions INTEGER DEFAULT 0,
        bids INTEGER DEFAULT 0,
        successful_responses INTEGER DEFAULT 0,
        bid_requests INTEGER DEFAULT 0,
        auctions_won INTEGER DEFAULT 0,
        bids_in_auction BIGINT,
        PRIMARY KEY (metric_date, buyer_account_id, country)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_buyer_spend_daily (
        metric_date DATE NOT NULL,
        buyer_account_id TEXT NOT NULL,
        reached_queries BIGINT DEFAULT 0,
        impressions BIGINT DEFAULT 0,
        clicks BIGINT DEFAULT 0,
        spend_micros BIGINT DEFAULT 0,
        PRIMARY KEY (metric_date, buyer_account_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_platform_daily (
        metric_date DATE NOT NULL,
        buyer_account_id TEXT NOT NULL,
        platform TEXT NOT NULL,
        reached_queries BIGINT DEFAULT 0,
        impressions BIGINT DEFAULT 0,
        clicks BIGINT DEFAULT 0,
        spend_micros BIGINT DEFAULT 0,
        PRIMARY KEY (metric_date, buyer_account_id, platform)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_app_daily (
        metric_date TEXT NOT NULL,
        buyer_account_id TEXT NOT NULL,
        app_name TEXT NOT NULL,
        app_id TEXT,
        billing_id TEXT NOT NULL,
        reached_queries INTEGER DEFAULT 0,
        impressions INTEGER DEFAULT 0,
        clicks INTEGER DEFAULT 0,
        spend_micros INTEGER DEFAULT 0,
        PRIMARY KEY (metric_date, buyer_account_id, app_name, billing_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_app_size_daily (
        metric_date TEXT NOT NULL,
        buyer_account_id TEXT NOT NULL,
        app_name TEXT NOT NULL,
        app_id TEXT,
        billing_id TEXT NOT NULL,
        creative_size TEXT NOT NULL,
        creative_format TEXT,
        reached_queries INTEGER DEFAULT 0,
        impressions INTEGER DEFAULT 0,
        clicks INTEGER DEFAULT 0,
        spend_micros INTEGER DEFAULT 0,
        PRIMARY KEY (metric_date, buyer_account_id, app_name, billing_id, creative_size, creative_format)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_app_country_daily (
        metric_date TEXT NOT NULL,
        buyer_account_id TEXT NOT NULL,
        app_name TEXT NOT NULL,
        app_id TEXT,
        billing_id TEXT NOT NULL,
        country TEXT NOT NULL,
        reached_queries INTEGER DEFAULT 0,
        impressions INTEGER DEFAULT 0,
        clicks INTEGER DEFAULT 0,
        spend_micros INTEGER DEFAULT 0,
        PRIMARY KEY (metric_date, buyer_account_id, app_name, billing_id, country)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rtb_app_creative_daily (
        metric_date TEXT NOT NULL,
        buyer_account_id TEXT NOT NULL,
        app_name TEXT NOT NULL,
        app_id TEXT,
        billing_id TEXT NOT NULL,
        creative_id TEXT NOT NULL,
        creative_size TEXT,
        creative_format TEXT,
        reached_queries INTEGER DEFAULT 0,
        impressions INTEGER DEFAULT 0,
        clicks INTEGER DEFAULT 0,
        spend_micros INTEGER DEFAULT 0,
        PRIMARY KEY (metric_date, buyer_account_id, app_name, billing_id, creative_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rtb_funnel_date ON rtb_funnel_daily(metric_date)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_publisher_date ON rtb_publisher_daily(metric_date)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_geo_date ON rtb_geo_daily(metric_date)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_platform_date_buyer "
    "ON rtb_platform_daily(metric_date, buyer_account_id)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_app_date ON rtb_app_daily(metric_date)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_app_name ON rtb_app_daily(app_name)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_app_billing ON rtb_app_daily(billing_id)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_app_size_name ON rtb_app_size_daily(app_name)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_app_country_name ON rtb_app_country_daily(app_name)",
    "CREATE INDEX IF NOT EXISTS idx_rtb_app_creative_name ON rtb_app_creative_daily(app_name)",
]


async def refresh_rtb_summaries(
    start_date: str,
    end_date: str,
    buyer_account_id: Optional[str] = None,
) -> dict:
    """Refresh RTB precompute tables for a date range."""
    date_list = normalize_refresh_dates(start_date=start_date, end_date=end_date)
    logger.info(
        "Refreshing RTB summaries for %s to %s (buyer_account_id=%s)",
        start_date,
        end_date,
        buyer_account_id,
    )
    run_id = str(uuid.uuid4())
    run_started_at = datetime.utcnow().isoformat()
    loop = asyncio.get_running_loop()
    client = await loop.run_in_executor(_RTB_READ_EXECUTOR, get_bigquery_client)
    bidstream_table = build_table_ref(
        client, table_env="BIGQUERY_RTB_BIDSTREAM_TABLE", default_table="rtb_bidstream"
    )
    rtb_daily_table = build_table_ref(
        client, table_env="BIGQUERY_RTB_DAILY_TABLE", default_table="rtb_daily"
    )
    buyer_clause = (
        " AND buyer_account_id = @buyer_account_id" if buyer_account_id else ""
    )
    rtb_daily_src = winning_batch_source(rtb_daily_table, daily=True, buyer_clause=buyer_clause)
    bidstream_src = preferred_bidstream(winning_batch_source(bidstream_table, buyer_clause=buyer_clause))
    start_date_value = date.fromisoformat(start_date)
    end_date_value = date.fromisoformat(end_date)
    query_timeout_seconds = float(
        os.getenv(
            "BIGQUERY_RTB_QUERY_TIMEOUT_SECONDS",
            os.getenv("BIGQUERY_QUERY_TIMEOUT_SECONDS", "180"),
        )
    )
    query_max_retries = int(
        os.getenv(
            "BIGQUERY_RTB_QUERY_MAX_RETRIES",
            os.getenv("BIGQUERY_QUERY_MAX_RETRIES", "1"),
        )
    )

    async def _run_rtb_query(*, sql: str, params: list[bigquery.QueryParameter]):
        read = partial(
            run_query,
            client,
            sql=sql,
            params=params,
            timeout_seconds=query_timeout_seconds,
            max_retries=query_max_retries,
        )
        return await loop.run_in_executor(_RTB_READ_EXECUTOR, read)

    funnel_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(bids) AS bids,
                SUM(successful_responses) AS successful_responses,
                SUM(bid_requests) AS bid_requests,
                SUM(auctions_won) AS auctions_won
            FROM {bidstream_src}
            WHERE metric_date BETWEEN @start_date AND @end_date{buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, '')
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    # Buyer-level spend comes only from the canonical Google buyer-auction report.
    # Other performance report shapes also contain Spend but are dimensional
    # subsets; adding them together double-counts the same buyer/day.
    buyer_spend_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(clicks) AS clicks,
                SUM(spend_micros) AS spend_micros
            FROM {rtb_daily_src}
            WHERE metric_date BETWEEN @start_date AND @end_date
              AND TRIM(buyer_account_id) != ''
              AND report_type = 'buyer_spend'{buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, '')
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    platform_rows = await _run_rtb_query(
        sql=f"""
            WITH buyer_spend_platform AS (
                SELECT
                    metric_date,
                    COALESCE(buyer_account_id, '') AS buyer_account_id,
                    platform,
                    SUM(reached_queries) AS reached_queries,
                    SUM(impressions) AS impressions,
                    SUM(clicks) AS clicks,
                    SUM(spend_micros) AS spend_micros
                FROM {rtb_daily_src}
                WHERE metric_date BETWEEN @start_date AND @end_date
                  AND TRIM(buyer_account_id) != ''
                  AND report_type = 'buyer_spend'
                  AND platform IS NOT NULL
                  AND LOWER(TRIM(platform)) NOT IN ('', 'unknown'){buyer_clause}
                GROUP BY metric_date, COALESCE(buyer_account_id, ''), platform
            ),
            bidstream_platform AS (
                SELECT
                    metric_date,
                    COALESCE(buyer_account_id, '') AS buyer_account_id,
                    platform,
                    SUM(reached_queries) AS reached_queries,
                    SUM(impressions) AS impressions,
                    SUM(clicks) AS clicks,
                    CAST(0 AS INT64) AS spend_micros
                FROM {bidstream_src}
                WHERE metric_date BETWEEN @start_date AND @end_date
                  AND TRIM(COALESCE(buyer_account_id, '')) != ''
                  AND platform IS NOT NULL
                  AND LOWER(TRIM(platform)) NOT IN ('', 'unknown'){buyer_clause}
                GROUP BY metric_date, COALESCE(buyer_account_id, ''), platform
            )
            SELECT
                metric_date,
                buyer_account_id,
                platform,
                reached_queries,
                impressions,
                clicks,
                spend_micros
            FROM buyer_spend_platform
            UNION ALL
            SELECT
                bp.metric_date,
                bp.buyer_account_id,
                bp.platform,
                bp.reached_queries,
                bp.impressions,
                bp.clicks,
                bp.spend_micros
            FROM bidstream_platform bp
            LEFT JOIN (
                SELECT DISTINCT metric_date, buyer_account_id
                FROM buyer_spend_platform
            ) sp
              ON bp.metric_date = sp.metric_date
             AND bp.buyer_account_id = sp.buyer_account_id
            WHERE sp.buyer_account_id IS NULL
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    publisher_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                SUM(bids_in_auction) AS bids_in_auction,
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                publisher_id,
                MAX(publisher_name) AS publisher_name,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(bids) AS bids,
                SUM(successful_responses) AS successful_responses,
                SUM(bid_requests) AS bid_requests,
                SUM(auctions_won) AS auctions_won
            FROM {bidstream_src}
            WHERE metric_date BETWEEN @start_date AND @end_date
              AND publisher_id IS NOT NULL
              AND publisher_id != ''{buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, ''), publisher_id
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    geo_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                SUM(bids_in_auction) AS bids_in_auction,
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                country,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(bids) AS bids,
                SUM(successful_responses) AS successful_responses,
                SUM(bid_requests) AS bid_requests,
                SUM(auctions_won) AS auctions_won
            FROM {bidstream_src}
            WHERE metric_date BETWEEN @start_date AND @end_date
              AND country IS NOT NULL
              AND country != ''{buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, ''), country
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    # Keep app-ID-only rows, without labeling web inventory as an app.
    # Prefer dedicated app_performance per (buyer, day) over performance_detail
    # so standalone daily App CSVs never displace Q2 or S.
    # Disambiguate app_name with (app_id) when multiple distinct app_ids share
    # the same app_name (e.g. iOS + Android or CTV stores) so app_id is never
    # collapsed to NULL in the legacy app_name-keyed summary tables.
    app_source = f"""(WITH ranked_apps AS (
        SELECT * FROM {rtb_daily_src}
        WHERE report_type IN ('app_performance', 'performance_detail')
        QUALIFY RANK() OVER (
            PARTITION BY COALESCE(buyer_account_id, ''), metric_date
            ORDER BY IF(report_type = 'app_performance', 0, 1)
        ) = 1
    ),
    name_id_counts AS (
        SELECT
            COALESCE(buyer_account_id, '') AS _buyer,
            metric_date AS _date,
            TRIM(COALESCE(app_name, '')) AS _raw_name,
            COUNT(DISTINCT NULLIF(TRIM(app_id), '')) AS _id_cnt
        FROM ranked_apps
        GROUP BY 1, 2, 3
    )
    SELECT r.* REPLACE(
        CASE
            WHEN LOWER(TRIM(COALESCE(r.app_name, ''))) IN ('', 'unknown', '(unknown)', '(not set)')
                THEN NULLIF(TRIM(r.app_id), '')
            WHEN c._id_cnt > 1 AND NULLIF(TRIM(r.app_id), '') IS NOT NULL
                THEN CONCAT(TRIM(r.app_name), ' (', TRIM(r.app_id), ')')
            ELSE TRIM(r.app_name)
        END AS app_name
    )
    FROM ranked_apps r
    LEFT JOIN name_id_counts c
      ON COALESCE(r.buyer_account_id, '') = c._buyer
     AND r.metric_date = c._date
     AND TRIM(COALESCE(r.app_name, '')) = c._raw_name)"""
    app_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                app_name,
                IF(COUNT(DISTINCT NULLIF(app_id, ''))=1, MAX(NULLIF(app_id, '')), NULL) AS app_id,
                COALESCE(billing_id, '') AS billing_id,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(clicks) AS clicks,
                SUM(spend_micros) AS spend_micros
            FROM {app_source}
            WHERE metric_date BETWEEN @start_date AND @end_date
              AND LOWER(TRIM(COALESCE(billing_id, ''))) != 'unknown'
              AND report_type IN ('app_performance', 'performance_detail')
              AND app_name IS NOT NULL
              AND LOWER(app_name) NOT IN ('', 'unknown', '(unknown)', '(not set)'){buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, ''), app_name, COALESCE(billing_id, '')
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    app_size_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                app_name,
                IF(COUNT(DISTINCT NULLIF(app_id, ''))=1, MAX(NULLIF(app_id, '')), NULL) AS app_id,
                COALESCE(billing_id, '') AS billing_id,
                creative_size,
                COALESCE(NULLIF(TRIM(creative_format), ''), 'unknown') AS creative_format,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(clicks) AS clicks,
                SUM(spend_micros) AS spend_micros
            FROM {app_source}
            WHERE metric_date BETWEEN @start_date AND @end_date
              AND LOWER(TRIM(COALESCE(billing_id, ''))) != 'unknown'
              AND report_type IN ('app_performance', 'performance_detail')
              AND app_name IS NOT NULL
              AND LOWER(app_name) NOT IN ('', 'unknown', '(unknown)', '(not set)')
              AND creative_size IS NOT NULL
              AND LOWER(TRIM(creative_size)) NOT IN ('', 'unknown', '(unknown)', '(not set)'){buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, ''), app_name, COALESCE(billing_id, ''),
                     creative_size, COALESCE(NULLIF(TRIM(creative_format), ''), 'unknown')
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    app_country_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                app_name,
                IF(COUNT(DISTINCT NULLIF(app_id, ''))=1, MAX(NULLIF(app_id, '')), NULL) AS app_id,
                COALESCE(billing_id, '') AS billing_id,
                country,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(clicks) AS clicks,
                SUM(spend_micros) AS spend_micros
            FROM {app_source}
            WHERE metric_date BETWEEN @start_date AND @end_date
              AND LOWER(TRIM(COALESCE(billing_id, ''))) != 'unknown'
              AND report_type IN ('app_performance', 'performance_detail')
              AND app_name IS NOT NULL
              AND LOWER(app_name) NOT IN ('', 'unknown', '(unknown)', '(not set)')
              AND country IS NOT NULL
              AND country != ''{buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, ''), app_name, COALESCE(billing_id, ''), country
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )
    app_creative_rows = await _run_rtb_query(
        sql=f"""
            SELECT
                metric_date,
                COALESCE(buyer_account_id, '') AS buyer_account_id,
                app_name,
                IF(COUNT(DISTINCT NULLIF(app_id, ''))=1, MAX(NULLIF(app_id, '')), NULL) AS app_id,
                COALESCE(billing_id, '') AS billing_id,
                creative_id,
                IF(COUNT(DISTINCT creative_size)=1, MAX(creative_size), NULL) AS creative_size,
                IF(COUNT(DISTINCT creative_format)=1, MAX(creative_format), NULL) AS creative_format,
                SUM(reached_queries) AS reached_queries,
                SUM(impressions) AS impressions,
                SUM(clicks) AS clicks,
                SUM(spend_micros) AS spend_micros
            FROM {app_source}
            WHERE metric_date BETWEEN @start_date AND @end_date
              AND LOWER(TRIM(COALESCE(billing_id, ''))) != 'unknown'
              AND report_type IN ('app_performance', 'performance_detail')
              AND app_name IS NOT NULL
              AND LOWER(app_name) NOT IN ('', 'unknown', '(unknown)', '(not set)')
              AND creative_id IS NOT NULL
              AND LOWER(TRIM(creative_id)) NOT IN ('', 'unknown', '(unknown)', '(not set)'){buyer_clause}
            GROUP BY metric_date, COALESCE(buyer_account_id, ''), app_name, COALESCE(billing_id, ''),
                     creative_id
        """,
        params=[
            bigquery.ScalarQueryParameter("start_date", "DATE", start_date_value),
            bigquery.ScalarQueryParameter("end_date", "DATE", end_date_value),
            *(
                [
                    bigquery.ScalarQueryParameter(
                        "buyer_account_id", "STRING", buyer_account_id
                    )
                ]
                if buyer_account_id
                else []
            ),
        ],
    )

    def _format_date(value) -> str:
        return value.isoformat() if hasattr(value, "isoformat") else str(value)

    def _run(conn):
        for stmt in RTB_TABLES_SQL:
            conn.execute(stmt)

        delete_params = [start_date, end_date]
        buyer_filter = ""
        if buyer_account_id:
            buyer_filter = " AND buyer_account_id = %s"
            delete_params.append(buyer_account_id)

        for table in (
            "rtb_funnel_daily",
            "rtb_buyer_spend_daily",
            "rtb_platform_daily",
            "rtb_publisher_daily",
            "rtb_geo_daily",
            "rtb_app_daily",
            "rtb_app_size_daily",
            "rtb_app_country_daily",
            "rtb_app_creative_daily",
        ):
            conn.execute(
                f"DELETE FROM {table} WHERE metric_date BETWEEN %s AND %s{buyer_filter}",
                tuple(delete_params),
            )

        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_funnel_daily "
                "(metric_date, buyer_account_id, reached_queries, impressions, bids, "
                "successful_responses, bid_requests, auctions_won) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.reached_queries,
                    row.impressions,
                    row.bids,
                    row.successful_responses,
                    row.bid_requests,
                    row.auctions_won,
                )
                for row in funnel_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_buyer_spend_daily "
                "(metric_date, buyer_account_id, reached_queries, impressions, clicks, spend_micros) "
                "VALUES (%s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.reached_queries or 0,
                    row.impressions or 0,
                    row.clicks or 0,
                    row.spend_micros or 0,
                )
                for row in buyer_spend_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_platform_daily "
                "(metric_date, buyer_account_id, platform, reached_queries, impressions, "
                "clicks, spend_micros) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.platform,
                    row.reached_queries or 0,
                    row.impressions or 0,
                    row.clicks or 0,
                    row.spend_micros or 0,
                )
                for row in platform_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_publisher_daily "
                "(bids_in_auction, metric_date, buyer_account_id, publisher_id, publisher_name, reached_queries, "
                "impressions, bids, successful_responses, bid_requests, auctions_won) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    getattr(row, "bids_in_auction", None),
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.publisher_id,
                    row.publisher_name,
                    row.reached_queries,
                    row.impressions,
                    row.bids,
                    row.successful_responses,
                    row.bid_requests,
                    row.auctions_won,
                )
                for row in publisher_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_geo_daily "
                "(bids_in_auction, metric_date, buyer_account_id, country, reached_queries, impressions, bids, "
                "successful_responses, bid_requests, auctions_won) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    getattr(row, "bids_in_auction", None),
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.country,
                    row.reached_queries,
                    row.impressions,
                    row.bids,
                    row.successful_responses,
                    row.bid_requests,
                    row.auctions_won,
                )
                for row in geo_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_app_daily "
                "(metric_date, buyer_account_id, app_name, app_id, billing_id, reached_queries, "
                "impressions, clicks, spend_micros) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.app_name,
                    row.app_id,
                    row.billing_id,
                    row.reached_queries,
                    row.impressions,
                    row.clicks,
                    row.spend_micros,
                )
                for row in app_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_app_size_daily "
                "(metric_date, buyer_account_id, app_name, app_id, billing_id, creative_size, "
                "creative_format, reached_queries, impressions, clicks, spend_micros) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.app_name,
                    row.app_id,
                    row.billing_id,
                    row.creative_size,
                    row.creative_format,
                    row.reached_queries,
                    row.impressions,
                    row.clicks,
                    row.spend_micros,
                )
                for row in app_size_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_app_country_daily "
                "(metric_date, buyer_account_id, app_name, app_id, billing_id, country, "
                "reached_queries, impressions, clicks, spend_micros) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.app_name,
                    row.app_id,
                    row.billing_id,
                    row.country,
                    row.reached_queries,
                    row.impressions,
                    row.clicks,
                    row.spend_micros,
                )
                for row in app_country_rows
            ],
        )
        execute_many(
            conn,
            sql=(
                "INSERT INTO rtb_app_creative_daily "
                "(metric_date, buyer_account_id, app_name, app_id, billing_id, creative_id, "
                "creative_size, creative_format, reached_queries, impressions, clicks, spend_micros) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            ),
            rows=[
                (
                    _format_date(row.metric_date),
                    row.buyer_account_id,
                    row.app_name,
                    row.app_id,
                    row.billing_id,
                    row.creative_id,
                    row.creative_size,
                    row.creative_format,
                    row.reached_queries,
                    row.impressions,
                    row.clicks,
                    row.spend_micros,
                )
                for row in app_creative_rows
            ],
        )

        record_refresh_log_postgres(
            conn,
            cache_name="rtb_summaries",
            buyer_account_id=buyer_account_id,
            dates=date_list,
        )

        return {
            "start_date": start_date,
            "end_date": end_date,
            "buyer_account_id": buyer_account_id,
            "dates": date_list,
            "row_counts": {
                "rtb_funnel_daily": len(funnel_rows),
                "rtb_buyer_spend_daily": len(buyer_spend_rows),
                "rtb_platform_daily": len(platform_rows),
                "rtb_publisher_daily": len(publisher_rows),
                "rtb_geo_daily": len(geo_rows),
                "rtb_app_daily": len(app_rows),
                "rtb_app_size_daily": len(app_size_rows),
                "rtb_app_country_daily": len(app_country_rows),
                "rtb_app_creative_daily": len(app_creative_rows),
            },
        }

    async def _record_run_rows(
        status: str, row_counts: dict[str, int], error_text: Optional[str]
    ) -> None:
        def _write(conn):
            for table_name, row_count in row_counts.items():
                record_refresh_run_postgres(
                    conn,
                    run_id=run_id,
                    cache_name="rtb_summaries",
                    table_name=table_name,
                    buyer_account_id=buyer_account_id,
                    dates=date_list,
                    status=status,
                    row_count=row_count,
                    error_text=error_text,
                    started_at=run_started_at,
                    finished_at=datetime.utcnow().isoformat(),
                )

        try:
            await pg_transaction_async(_write)
        except Exception:
            logger.exception(
                "Failed to write precompute_refresh_runs rows for run_id=%s cache=rtb_summaries",
                run_id,
            )

    try:
        result = await pg_transaction_async(_run)
    except Exception as exc:
        await _record_run_rows(
            status="failed", row_counts={"__all__": 0}, error_text=str(exc)
        )
        raise

    row_counts = result.pop("row_counts", {})
    await _record_run_rows(status="success", row_counts=row_counts, error_text=None)
    result["refresh_run_id"] = run_id
    return result
