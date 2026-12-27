"""Read-only investigation of a single buyer's pretargeting configuration."""

from datetime import date
from typing import Any

from fastapi import HTTPException

from services.agent_data_quality_service import AgentDataQualityService
from storage.postgres_database import pg_query_with_timeout


async def _rows(sql: str, params: tuple) -> list[dict[str, Any]]:
    return await pg_query_with_timeout(sql, params, statement_timeout_ms=5000)


def _rate(numerator, denominator):
    return round(100 * numerator / denominator, 2) if denominator else None


async def investigate_config(
    buyer_id: str, billing_id: str, start: date, end: date,
    creative_id: str | None = None, *, agent: bool = False,
) -> dict[str, Any]:
    if not billing_id.strip() or billing_id != billing_id.strip() or (creative_id is not None and not creative_id.strip()):
        raise HTTPException(400, "A valid configuration and nonempty filters are required.")
    days = (end - start).days + 1
    if not 1 <= days <= 90:
        raise HTTPException(400, "Choose an inclusive window of 1 to 90 days.")
    window = (buyer_id, start.isoformat(), end.isoformat())
    scope = (*window, billing_id)
    # Use the overview's own denominator, including all configurations in the
    # account comparison. The name of a config is not a country filter.
    summary = await _rows("""
        WITH configs AS (
          SELECT billing_id, SUM(reached_queries)::bigint reached,
                 SUM(impressions)::bigint impressions, SUM(bids)::bigint bids,
                 SUM(bids_in_auction)::bigint bids_in_auction,
                 SUM(auctions_won)::bigint auctions_won,
                 COUNT(DISTINCT metric_date) days_observed,
                 MAX(metric_date) latest_date
          FROM home_config_daily
          WHERE buyer_account_id = %s AND metric_date BETWEEN %s AND %s
            AND LOWER(TRIM(billing_id)) NOT IN ('', 'unknown')
          GROUP BY billing_id
        ), compared AS (
          SELECT *, SUM(reached) OVER ()::bigint buyer_reached,
                    SUM(impressions) OVER ()::bigint buyer_impressions FROM configs
        )
        SELECT * FROM compared WHERE billing_id = %s
    """, scope)
    funnel = summary[0] if summary else None
    if funnel:
        funnel["delivery_pct"] = _rate(funnel["impressions"], funnel["reached"])
        funnel["buyer_delivery_pct"] = _rate(funnel["buyer_impressions"], funnel["buyer_reached"])
        gap = max(0, funnel["reached"] - funnel["impressions"])
        funnel["delivery_gap_per_second"] = round(gap / (days * 86400), 3)
        funnel["delivery_gap_per_day"] = round(gap / days)
        funnel["auction_win_pct"] = _rate(funnel["auctions_won"], funnel["bids_in_auction"])

    # Compute shares and peer benchmarks before applying any limit or ID filter.
    creatives = await _rows("""
        WITH totals AS (
          SELECT creative_id, CASE WHEN COUNT(DISTINCT creative_size) = 1
                 THEN MAX(NULLIF(creative_size, '')) END AS size,
                 SUM(spend_micros)::bigint spend_micros,
                 SUM(impressions)::bigint impressions, SUM(reached_queries)::bigint reached,
                 COUNT(DISTINCT metric_date) days_observed, MAX(metric_date) latest_date
          FROM config_creative_daily
          WHERE buyer_account_id = %s AND metric_date BETWEEN %s AND %s AND billing_id = %s
          GROUP BY creative_id
        ), peers AS (
          SELECT t.*, c.format, c.canonical_size, c.approval_status, c.detected_language_code,
                 cc.campaign_id, g.event_type, g.target_cpa, g.min_daily_conversions,
                 SUM(t.spend_micros) OVER ()::bigint config_spend_micros,
                 COUNT(*) OVER () creative_count,
                 COUNT(*) FILTER (WHERE impressions > 0) OVER cohort AS sample_count,
                 SUM(t.spend_micros) FILTER (WHERE impressions > 0) OVER cohort AS sample_cost,
                 SUM(impressions) OVER cohort AS sample_imps
          FROM totals t LEFT JOIN creatives c ON c.id = t.creative_id AND c.buyer_id = %s
          LEFT JOIN creative_campaigns cc ON cc.creative_id = c.id
          LEFT JOIN campaign_delivery_goals g ON g.buyer_id = c.buyer_id AND g.campaign_id = cc.campaign_id
          WINDOW cohort AS (PARTITION BY t.size, c.format)
        )
        SELECT * FROM peers WHERE (%s::text IS NULL OR creative_id = %s)
        ORDER BY spend_micros DESC, creative_id LIMIT 50
    """, (*scope, buyer_id, creative_id, creative_id))
    for row in creatives:
        spend, imps = row["spend_micros"], row["impressions"]
        peers = row.pop("sample_count") - int(imps > 0)
        cost = int(row.pop("sample_cost") or 0) - (spend if imps else 0)
        volume = int(row.pop("sample_imps") or 0) - imps
        comparable = bool(row["size"] and row["format"] and volume > 0)
        row.update(
            share_pct=_rate(spend, row["config_spend_micros"]),
            delivery_pct=_rate(imps, row["reached"]),
            avg_cpm_micros=round(1000 * spend / imps) if imps else None,
            peer_count=peers if comparable else 0,
            peer_cpm_micros=round(1000 * cost / volume) if comparable else None,
        )

    quality = await AgentDataQualityService().get_data_quality(
        buyer_id=buyer_id, start_date=start, end_date=end
    )
    currencies = await _rows("SELECT currency_code FROM buyer_seats WHERE buyer_id = %s", (buyer_id,))
    currency = currencies[0]["currency_code"] if currencies else None
    trusted = quality["allocation"]["allocation_status"] == "reconciled"
    reporting_days = quality["allocated"]["days_with_rows"]
    for row in creatives:
        row["review_size_coverage"] = bool(
            (row.get("canonical_size") or "").startswith("Non-Standard")
            and row["spend_micros"] > 0 and funnel and funnel["delivery_pct"] is not None
            and row["delivery_pct"] is not None and row["delivery_pct"] < funnel["delivery_pct"]
        )
        row["daily_spend_micros"] = round(row["spend_micros"] / reporting_days) if reporting_days else None
    result: dict[str, Any] = {
        "buyer_id": buyer_id, "billing_id": billing_id, "currency": currency,
        "period": {"start_date": start, "end_date": end, "days": days},
        "reporting_days": reporting_days,
        "funnel": funnel, "creatives": creatives,
        "provenance": {**quality["provenance"], "is_canonical": False,
                       "metric_source": "config_creative_daily"},
        "warnings": quality["warnings"],
        "requires_manager_approval": True,
        "metric_sources": {
            "funnel": "home_config_daily", "creatives": "config_creative_daily",
            "apps": "rtb_app_creative_daily", "outcomes": "conversion_aggregates_daily",
        },
        "outcomes_note": "Reported events can include creative-time fallback attribution. Missing rows do not establish zero conversions.",
        "requested_creative_id": creative_id,
        "guidance": [
            "Start with the largest spend allocations. Compare delivery and CPM within format and size.",
            "The delivery gap is reached minus impressions. Recoverable endpoint QPS is unknown.",
            "Use only observed creative placements for placement claims. Config breakdowns are independent.",
            "If a non-standard size attracts spend but delivers below the configuration, investigate testing an additional size that already attracts spend. Protect the original.",
            "Use spend as a signal of intent if conversions are missing. Ask for AppsFlyer or S2S data.",
            "Compare cost per qualifying event with target CPA AND protect the daily campaign volume floor.",
            "Prepare an email draft for review. All targeting and QPS changes require campaign-manager approval.",
        ],
    }
    if creative_id and creatives:
        result["apps"] = await _rows("""
            SELECT app_name, app_id, SUM(impressions)::bigint impressions,
                   SUM(spend_micros)::bigint spend_micros
            FROM rtb_app_creative_daily
            WHERE buyer_account_id = %s AND metric_date BETWEEN %s AND %s
              AND billing_id = %s AND creative_id = %s
            GROUP BY app_name, app_id ORDER BY spend_micros DESC, app_name LIMIT 25
        """, (*scope, creative_id))
        result["outcomes"] = await _rows("""
            SELECT source_type, event_type, SUM(event_count)::bigint events
            FROM conversion_aggregates_daily
            WHERE buyer_id = %s AND agg_date BETWEEN %s AND %s
              AND billing_id = %s AND creative_id = %s
            GROUP BY source_type, event_type ORDER BY events DESC LIMIT 25
        """, (*scope, creative_id))
        campaign = creatives[0].get("campaign_id")
        goal = creatives[0].get("event_type")
        if campaign and goal:
            result["qualifying_placements"] = await _rows("""
                SELECT publisher_id, app_id, country, source_type, SUM(event_count)::bigint events
                FROM conversion_aggregates_daily
                WHERE buyer_id = %s AND agg_date BETWEEN %s AND %s
                  AND billing_id = %s AND creative_id = %s AND event_type = %s
                  AND (publisher_id <> '' OR app_id <> '' OR country <> '')
                GROUP BY publisher_id, app_id, country, source_type
                ORDER BY events DESC, publisher_id, app_id, country LIMIT 25
            """, (*scope, creative_id, goal))
            # The volume floor is campaign-wide, not a quota for a single creative.
            totals = await _rows("""
                WITH members AS (
                    SELECT cc.creative_id FROM creative_campaigns cc
                    JOIN creatives c ON c.id = cc.creative_id
                    WHERE c.buyer_id = %s AND cc.campaign_id = %s
                ), daily_events AS (
                    SELECT a.agg_date, SUM(a.event_count)::bigint events
                    FROM conversion_aggregates_daily a JOIN members USING (creative_id)
                    WHERE a.buyer_id = %s AND a.agg_date BETWEEN %s AND %s AND a.event_type = %s
                    GROUP BY a.agg_date
                )
                SELECT
                  (SELECT SUM(d.spend_micros)::bigint FROM config_creative_daily d
                   JOIN members USING (creative_id)
                   WHERE d.buyer_account_id = %s AND d.metric_date BETWEEN %s AND %s) spend_micros,
                  SUM(events)::bigint events, COUNT(*) AS event_days, MIN(events) AS lowest_daily_events
                FROM daily_events
            """, (buyer_id, campaign, *window, goal, *window))
            result["campaign"] = totals[0]
        # Aggregate revenue only for directly attributed, same-currency purchase
        # events. The daily outcome table alone has no currency dimension.
        if currency and trusted and not agent and any(
            o["event_type"] in ("purchase", "first_purchase", "subscription")
            for o in result["outcomes"]
        ):
            values = await _rows("""
                SELECT source_type, event_type, COUNT(*) events, SUM(event_value) revenue
                FROM conversion_events
                WHERE buyer_id = %s AND event_ts >= %s::date AND event_ts < %s::date + 1
                  AND billing_id = %s AND creative_id = %s AND currency = %s
                  AND event_value IS NOT NULL AND fraud_status IN ('clean', 'unknown')
                  AND attribution_type IN ('last_click','view_through')
                  AND event_type IN ('purchase','first_purchase','subscription')
                GROUP BY source_type, event_type
            """, (*scope, creative_id, currency))
            for outcome in result["outcomes"]:
                for v in values:
                    if all(v[k] == outcome[k] for k in ("source_type", "event_type", "events")):
                        outcome["revenue"] = v["revenue"]
    if agent or not creative_id:
        result["publisher"] = await _rows("""
            SELECT publisher_id AS name, MAX(publisher_name) AS publisher_name,
                   SUM(reached_queries)::bigint reached, SUM(impressions)::bigint impressions,
                   SUM(spend_micros)::bigint spend_micros
            FROM config_publisher_daily
            WHERE buyer_account_id = %s AND metric_date BETWEEN %s AND %s AND billing_id = %s
              AND publisher_id <> ''
            GROUP BY publisher_id ORDER BY spend_micros DESC, publisher_id LIMIT 25
        """, scope)
    if agent:
        if not trusted and "campaign" in result:
            result["campaign"]["spend_micros"] = None
        # Independent config-level views. Never cross-join their dimensions.
        for name, column in (("geo", "country"), ("size", "creative_size")):
            result[name] = await _rows(f"""
                SELECT {column} AS name, SUM(reached_queries)::bigint reached,
                       SUM(impressions)::bigint impressions, SUM(spend_micros)::bigint spend_micros
                FROM config_{name}_daily
                WHERE buyer_account_id = %s AND metric_date BETWEEN %s AND %s AND billing_id = %s
                GROUP BY {column} ORDER BY spend_micros DESC, name LIMIT 25
            """, scope)
        for dimension, column in (("geo", "country"), ("publisher", "publisher_id")):
            ids = [r["name"] for r in result[dimension]]
            if not ids:
                continue
            result["buyer_" + dimension + "_traffic"] = await _rows(f"""
                SELECT {column} AS name, SUM(bid_requests)::bigint bid_requests,
                       SUM(bids)::bigint bids, SUM(auctions_won)::bigint auctions_won
                FROM rtb_{dimension}_daily
                WHERE buyer_account_id = %s AND metric_date BETWEEN %s AND %s
                  AND {column} = ANY(%s)
                GROUP BY {column} ORDER BY bid_requests DESC, name
            """, (*window, ids))
        result["guidance"].append(
            "Buyer traffic is context across all configs. Compare bids to actual bid requests there only."
        )
        if not trusted:
            for section in ("creatives", "apps", "geo", "size", "publisher"):
                for item in result.get(section, []):
                    for key in item:
                        if key.endswith("_micros") or key == "share_pct":
                            item[key] = None
            result["spend_figures_withheld"] = True
    return result
