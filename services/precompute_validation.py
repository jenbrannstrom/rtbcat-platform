"""Validation helpers for precomputed analytics tables."""

from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Any, Optional

from storage.serving_database import db_query
from services.precompute_utils import preferred_bidstream, winning_batch_source

logger = logging.getLogger(__name__)


async def run_precompute_validation(
    start_date: str,
    end_date: str,
    buyer_account_id: Optional[str] = None,
) -> dict[str, Any]:
    """Run validation with warnings only (no hard failure)."""
    try:
        return await validate_precompute_totals(
            start_date,
            end_date,
            buyer_account_id=buyer_account_id,
        )
    except Exception:
        logger.exception(
            "Precompute validation failed for %s to %s (buyer_account_id=%s)",
            start_date,
            end_date,
            buyer_account_id,
        )
        return {
            "start_date": start_date,
            "end_date": end_date,
            "buyer_account_id": buyer_account_id,
            "checks": {},
            "status": "failed",
        }


# Compare at buyer/day granularity. A zero-valued row still proves coverage.
_TABLES = {
    "home_seat_daily": ("traffic", False),
    "rtb_funnel_daily": ("traffic", False),
    "config_size_daily": ("sizes", True),
    "rtb_buyer_spend_daily": ("spend", True),
    "rtb_platform_daily": ("platforms", True),
}


def _aggregate(label, source, condition, spend):
    cost = "COALESCE(SUM(spend_micros), 0)" if spend else "0"
    return f"""
        SELECT '{label}' AS summary, metric_date, buyer_account_id,
               COALESCE(SUM(reached_queries), 0) AS reached_queries,
               COALESCE(SUM(impressions), 0) AS impressions, {cost} AS spend_micros
        FROM {source} WHERE {condition}
        GROUP BY metric_date, buyer_account_id
    """


def _source_rows(start, end, buyer):
    from google.cloud import bigquery
    from storage.bigquery import build_table_ref, get_bigquery_client, run_query

    client = get_bigquery_client()
    params = [bigquery.ScalarQueryParameter(name, "DATE", date.fromisoformat(value))
              for name, value in (("start_date", start), ("end_date", end))]
    clause = ""
    if buyer:
        clause = " AND buyer_account_id = @buyer_account_id"
        params.append(bigquery.ScalarQueryParameter("buyer_account_id", "STRING", buyer))

    def source(table):
        ref = build_table_ref(client, table_env=f"BIGQUERY_{table.upper()}_TABLE", default_table=table)
        return winning_batch_source(ref, buyer_clause=clause, daily=table == "rtb_daily")

    spend = "report_type = 'buyer_spend' AND TRIM(buyer_account_id) != ''"
    sizes = """report_type = 'performance_detail' AND buyer_account_id != ''
               AND LOWER(TRIM(billing_id)) NOT IN ('', 'unknown') AND creative_size != ''"""
    platform = "LOWER(TRIM(platform)) NOT IN ('', 'unknown')"
    sql = f"""WITH daily AS {source('rtb_daily')},
        traffic AS {preferred_bidstream(source('rtb_bidstream'))},
        spend_platform AS (SELECT * FROM daily WHERE {spend} AND {platform})
    """ + " UNION ALL ".join([
        _aggregate("traffic", "traffic", "buyer_account_id != ''", False),
        _aggregate("sizes", "daily", sizes, True),
        _aggregate("spend", "daily", spend, True),
        _aggregate("platforms", "spend_platform", "TRUE", True),
        _aggregate("platforms", "traffic t", f"""
            TRIM(t.buyer_account_id) != '' AND {platform}
            AND NOT EXISTS (SELECT 1 FROM spend_platform s
                            WHERE s.buyer_account_id = t.buyer_account_id
                              AND s.metric_date = t.metric_date)
        """, False),
    ])
    return run_query(client, sql=sql, params=params)


def _index(rows):
    return {(r["summary"], str(r["metric_date"]), r["buyer_account_id"]):
            tuple(int(r[m] or 0) for m in ("reached_queries", "impressions", "spend_micros"))
            for r in rows}


def _reconcile(source, serving):
    expected, actual = _index(source), _index(serving)
    checks = {}
    for table, (label, _) in _TABLES.items():
        raw = {k[1:]: v for k, v in expected.items() if k[0] == label}
        stored = {k[1:]: v for k, v in actual.items() if k[0] == table}
        mismatches = sorted(k for k in raw.keys() | stored.keys() if raw.get(k) != stored.get(k))
        status = "ok"
        if not raw and not stored:
            status = "empty_source"
        elif not stored:
            status = "unexpected_empty"
        elif mismatches:
            status = "mismatch"
        check = {
            "status": status, "source_buyer_days": len(raw), "stored_buyer_days": len(stored),
            "discrepancies": len(mismatches),
            "examples": [{"date": k[0], "buyer": k[1], "source": raw.get(k), "stored": stored.get(k)}
                         for k in mismatches[:5]],
        }
        checks[table] = check
        if status != "ok":
            logger.warning("Precompute validation %s (reach, impressions, spend micros): %s", table, check)
    return checks


async def validate_precompute_totals(
    start_date: str, end_date: str, buyer_account_id: Optional[str] = None,
) -> dict[str, Any]:
    source = await asyncio.to_thread(_source_rows, start_date, end_date, buyer_account_id)
    condition = "metric_date BETWEEN ? AND ? AND buyer_account_id != ''"
    params = (start_date, end_date)
    if buyer_account_id:
        condition += " AND buyer_account_id = ?"
        params += (buyer_account_id,)
    sql = " UNION ALL ".join(_aggregate(table, table, condition, spend)
                             for table, (_, spend) in _TABLES.items())
    serving = await db_query(sql, params * len(_TABLES))
    checks = _reconcile(source, serving)
    return {
        "start_date": start_date, "end_date": end_date, "buyer_account_id": buyer_account_id,
        "checks": checks, "status": "ok" if all(c["status"] == "ok" for c in checks.values()) else "warning",
    }
