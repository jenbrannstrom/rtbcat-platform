"""Read-only supply analysis. Each query uses a single, explicit delivery grain."""

import os
from typing import Any, Mapping, Optional, Sequence
from fastapi import HTTPException
from services.agent_coverage import query

PAGE = 50

# Allow up to 3% variance above rtb_buyer_spend_daily to absorb Google
# Authorized Buyers' 2-decimal CSV rounding difference between coarse daily
# property reports (e.g. catscan-apps) and finer-grained bidsinauction rows.
SPEND_RECONCILIATION_MAX_RATIO = 1.03

EXCLUDED_PROPERTY_PLACEHOLDERS = (
    "",
    "__other__",
    "__no_domain__",
    "unknown",
    "(unknown)",
    "(not set)",
    "-",
)

# Never join parallel supply reports or treat an app ID as an ad slot.
SOURCES = {
    "app": ("rtb_app_daily", "app_id", "NULL::text", "NULL::text", "true"),
    "app_creative": (
        "rtb_app_creative_daily",
        "app_id",
        "NULL::text",
        "creative_id",
        "true",
    ),
    "app_country": (
        "rtb_app_country_daily",
        "app_id",
        "NULL::text",
        "NULL::text",
        "true",
    ),
    "app_size": ("rtb_app_size_daily", "app_id", "NULL::text", "NULL::text", "true"),
    "web": (
        "web_domain_daily",
        "publisher_domain",
        "publisher_id",
        "NULL::text",
        "inventory_type='web'",
    ),
}

SOURCES_V2 = {
    "app": ("rtb_app_daily_v2", "app_id", "publisher_id", "NULL::text", "FALSE", "true"),
    "app_creative": (
        "rtb_app_creative_daily_v2",
        "app_id",
        "NULL::text",
        "creative_id",
        "FALSE",
        "true",
    ),
    "app_country": (
        "rtb_app_country_daily_v2",
        "app_id",
        "NULL::text",
        "NULL::text",
        "FALSE",
        "true",
    ),
    "app_size": (
        "rtb_app_size_daily_v2",
        "app_id",
        "NULL::text",
        "NULL::text",
        "FALSE",
        "true",
    ),
    "web": (
        "web_domain_daily_v2",
        "publisher_domain",
        "publisher_id",
        "NULL::text",
        "r.is_remainder",
        "inventory_type='web'",
    ),
    "web_country": (
        "web_domain_country_daily_v2",
        "publisher_domain",
        "publisher_id",
        "NULL::text",
        "r.is_remainder",
        "inventory_type='web'",
    ),
}


def _inventory_v2_enabled() -> bool:
    return os.getenv("CATSCAN_INVENTORY_V2_ENABLED", "").strip().lower() in ("1", "true", "yes")


def delivery_v2(kind: str) -> str:
    """Build guarded _v2 delivery SQL with independent delivery (pd) and spend (ps) publication joins."""
    table, prop, pub, creative, remainder_expr, condition = SOURCES_V2[kind]
    country = "country" if kind in ("app_country", "web_country") else "NULL::text"
    ad_format = (
        "creative_format" if kind in ("app_size", "app_creative") else "NULL::text"
    )
    size = "creative_size" if kind in ("app_size", "app_creative") else "NULL::text"
    app_name = "app_name" if not kind.startswith("web") else "NULL::text"
    inv_type = "web" if kind.startswith("web") else "app"
    placeholders = ",".join(f"'{p}'" for p in EXCLUDED_PROPERTY_PLACEHOLDERS)
    return f"""
        WITH normalized AS (
          SELECT r.metric_date, r.buyer_account_id, r.billing_id,
            {creative} AS creative_id, {pub} AS publisher_id,
            '{inv_type}'::text AS inventory_type,
            r.{prop} AS property_id,
            {country} AS country, {ad_format} AS ad_format, {size} AS creative_size, {app_name} AS app_name,
            {remainder_expr} AS is_remainder,
            r.impressions, r.reached_queries, r.spend_micros,
            r.source_report, r.revision_id,
            COALESCE(r.spend_source_report, r.source_report) AS effective_spend_source,
            COALESCE(r.spend_revision_id, r.revision_id) AS effective_spend_revision
          FROM {table} r
          WHERE r.buyer_account_id=%s AND r.metric_date BETWEEN %s AND %s AND {condition}
        ), canonical_spend AS (
          SELECT buyer_account_id, metric_date, sum(spend_micros) AS canonical
          FROM rtb_buyer_spend_daily
          WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s
          GROUP BY 1, 2
        ), full_scope AS (
          SELECT n.*,
            COUNT(n.spend_micros) OVER (PARTITION BY n.buyer_account_id, n.metric_date) AS non_null_spend_rows,
            COUNT(*) OVER (PARTITION BY n.buyer_account_id, n.metric_date) AS total_scope_rows,
            SUM(n.spend_micros) OVER (PARTITION BY n.buyer_account_id, n.metric_date) AS visible_plus_rem_spend
          FROM normalized n
        ), guarded AS (
          SELECT f.*,
            (pd.revision_id IS NOT NULL) AS delivery_published,
            CASE
              WHEN ps.revision_id IS NOT NULL
               AND f.non_null_spend_rows = f.total_scope_rows
               AND ps.excluded_unknown_spend IS NOT NULL
               AND b.canonical IS NOT NULL
               AND (f.visible_plus_rem_spend + ps.excluded_unknown_spend) BETWEEN 0 AND b.canonical * {SPEND_RECONCILIATION_MAX_RATIO}
              THEN f.spend_micros
              ELSE NULL
            END AS guarded_spend_micros
          FROM full_scope f
          LEFT JOIN canonical_spend b
            ON b.buyer_account_id = f.buyer_account_id AND b.metric_date = f.metric_date
          LEFT JOIN published_report_revisions pd
            ON pd.buyer_account_id = f.buyer_account_id
           AND pd.source_report = f.source_report
           AND pd.metric_date = f.metric_date
           AND pd.revision_id = f.revision_id
          LEFT JOIN published_report_revisions ps
            ON ps.buyer_account_id = f.buyer_account_id
           AND ps.source_report = f.effective_spend_source
           AND ps.metric_date = f.metric_date
           AND ps.revision_id = f.effective_spend_revision
        )
        SELECT metric_date, billing_id, creative_id, publisher_id,
          inventory_type, property_id,
          NULL::text AS placement_id, country, ad_format, creative_size, app_name,
          NULL::bigint AS requests,
          impressions, guarded_spend_micros AS spend_micros,
          NULL::bigint AS measured_impressions, NULL::bigint AS invalid_impressions,
          reached_queries
        FROM guarded
        WHERE delivery_published
          AND NOT is_remainder
          AND lower(trim(property_id)) NOT IN ({placeholders})"""


def evaluate_delivery_spend_guard(
    rows: Sequence[Mapping[str, Any]],
    *,
    published: Mapping[tuple[str, str, str], Mapping[str, Any]],
    canonical_spend: Mapping[tuple[str, str], Optional[int]],
) -> list[dict[str, Any]]:
    """Pure-Python reference evaluator for the §3.4 independent delivery & spend guard.

    Used by offline regression tests to verify all 10 boundary cases without a live DB.
    """
    by_buyer_day: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for row in rows:
        key = (str(row["buyer_account_id"]), str(row["metric_date"]))
        by_buyer_day.setdefault(key, []).append(row)

    out: list[dict[str, Any]] = []
    for (buyer, day), scope_rows in by_buyer_day.items():
        total_scope_rows = len(scope_rows)
        non_null_spend_rows = sum(1 for r in scope_rows if r.get("spend_micros") is not None)
        visible_plus_rem_spend = (
            sum(int(r["spend_micros"]) for r in scope_rows)
            if non_null_spend_rows == total_scope_rows
            else None
        )
        canonical = canonical_spend.get((buyer, day))

        for r in scope_rows:
            deliv_pub = published.get((buyer, str(r["source_report"]), day))
            delivery_published = bool(deliv_pub and deliv_pub.get("revision_id") == r["revision_id"])
            if not delivery_published:
                continue
            if r.get("is_remainder"):
                continue
            prop = str(r.get("property_id") or "").strip().lower()
            if prop in EXCLUDED_PROPERTY_PLACEHOLDERS:
                continue

            eff_spend_src = str(r.get("spend_source_report") or r["source_report"])
            eff_spend_rev = str(r.get("spend_revision_id") or r["revision_id"])
            spend_pub = published.get((buyer, eff_spend_src, day))
            spend_published = bool(spend_pub and spend_pub.get("revision_id") == eff_spend_rev)
            excluded_unknown = spend_pub.get("excluded_unknown_spend") if spend_pub else None

            if (
                spend_published
                and visible_plus_rem_spend is not None
                and excluded_unknown is not None
                and canonical is not None
                and 0 <= (visible_plus_rem_spend + int(excluded_unknown)) <= canonical * SPEND_RECONCILIATION_MAX_RATIO
            ):
                guarded_spend = r.get("spend_micros")
            else:
                guarded_spend = None

            item = dict(r)
            item["spend_micros"] = guarded_spend
            out.append(item)

    return out


def delivery(kind):
    if kind == "placement":
        return """
          SELECT metric_date,billing_id,creative_id,publisher_id,inventory_type,property_id,
            placement_id,country,ad_format,NULL::text creative_size,NULL::text app_name,requests,impressions,spend_micros,measured_impressions,
            invalid_impressions,NULL::bigint reached_queries FROM buyer_placement_daily
          WHERE buyer_id=%s AND metric_date BETWEEN %s AND %s"""
    if _inventory_v2_enabled() and kind in SOURCES_V2:
        return delivery_v2(kind)
    table, prop, pub, creative, condition = SOURCES[kind]
    country = "country" if kind == "app_country" else "NULL::text"
    ad_format = (
        "creative_format" if kind in ("app_size", "app_creative") else "NULL::text"
    )
    size = "creative_size" if kind in ("app_size", "app_creative") else "NULL::text"
    app_name = "app_name" if kind != "web" else "NULL::text"
    placeholders = ",".join(f"'{p}'" for p in EXCLUDED_PROPERTY_PLACEHOLDERS)
    return f"""
        SELECT metric_date,billing_id,{creative} creative_id,{pub} publisher_id,
          '{"web" if kind == "web" else "app"}' inventory_type,{prop} property_id,
          NULL::text placement_id,{country} country,{ad_format} ad_format,{size} creative_size,{app_name} app_name,NULL::bigint requests,
          impressions,CASE WHEN allocated BETWEEN 0 AND canonical*{SPEND_RECONCILIATION_MAX_RATIO} THEN spend_micros END spend_micros,
          NULL::bigint measured_impressions,NULL::bigint invalid_impressions,reached_queries
        FROM (SELECT r.*,sum(r.spend_micros) OVER (PARTITION BY metric_date) allocated FROM {table} r
              WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s AND {condition}) d
        LEFT JOIN (SELECT metric_date,sum(spend_micros) canonical FROM rtb_buyer_spend_daily
              WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY 1) b USING(metric_date)
        WHERE lower(trim({prop})) NOT IN ({placeholders})"""


def quality(row):
    measured, invalid, total = row["measured"], row["invalid"], row["impressions"]
    row["measurement_pct"] = (
        round(100 * measured / total, 2) if total and measured is not None else None
    )
    row["quality_score"] = None
    if measured and measured >= 100 and measured * 2 >= total:
        row["quality_score"] = round(100 * (measured - invalid) / measured, 2)
    return row


async def publishers(req):
    rows = await query(
        """
        WITH measured AS (
          SELECT publisher_id,sum(impressions)::bigint impressions,sum(spend_micros)::bigint spend_micros,
            sum(measured_impressions)::bigint measured,sum(invalid_impressions)::bigint invalid,
            sum(requests)::bigint requests,count(DISTINCT placement_id) reported_slot_ids
          FROM buyer_placement_daily WHERE buyer_id=%s AND metric_date BETWEEN %s AND %s GROUP BY 1
        ), native AS (
          SELECT publisher_id,max(publisher_name) publisher_name,sum(bid_requests)::bigint google_requests,
            sum(impressions)::bigint google_impressions FROM home_publisher_daily
          WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY 1
        )
        SELECT * FROM measured FULL JOIN native USING(publisher_id)
        ORDER BY spend_micros DESC NULLS LAST,google_requests DESC NULLS LAST,publisher_id LIMIT 51 OFFSET %s
    """,
        *req.window,
        *req.window,
        req.offset,
    )
    return page(rows, req)


def page(rows, req, page_size: int = PAGE):
    return {
        "rows": [quality(r) for r in rows[:page_size]],
        "next_offset": req.offset + page_size if len(rows) > page_size else None,
        "quality_definition": "100 × (1 − invalid / measured). Requires at least 100 measured impressions and 50% coverage. Buyer-reported measurement only. Null means insufficient evidence.",
        "limits": "Separate reports may overlap. Never add them. Spend is a demand signal, not proof of conversions or traffic authenticity.",
    }


async def inventory(req, discover=False):
    kind = req.grain
    if req.creative_id and kind not in ("app_creative", "placement"):
        raise HTTPException(422, "Use app_creative or placement to filter by creative.")
    if req.country and kind not in ("app_country", "placement"):
        raise HTTPException(422, "Use app_country or placement to filter by country.")
    params = (
        *(req.window if kind == "placement" else req.window * 2),
        req.billing_id,
        req.billing_id,
        req.creative_id,
        req.creative_id,
    )
    base = f"""
      WITH raw AS ({delivery(kind)}), scoped AS (
        SELECT * FROM raw WHERE (%s::text IS NULL OR billing_id=%s)
          AND (%s::text IS NULL OR creative_id=%s)
      ), grouped AS (
        SELECT {"NULL::date AS metric_date" if discover else "metric_date"},billing_id,creative_id,publisher_id,
          inventory_type,property_id,placement_id,country,ad_format,creative_size,max(app_name) app_name,count(DISTINCT metric_date) days_observed,
          sum(requests)::bigint requests,sum(reached_queries)::bigint reached_queries,
          sum(impressions)::bigint impressions,CASE WHEN count(spend_micros)=count(*) THEN sum(spend_micros)::bigint END spend_micros,
          sum(measured_impressions)::bigint measured,sum(invalid_impressions)::bigint invalid
        FROM scoped GROUP BY 1,2,3,4,5,6,7,8,9,10
      )"""
    order = "spend_micros DESC NULLS LAST, impressions DESC NULLS LAST, metric_date,billing_id,creative_id,publisher_id,inventory_type,property_id,placement_id,country,ad_format,creative_size"
    if discover:
        # Pick exactly one anchor. Compare only observed alternatives within its buying context.
        seed = await query(
            base
            + f""" SELECT * FROM grouped WHERE spend_micros>0
            AND (%s::text IS NULL OR property_id=%s)
            ORDER BY {order} LIMIT 1""",
            *params,
            req.seed_property_id,
            req.seed_property_id,
        )
        if not seed:
            return {
                **page([], req),
                "grain": kind,
                "seed": None,
                "reason": "No positive spend anchor in this report.",
            }
        seed = quality(seed[0])
        rows = await query(
            base
            + f"""
            SELECT *,publisher_id=%s AS same_publisher,property_id=%s AS same_property
            FROM grouped WHERE billing_id=%s AND inventory_type=%s
              AND creative_id IS NOT DISTINCT FROM %s AND country IS NOT DISTINCT FROM %s
              AND ad_format IS NOT DISTINCT FROM %s AND creative_size IS NOT DISTINCT FROM %s
              AND (property_id,placement_id,publisher_id) IS DISTINCT FROM (%s,%s,%s)
              AND coalesce(requests,reached_queries,0)>0
            ORDER BY same_publisher DESC NULLS LAST, {order} LIMIT 51 OFFSET %s""",
            *params,
            seed["publisher_id"],
            seed["property_id"],
            seed["billing_id"],
            seed["inventory_type"],
            seed["creative_id"],
            seed["country"],
            seed["ad_format"],
            seed["creative_size"],
            seed["property_id"],
            seed["placement_id"],
            seed["publisher_id"],
            req.offset,
        )
        for row in rows:
            quality(row)
            score, benchmark = row["quality_score"], seed["quality_score"]
            row["quality_review"] = (
                "measurement_needed"
                if score is None or benchmark is None
                else "below_seed"
                if score < benchmark
                else "at_or_above_seed"
            )
        return {
            **page(rows, req),
            "grain": kind,
            "seed": seed,
            "basis": "Same configuration and inventory type. Also same creative, market and format wherever supplied. Same publisher first, then reported spend. Validate quality, CPA and volume before testing.",
        }
    if kind == "placement":
        # Reduce each click cohort to the full delivery key before joining cost.
        # No allocation of outcomes with partial keys to individual slots.
        base += """, goals AS (
            SELECT c.id creative_id,min(g.campaign_id) campaign_id,min(g.event_type) goal_event
            FROM creatives c JOIN creative_campaigns cc ON cc.creative_id=c.id
            LEFT JOIN campaign_delivery_goals g ON g.campaign_id=cc.campaign_id AND g.buyer_id=c.buyer_id
            WHERE c.buyer_id=%s GROUP BY c.id HAVING count(*)=1
        ), outcomes AS (
            SELECT (c.click_ts AT TIME ZONE 'UTC')::date metric_date,c.billing_id,c.creative_id,
              c.publisher_id,CASE WHEN c.app_id IS NULL THEN 'web' ELSE 'app' END inventory_type,
              coalesce(c.app_id,c.domain) property_id,c.placement_id,c.country,c.ad_format,
              count(*) matched_goal_events
            FROM buyer_clicks c JOIN conversion_events e USING(buyer_id,click_id)
            JOIN conversion_attribution_joins j ON j.conversion_event_id=e.id AND j.buyer_id=c.buyer_id
              AND j.join_mode='exact_clickid' AND j.join_status='matched'
            JOIN goals g ON g.creative_id=c.creative_id AND g.goal_event=e.event_type
            WHERE c.buyer_id=%s AND c.click_ts>=%s AND c.click_ts<%s::date+1
              AND e.attribution_type='last_click' AND e.fraud_status IN ('clean','unknown')
            GROUP BY 1,2,3,4,5,6,7,8,9
        ), report AS (
            SELECT grouped.*,campaign_id,goal_event,matched_goal_events,
              metric_date < (now() AT TIME ZONE 'UTC')::date - 30 AS click_window_closed
            FROM grouped LEFT JOIN goals USING(creative_id)
            LEFT JOIN outcomes USING(metric_date,billing_id,creative_id,publisher_id,inventory_type,
                property_id,placement_id,country,ad_format)
        )"""
        params += (req.buyer_id, *req.window)
    else:
        base += ", report AS (SELECT * FROM grouped)"
    where_clauses: list[str] = []
    filter_params: list[object] = []
    if req.min_spend_micros is not None:
        where_clauses.append("spend_micros >= %s")
        filter_params.append(req.min_spend_micros)
    if req.property_ids:
        where_clauses.append("property_id = ANY(%s::text[])")
        filter_params.append(req.property_ids)
    if req.country:
        where_clauses.append("lower(trim(country)) = lower(trim(%s))")
        filter_params.append(req.country)
    where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    page_size = req.limit
    rows = await query(
        base + f" SELECT * FROM report{where_sql} ORDER BY {order} LIMIT %s OFFSET %s",
        *params,
        *filter_params,
        page_size + 1,
        req.offset,
    )
    return {
        **page(rows, req, page_size=page_size),
        "grain": kind,
        "limit": page_size,
        "source": "buyer_csv" if kind == "placement" else SOURCES[kind][0],
    }


async def conversion_aggregates(req):
    """Return aggregate S2S/AppsFlyer/MMP conversion rows from conversion_aggregates_daily."""
    clauses = ["buyer_id = %s", "agg_date BETWEEN %s AND %s"]
    params: list[object] = [req.buyer_id, req.start_date, req.end_date]
    if req.billing_id:
        clauses.append("billing_id = %s")
        params.append(req.billing_id)
    if req.creative_id:
        clauses.append("creative_id = %s")
        params.append(req.creative_id)
    if req.country:
        clauses.append("lower(trim(country)) = lower(trim(%s))")
        params.append(req.country)
    if req.source_type:
        clauses.append("lower(trim(source_type)) = lower(trim(%s))")
        params.append(req.source_type)
    if req.event_type:
        clauses.append("lower(trim(event_type)) = lower(trim(%s))")
        params.append(req.event_type)
    if req.property_ids:
        clauses.append("app_id = ANY(%s::text[])")
        params.append(req.property_ids)
    where_sql = " AND ".join(clauses)
    page_size = req.limit
    rows = await query(
        f"""
        SELECT
            agg_date,
            billing_id,
            country,
            publisher_id,
            creative_id,
            app_id,
            source_type,
            event_type,
            event_count,
            event_value_total,
            impressions,
            clicks,
            spend_usd,
            cost_per_event,
            event_rate_pct
        FROM conversion_aggregates_daily
        WHERE {where_sql}
        ORDER BY event_count DESC, spend_usd DESC, agg_date DESC, app_id, creative_id
        LIMIT %s OFFSET %s
        """,
        *params,
        page_size + 1,
        req.offset,
    )
    page_rows = rows[:page_size]
    total_events = sum(int(r.get("event_count") or 0) for r in page_rows)
    total_value = round(
        sum(float(r.get("event_value_total") or 0.0) for r in page_rows), 4
    )
    return {
        "rows": page_rows,
        "limit": page_size,
        "next_offset": req.offset + page_size if len(rows) > page_size else None,
        "page_totals": {
            "row_count": len(page_rows),
            "event_count": total_events,
            "event_value_total": total_value,
        },
        "source": "conversion_aggregates_daily",
        "attribution_note": (
            "Aggregate postback/S2S conversion totals (AppsFlyer, Adjust, Branch, "
            "generic S2S, CSV). Works without bidder click-log uploads; treat as "
            "reported aggregate attribution separate from exact click-ID placement matches."
        ),
    }
