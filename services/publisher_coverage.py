"""Measure publisher coverage directly on each config's winning detail rows."""

from google.cloud import bigquery

from services.precompute_utils import winning_batch_source
from storage.bigquery import build_table_ref, coerce_dates, get_bigquery_client, run_query
from storage.postgres import execute_many, pg_transaction_async


def coverage_rows(client, dates, buyer_id=None, *, table=None, query_fn=None):
    table = table or build_table_ref(client, table_env="BIGQUERY_RTB_DAILY_TABLE", default_table="rtb_daily")
    params = [bigquery.ArrayQueryParameter("dates", "DATE", coerce_dates(dates))]
    clause = ""
    if buyer_id:
        clause = " AND buyer_account_id = @buyer_account_id"
        params.append(bigquery.ScalarQueryParameter("buyer_account_id", "STRING", buyer_id))
    source = winning_batch_source(table, daily=True, dates=True, buyer_clause=clause)
    return (query_fn or run_query)(client, sql=f"""
        SELECT metric_date, buyer_account_id, billing_id,
               COALESCE(SUM(reached_queries), 0) AS total,
               COALESCE(SUM(IF(LOWER(TRIM(publisher_id)) NOT IN ('', 'unknown'),
                               reached_queries, 0)), 0) AS attributed
        FROM {source}
        WHERE report_type = 'performance_detail'
          AND LOWER(TRIM(billing_id)) NOT IN ('', 'unknown')
          AND TRIM(buyer_account_id) != ''
        GROUP BY metric_date, buyer_account_id, billing_id
    """, params=params)


def write_coverage(conn, dates, buyer_id, rows):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS config_publisher_coverage_daily (
            metric_date DATE NOT NULL, buyer_account_id TEXT NOT NULL, billing_id TEXT NOT NULL,
            total BIGINT NOT NULL, attributed BIGINT NOT NULL CHECK (attributed BETWEEN 0 AND total),
            PRIMARY KEY (metric_date, buyer_account_id, billing_id)
        )
    """)
    where = "metric_date = ANY(%s::date[])"
    params = [dates]
    if buyer_id:
        where += " AND buyer_account_id = %s"
        params.append(buyer_id)
    conn.execute(f"DELETE FROM config_publisher_coverage_daily WHERE {where}", tuple(params))
    execute_many(conn, sql="""
        INSERT INTO config_publisher_coverage_daily
            (metric_date, buyer_account_id, billing_id, total, attributed)
        VALUES (%s, %s, %s, %s, %s)
    """, rows=[(r.metric_date, r.buyer_account_id, r.billing_id, r.total, r.attributed)
               for r in rows])


async def refresh_coverage(dates, buyer_id=None):
    """Backfill coverage without rebuilding unrelated config summaries."""
    rows = coverage_rows(get_bigquery_client(), dates, buyer_id)
    if not rows:
        raise ValueError("No detail rows available for coverage backfill")
    await pg_transaction_async(lambda conn: write_coverage(conn, dates, buyer_id, rows))
    return len(rows)
