"""Aggregate evidence only. No payloads, event identifiers, or attribution secrets."""

from datetime import date, timedelta
from typing import Any

from storage.postgres_database import pg_query_with_timeout


async def query(sql: str, *args: Any) -> list[dict]:
    return await pg_query_with_timeout(sql, args, statement_timeout_ms=6500)


async def conversion_coverage(buyers: list[str], start: date, end: date) -> list[dict]:
    """One indexed, seat-filtered query for all requested seats, including empty seats."""
    if not buyers:
        return []
    rows = await query(
        """
        WITH scope AS (
          SELECT buyer_id,display_name,currency_code FROM buyer_seats WHERE buyer_id=ANY(%s)
        ), period AS (SELECT %s::date lo, %s::date hi),
        events AS (
          SELECT e.buyer_id,source_type,event_type,count(*) events,max(event_ts) latest,
             count(*) FILTER (WHERE nullif(creative_id,'') IS NOT NULL AND nullif(billing_id,'') IS NOT NULL) scoped,
             count(*) FILTER (WHERE nullif(app_id,'') IS NOT NULL OR nullif(publisher_id,'') IS NOT NULL) placed,
             count(*) FILTER (WHERE event_value>0 AND currency=s.currency_code) valued
          FROM buyer_attributed_events e JOIN scope s USING(buyer_id), period
          WHERE event_ts>=lo AND event_ts<hi+1 GROUP BY 1,2,3
        ), raw AS (
          SELECT buyer_id,source_type,count(*) attempts,max(received_at) last_attempt,
             count(*) FILTER (WHERE ingestion_status='accepted') accepted,
             count(*) FILTER (WHERE ingestion_status='rejected') rejected,
             count(*) FILTER (WHERE ingestion_status='duplicate') duplicates
          FROM conversion_raw_events JOIN scope USING(buyer_id),period
          WHERE received_at>=lo AND received_at<hi+1 GROUP BY 1,2
        ), lineage AS (
          SELECT buyer_id,source_type,sum(accepted_count)::bigint accepted,
            sum(rejected_count)::bigint rejected,sum(duplicate_count)::bigint duplicates
          FROM conversion_ingestion_lineage_daily JOIN scope USING(buyer_id),period
          WHERE metric_date BETWEEN lo AND hi GROUP BY 1,2
        ), failures AS (
          SELECT buyer_id,source_type,count(*) failures FROM conversion_ingestion_failures
          JOIN scope USING(buyer_id),period WHERE created_at>=lo AND created_at<hi+1 GROUP BY 1,2
        ), matches AS (
          SELECT buyer_id,source_type,
             count(*) FILTER (WHERE join_status='matched' AND join_mode='exact_clickid') exact_matches,
             count(*) FILTER (WHERE join_status='matched' AND join_mode='fallback_creative_time') fallback_matches,
             count(*) FILTER (WHERE join_status='unmatched') unmatched_attempts
          FROM conversion_attribution_joins JOIN scope USING(buyer_id),period
          WHERE conversion_event_ts>=lo AND conversion_event_ts<hi+1 GROUP BY 1,2
        ), daily AS (
          SELECT buyer_id,source_type,sum(event_count)::bigint aggregated_events,
             sum(event_count) FILTER (WHERE billing_id<>'' AND creative_id<>'')::bigint visible_by_config
          FROM conversion_aggregates_daily JOIN scope USING(buyer_id),period
          WHERE agg_date BETWEEN lo AND hi GROUP BY 1,2
        ), sources AS (
          SELECT buyer_id,source_type FROM events UNION SELECT buyer_id,source_type FROM raw
          UNION SELECT buyer_id,source_type FROM lineage UNION SELECT buyer_id,source_type FROM failures
          UNION SELECT buyer_id,source_type FROM matches UNION SELECT buyer_id,source_type FROM daily
        )
        SELECT s.buyer_id,s.display_name,s.currency_code,
          (SELECT count(*) FROM buyer_clicks b,period WHERE b.buyer_id=s.buyer_id AND b.click_ts>=lo AND b.click_ts<hi+1) bidder_clicks,
          (SELECT count(*) FROM buyer_placement_daily b,period WHERE b.buyer_id=s.buyer_id AND metric_date BETWEEN lo AND hi) placement_rows,
          (SELECT max(event_ts) FROM conversion_events WHERE buyer_id=s.buyer_id) last_stored_event,
          (SELECT count(*) FROM campaign_delivery_goals WHERE buyer_id=s.buyer_id) goals,
          source_type,attempts,last_attempt,coalesce(r.accepted,l.accepted) accepted,
          coalesce(r.rejected,l.rejected) rejected,coalesce(r.duplicates,l.duplicates) duplicates,
          failures,exact_matches,fallback_matches,unmatched_attempts,aggregated_events,visible_by_config,
          (SELECT jsonb_agg(to_jsonb(e)-'buyer_id'-'source_type' ORDER BY e.events DESC)
             FROM events e WHERE e.buyer_id=s.buyer_id AND e.source_type=v.source_type) event_types
        FROM scope s LEFT JOIN sources v USING(buyer_id)
        LEFT JOIN raw r USING(buyer_id,source_type) LEFT JOIN lineage l USING(buyer_id,source_type)
        LEFT JOIN failures USING(buyer_id,source_type) LEFT JOIN matches USING(buyer_id,source_type)
        LEFT JOIN daily USING(buyer_id,source_type) ORDER BY s.buyer_id,source_type
    """,
        buyers,
        start,
        end,
    )
    result = {}
    for row in rows:
        seat = {
            k: row.pop(k)
            for k in (
                "buyer_id",
                "display_name",
                "currency_code",
                "last_stored_event",
                "bidder_clicks",
                "placement_rows",
                "goals",
            )
        }
        item = result.setdefault(seat["buyer_id"], {**seat, "events": 0, "sources": []})
        if row["source_type"]:
            item["sources"].append(row)
            item["events"] += sum(t["events"] for t in row["event_types"] or [])
    for item in result.values():
        sources = item["sources"]
        if not item["events"]:
            state = (
                "activity_without_stored_events" if sources else "no_recorded_activity"
            )
        elif not any(
            s["visible_by_config"] or any(t["scoped"] for t in s["event_types"] or [])
            for s in sources
        ):
            state = "events_without_config_attribution"
        elif not any(s["exact_matches"] for s in sources):
            state = "check_attribution"
        else:
            state = "exact_matches_observed"
        item["status"] = state
    return list(result.values())


async def spend_coverage(buyer: str, start: date, end: date) -> dict:
    """Reconcile each day separately so overcounts cannot cancel missing days."""
    rows = await query(
        """
        WITH canonical AS (
          SELECT metric_date,sum(spend_micros)::bigint spend,sum(impressions)::bigint impressions,
                 sum(clicks)::bigint clicks FROM rtb_buyer_spend_daily
          WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY metric_date
        ), creative AS (
          SELECT metric_date,sum(spend_micros)::bigint allocated FROM config_creative_daily
          WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY metric_date
        ), apps AS (
          SELECT metric_date,count(*) app_rows FROM rtb_app_creative_daily
          WHERE buyer_account_id=%s AND metric_date BETWEEN %s AND %s GROUP BY metric_date
        )
        SELECT * FROM canonical FULL JOIN creative USING(metric_date) FULL JOIN apps USING(metric_date)
        ORDER BY metric_date
    """,
        *((buyer, start, end) * 3),
    )
    days = (end - start).days + 1
    known = {str(r["metric_date"]) for r in rows if r["spend"] is not None}
    missing = [
        str(start + timedelta(days=i))
        for i in range(days)
        if str(start + timedelta(days=i)) not in known
    ]
    mismatch = [
        str(r["metric_date"])
        for r in rows
        if r["spend"] is not None
        and (
            r["allocated"] is None
            or abs(r["allocated"] - r["spend"]) * 100 > r["spend"]
        )
    ]
    total = sum(r["spend"] or 0 for r in rows)
    allocated = sum(r["allocated"] or 0 for r in rows)
    return {
        "canonical_spend_micros": total if known else None,
        "days_reported": len(known),
        "impressions": sum(r["impressions"] or 0 for r in rows) if known else None,
        "reported_clicks": sum(r["clicks"] or 0 for r in rows) if known else None,
        "app_days": sum(bool(r["app_rows"]) for r in rows),
        "missing_dates": missing,
        "mismatched_dates": mismatch,
        "allocation_gap_pct": round((allocated - total) * 100 / total, 3)
        if total
        else None,
        "reliable_allocation": not missing and not mismatch and total > 0,
    }
