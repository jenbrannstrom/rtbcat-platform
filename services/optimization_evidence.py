"""Buyer-scoped analysis of precomputed reports. Keep incompatible grains separate."""

from datetime import date

from services.agent_coverage import query, spend_coverage


def ratio(n, d, scale=1):
    return round(n * scale / d, 5) if d and n is not None else None


async def configurations(buyer, start, end):
    return await query(
        """
        WITH catalog AS (
            SELECT DISTINCT ON (billing_id) config_id,billing_id,c.display_name,state
            FROM pretargeting_configs c JOIN buyer_seats s USING(bidder_id)
            WHERE s.buyer_id=%s AND nullif(trim(billing_id),'') IS NOT NULL
            ORDER BY billing_id,synced_at DESC
        ), totals AS (
            SELECT billing_id,sum(reached_queries)::bigint reached,sum(impressions)::bigint impressions,
                count(*) days_observed
            FROM home_config_daily WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s
              AND lower(trim(billing_id)) NOT IN ('','unknown') GROUP BY 1
        )
        SELECT billing_id,config_id,display_name,state,reached,impressions,days_observed
        FROM catalog FULL JOIN totals USING(billing_id)
        ORDER BY impressions DESC NULLS LAST,billing_id
    """,
        buyer,
        buyer,
        start,
        end,
    )


# Preserve event-day receipts, but charge a goal to the day its click was bought.
# Only pre-click-log exact matches may lack a matched day. Scan the following
# 30 days too, since a conversion can arrive up to 720 hours after its click.
_GOAL_EVENTS = """
    period AS (SELECT %s::date lo,%s::date hi),
    goal_events AS (
      SELECT g.campaign_id,g.target_cpa,g.min_daily_conversions,e.event_type,
             e.country,e.publisher_id,e.billing_id,e.currency,e.event_value,
             (e.event_ts AT TIME ZONE 'UTC')::date BETWEEN lo AND hi AS received,
             coalesce(j.matched_metric_date,(e.event_ts AT TIME ZONE 'UTC')::date) AS cohort_day,
             j.join_status='matched' AND e.attribution_type IN ('last_click','view_through')
                AND e.fraud_status IN ('clean','unknown') AS eligible
      FROM buyer_attributed_events e
      JOIN creatives c ON c.buyer_id=e.buyer_id AND c.id=e.creative_id
      JOIN creative_campaigns cc ON cc.creative_id=c.id
      JOIN campaign_delivery_goals g ON g.buyer_id=e.buyer_id AND g.campaign_id=cc.campaign_id
          AND g.event_type=e.event_type
      LEFT JOIN conversion_attribution_joins j ON j.conversion_event_id=e.id
          AND j.buyer_id=e.buyer_id AND j.join_mode='exact_clickid'
      CROSS JOIN period
      WHERE e.buyer_id=%s AND e.event_ts >= (lo::timestamp AT TIME ZONE 'UTC')
        AND e.event_ts < ((hi+31)::timestamp AT TIME ZONE 'UTC')
    )
"""


async def campaigns(buyer, start, end, trusted, billing=None):
    # Membership comes from this buyer's creatives, never a client-provided campaign name.
    rows = await query(
        f"""
        WITH {_GOAL_EVENTS}, members AS (
          SELECT cc.campaign_id,c.id creative_id FROM creatives c
          JOIN creative_campaigns cc ON cc.creative_id=c.id WHERE c.buyer_id=%s
        ), inventory AS (
          SELECT m.campaign_id,count(DISTINCT m.creative_id) creatives,
                 sum(d.impressions)::bigint impressions,sum(d.spend_micros)::bigint cost
          FROM members m LEFT JOIN config_creative_daily d ON d.creative_id=m.creative_id
             AND d.buyer_account_id=%s AND d.metric_date BETWEEN %s AND %s
             AND (%s::text IS NULL OR d.billing_id=%s) GROUP BY 1
        ), observed AS (
          SELECT e.campaign_id,e.cohort_day,e.received,
             e.eligible AND e.cohort_day BETWEEN lo AND hi AS qualified,
             CASE WHEN e.currency=s.currency_code AND e.event_type IN ('purchase','first_purchase','subscription')
                 THEN e.event_value END AS revenue
          FROM goal_events e CROSS JOIN period
          JOIN buyer_seats s ON s.buyer_id=%s
          WHERE (e.received OR (e.eligible AND e.cohort_day BETWEEN lo AND hi))
            AND (%s::text IS NULL OR e.billing_id=%s)
        ), qualified AS (
          SELECT campaign_id,cohort_day,count(*) FILTER (WHERE received) reported,
                 count(*) FILTER (WHERE qualified) qualified,
                 sum(revenue) FILTER (WHERE qualified) revenue,count(revenue) FILTER (WHERE qualified) valued
          FROM observed GROUP BY 1,2
        )
        SELECT i.*,c.name,g.event_type,g.target_cpa,g.min_daily_conversions,
               (SELECT hi < (now() AT TIME ZONE 'UTC')::date - 30 FROM period) click_window_closed,
               q.reported,q.qualified,q.event_days,q.lowest_daily,q.revenue,q.valued
        FROM inventory i LEFT JOIN campaigns c ON c.id=i.campaign_id
        LEFT JOIN campaign_delivery_goals g ON g.campaign_id=i.campaign_id AND g.buyer_id=%s
        LEFT JOIN (SELECT campaign_id,sum(reported)::bigint reported,
                   sum(qualified)::bigint qualified,count(*) FILTER (WHERE qualified>0) event_days,
                   min(qualified) FILTER (WHERE qualified>0) lowest_daily,
                   sum(valued)::bigint valued,sum(revenue) revenue
                   FROM qualified GROUP BY 1) q ON q.campaign_id=i.campaign_id
        ORDER BY cost DESC NULLS LAST,i.campaign_id
    """,
        start,
        end,
        buyer,
        buyer,
        buyer,
        start,
        end,
        billing,
        billing,
        buyer,
        billing,
        billing,
        buyer,
    )
    if billing is not None:
        rows = [
            r for r in rows if r["impressions"] is not None or r["reported"] is not None
        ]
    for r in rows:
        cost = r.pop("cost")
        r["spend_micros"] = cost if trusted else None
        r["observed_cpa"] = (
            ratio(cost, (r["qualified"] or 0) * 1_000_000) if trusted else None
        )
        # Missing or mixed-currency values make a ROAS denominator comparison unsafe.
        r["roas"] = (
            ratio(float(r["revenue"]), cost, 1e6)
            if (trusted and r["revenue"] is not None and r["valued"] == r["qualified"])
            else None
        )
        complete = r["event_days"] == (end - start).days + 1
        r["daily_floor_met"] = (
            r["lowest_daily"] >= r["min_daily_conversions"]
            if complete and billing is None
            else None
        )
        r["cpa_on_target"] = (
            r["observed_cpa"] <= float(r["target_cpa"])
            if r["observed_cpa"] is not None
            else None
        )
    return rows


async def creative_rows(buyer, start, end, trusted):
    rows = await query(
        """
        WITH totals AS (
          SELECT billing_id,creative_id,MAX(nullif(creative_size,'')) size,
             sum(reached_queries)::bigint reached,sum(impressions)::bigint impressions,
             sum(spend_micros)::bigint cost,count(distinct metric_date) days_observed
          FROM config_creative_daily WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s
          GROUP BY 1,2
        ), ranked AS (
          SELECT *,(sum(reached) OVER w)::bigint AS config_reached,(sum(impressions) OVER w)::bigint AS config_imps,
             row_number() OVER (ORDER BY cost DESC,creative_id,billing_id) spend_rank
          FROM totals WINDOW w AS (PARTITION BY billing_id)
        )
        SELECT t.*,coalesce(c.canonical_size,t.size) creative_size,c.format,c.approval_status,
          c.width,c.height,cc.campaign_id
        FROM ranked t LEFT JOIN creatives c ON t.creative_id=c.id AND c.buyer_id=%s
          LEFT JOIN creative_campaigns cc ON cc.creative_id=c.id
        WHERE cost>0 ORDER BY spend_rank LIMIT 200
    """,
        buyer,
        start,
        end,
        buyer,
    )
    for row in rows:
        row["delivery_pct"] = ratio(row["impressions"], row["reached"], 100)
        row["config_delivery_pct"] = ratio(
            row.pop("config_imps"), row.pop("config_reached"), 100
        )
        cost = row.pop("cost")
        row["spend_micros"] = cost if trusted else None
        if not trusted:
            row["spend_rank"] = None
    return rows


# Only these internal names may be interpolated. Never equate reached_queries with requests.
DIMENSIONS = {
    "geo": ("country", "country"),
    "publisher": ("publisher_id", "publisher_name"),
}


async def placements(buyer: str, start: date, end: date, dimension: str, trusted: bool):
    key, label = DIMENSIONS[dimension]
    rows = await query(
        f"""
        WITH traffic AS (
          SELECT {key} segment, max({label}) label, sum(bid_requests)::bigint requests,
                 sum(bids)::bigint bids, sum(impressions)::bigint impressions,
                 count(DISTINCT metric_date) FILTER(WHERE bid_requests IS NOT NULL) days_observed,
                 sum(bid_requests) FILTER(WHERE bids=0 AND impressions=0)::bigint idle_requests,
                 sum(bid_requests) FILTER(WHERE impressions=0)::bigint no_delivery_requests
          FROM home_{dimension}_daily
          WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY 1
        ), costs AS (
          SELECT metric_date,{key} segment,sum(spend_micros)::bigint cost
          FROM config_{dimension}_daily
          WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY 1,2
        ), valid AS (
          SELECT count(*)=%s AND bool_and(a.total IS NOT NULL AND b.spend IS NOT NULL
                    AND abs(a.total-b.spend)*100<=b.spend) ok
          FROM (SELECT metric_date,sum(cost) total FROM costs GROUP BY 1) a
          FULL JOIN (SELECT metric_date,sum(spend_micros) spend FROM rtb_buyer_spend_daily
                     WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY 1) b USING(metric_date)
        )
        SELECT t.*,sum(requests) OVER ()::bigint total_requests,
          sum(impressions) OVER ()::bigint total_impressions,
          CASE WHEN (SELECT ok FROM valid) THEN c.spend END AS spend_micros
        FROM traffic t LEFT JOIN (SELECT segment,sum(cost)::bigint spend FROM costs GROUP BY 1) c USING(segment)
        ORDER BY requests DESC NULLS LAST,segment
    """,
        buyer,
        start,
        end,
        buyer,
        start,
        end,
        (end - start).days + 1,
        buyer,
        start,
        end,
    )
    days = (end - start).days + 1
    for r in rows:
        requests, imps = r["requests"], r["impressions"]
        if not trusted:
            r["spend_micros"] = None
        r["request_share_pct"] = ratio(requests, r.pop("total_requests"), 100)
        r["impression_share_pct"] = ratio(imps, r.pop("total_impressions"), 100)
        r["gap_pp"] = (
            round(r["request_share_pct"] - r["impression_share_pct"], 4)
            if None not in (r["request_share_pct"], r["impression_share_pct"])
            else None
        )
        r["avg_qps"] = ratio(requests, days * 86400)
        r["imp_per_million"] = ratio(imps, requests, 1_000_000)
        r["bid_pct"] = ratio(r["bids"], requests, 100)
        r["spend_per_million"] = ratio(r["spend_micros"], requests)
        r["signal"] = "complete" if r["days_observed"] == days else "partial"
    return rows


# Optimizer "applied" also means submitted to the queue. Only the linked
# pending change records whether and when the traffic change actually ran.
_CHANGE_LOG = """
    SELECT p.proposal_id,p.billing_id,p.updated_at,p.current_qps,p.proposed_qps,
        CASE WHEN p.status='approved' THEN 'approved'
             WHEN c.status='applied' AND c.applied_at IS NOT NULL THEN 'applied'
             WHEN c.status='pending' THEN 'queued'
             ELSE 'unverified' END status,
        CASE WHEN p.status='applied' AND c.status='applied' THEN c.applied_at END applied_at
    FROM qps_allocation_proposals p
    LEFT JOIN pretargeting_pending_changes c
      ON c.id::text=p.projected_impact #>> '{apply,pending_change_id}'
      AND c.billing_id=p.billing_id AND c.reason='optimizer_proposal:' || p.proposal_id
    WHERE p.buyer_id=%s AND p.status IN ('approved','applied')
"""


async def approved_changes(buyer, start, end):
    return await query(
        f"""
        SELECT * FROM ({_CHANGE_LOG}) changes
        WHERE coalesce(applied_at,updated_at)>=%s AND coalesce(applied_at,updated_at)<%s::date+1
        ORDER BY coalesce(applied_at,updated_at) DESC LIMIT 100
    """,
        buyer,
        start,
        end,
    )


async def applied_change(buyer, proposal):
    return await query(
        f"""SELECT * FROM ({_CHANGE_LOG}) changes
          WHERE proposal_id=%s AND status='applied' AND billing_id<>''""",
        buyer,
        proposal,
    )


async def traffic_summary(buyer, start, end):
    return (
        await query(
            """
        SELECT count(DISTINCT metric_date) days_observed,sum(bid_requests)::bigint requests,
          sum(bids)::bigint bids,sum(impressions)::bigint impressions,
          sum(successful_responses)::bigint responses
        FROM home_seat_daily WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s
    """,
            buyer,
            start,
            end,
        )
    )[0]


async def size_evidence(buyer, start, end, billing, creative):
    rows = await query(
        """
        SELECT sum(d.reached_queries)::bigint reached,sum(d.impressions)::bigint impressions,
          max(nullif(d.creative_size,'')) size,max(c.canonical_size) canonical_size
        FROM config_creative_daily d LEFT JOIN creatives c ON c.id=d.creative_id AND c.buyer_id=d.buyer_account_id
        WHERE d.buyer_account_id=%s AND d.metric_date BETWEEN %s AND %s AND d.billing_id=%s AND d.creative_id=%s
    """,
        buyer,
        start,
        end,
        billing,
        creative,
    )
    sizes = await query(
        """
        SELECT creative_size AS size,sum(reached_queries)::bigint reached,sum(impressions)::bigint impressions
        FROM config_size_daily WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s AND billing_id=%s
          AND lower(trim(creative_size)) NOT IN ('','unknown') GROUP BY 1 ORDER BY impressions DESC
    """,
        buyer,
        start,
        end,
        billing,
    )
    return rows[0], sizes


async def qualified_segments(buyer, start, end, dimension):
    key = DIMENSIONS[dimension][0]
    return await query(
        f"""
        WITH {_GOAL_EVENTS}
        SELECT campaign_id,event_type,min_daily_conversions,target_cpa,
          e.{key} segment,count(*) qualified,count(DISTINCT cohort_day) event_days,
          (SELECT hi < (now() AT TIME ZONE 'UTC')::date - 30 FROM period) click_window_closed
        FROM goal_events e CROSS JOIN period
        WHERE eligible AND cohort_day BETWEEN lo AND hi AND nullif(trim(e.{key}),'') IS NOT NULL
        GROUP BY 1,2,3,4,5 ORDER BY qualified DESC
    """,
        start,
        end,
        buyer,
    )


async def change_window(buyer, billing, start, end):
    row = (
        await query(
            """
        SELECT sum(impressions)::bigint impressions,sum(reached_queries)::bigint reached,
          count(DISTINCT metric_date) days_observed
        FROM home_config_daily WHERE buyer_account_id=%s AND billing_id=%s AND metric_date BETWEEN %s AND %s
    """,
            buyer,
            billing,
            start,
            end,
        )
    )[0]
    coverage = await spend_coverage(buyer, start, end)
    outcomes = await campaigns(
        buyer, start, end, coverage["reliable_allocation"], billing
    )
    row["config_campaigns"] = outcomes[:100]
    row["total_campaigns"] = len(outcomes)
    row["reliable_allocation"] = coverage["reliable_allocation"]
    row["delivery_pct"] = ratio(row["impressions"], row["reached"], 100)
    row["start_date"] = start
    row["end_date"] = end
    return row


async def daily_risk(req, replacement_ratio):
    """Model each day independently. No daily mean can certify a minimum."""
    column = DIMENSIONS[req.dimension][0]
    rows = await query(
        f"""
        WITH {_GOAL_EVENTS}, daily AS (
          SELECT campaign_id,min_daily_conversions,cohort_day,
            count(*) n,count(*) FILTER (WHERE e.{column}=%s) removed,
            count(*) FILTER (WHERE e.{column}=%s) added,
            count(*) FILTER (WHERE nullif(trim(e.{column}),'') IS NULL) unplaced
          FROM goal_events e CROSS JOIN period
          WHERE eligible AND cohort_day BETWEEN lo AND hi
          GROUP BY 1,2,3
        )
        SELECT campaign_id,min_daily_conversions,count(*) event_days,sum(unplaced)::bigint unplaced,
          sum(removed)::bigint source_events,sum(added)::bigint destination_events,
          min(n - removed * %s::float8 + added * %s::float8) projected_minimum,
          min((n-min_daily_conversions)::float8 / nullif(removed,0)) max_cut,
          min(n) baseline_minimum,
          (SELECT hi < (now() AT TIME ZONE 'UTC')::date - 30 FROM period) click_window_closed
        FROM daily GROUP BY 1,2 ORDER BY source_events DESC LIMIT 100
    """,
        req.start_date,
        req.end_date,
        req.buyer_id,
        req.segment,
        req.destination,
        req.percent / 100,
        replacement_ratio,
    )
    for r in rows:
        valid = (
            r["event_days"] == (req.end_date - req.start_date).days + 1
            and not r["unplaced"]
        )
        r["projected_floor_met"] = (
            r["projected_minimum"] >= r["min_daily_conversions"] if valid else None
        )
        r["net_qualified_events"] = round(
            r["destination_events"] * replacement_ratio
            - r["source_events"] * req.percent / 100,
            3,
        )
        cap = r.pop("max_cut")
        r["max_cut_pct_without_replacement"] = (
            round(100 * max(0, min(1, cap)), 4) if valid and cap is not None else None
        )
    return rows
