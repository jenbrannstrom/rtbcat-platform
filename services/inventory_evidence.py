"""Read-only supply analysis. Each query uses a single, explicit delivery grain."""

from fastapi import HTTPException
from services.agent_coverage import query

PAGE = 50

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


def delivery(kind):
    if kind == "placement":
        return """
          SELECT metric_date,billing_id,creative_id,publisher_id,inventory_type,property_id,
            placement_id,country,ad_format,NULL::text creative_size,NULL::text app_name,requests,impressions,spend_micros,measured_impressions,
            invalid_impressions,NULL::bigint reached_queries FROM buyer_placement_daily
          WHERE buyer_id=%s AND metric_date BETWEEN %s AND %s"""
    table, prop, pub, creative, condition = SOURCES[kind]
    country = "country" if kind == "app_country" else "NULL::text"
    ad_format = (
        "creative_format" if kind in ("app_size", "app_creative") else "NULL::text"
    )
    size = "creative_size" if kind in ("app_size", "app_creative") else "NULL::text"
    app_name = "app_name" if kind != "web" else "NULL::text"
    return f"""
        SELECT metric_date,billing_id,{creative} creative_id,{pub} publisher_id,
          '{"web" if kind == "web" else "app"}' inventory_type,{prop} property_id,
          NULL::text placement_id,{country} country,{ad_format} ad_format,{size} creative_size,{app_name} app_name,NULL::bigint requests,
          impressions,CASE WHEN allocated BETWEEN 0 AND canonical*1.01 THEN spend_micros END spend_micros,
          NULL::bigint measured_impressions,NULL::bigint invalid_impressions,reached_queries
        FROM (SELECT r.*,sum(r.spend_micros) OVER (PARTITION BY metric_date) allocated FROM {table} r
              WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s AND {condition}) d
        LEFT JOIN (SELECT metric_date,sum(spend_micros) canonical FROM rtb_buyer_spend_daily
              WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY 1) b USING(metric_date)
        WHERE lower(trim({prop})) NOT IN ('','unknown','(unknown)','(not set)','-')"""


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


def page(rows, req):
    return {
        "rows": [quality(r) for r in rows[:PAGE]],
        "next_offset": req.offset + PAGE if len(rows) > PAGE else None,
        "quality_definition": "100 × (1 − invalid / measured). Requires at least 100 measured impressions and 50% coverage. Buyer-reported measurement only. Null means insufficient evidence.",
        "limits": "Separate reports may overlap. Never add them. Spend is a demand signal, not proof of conversions or traffic authenticity.",
    }


async def inventory(req, discover=False):
    kind = req.grain
    if req.creative_id and kind not in ("app_creative", "placement"):
        raise HTTPException(422, "Use app_creative or placement to filter by creative.")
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
    rows = await query(
        base + f" SELECT * FROM report ORDER BY {order} LIMIT 51 OFFSET %s",
        *params,
        req.offset,
    )
    return {
        **page(rows, req),
        "grain": kind,
        "source": "buyer_csv" if kind == "placement" else SOURCES[kind][0],
    }
