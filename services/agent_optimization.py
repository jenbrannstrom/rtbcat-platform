"""Read-only decision support, shared by the dashboard and the Agent API."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from services import optimization_evidence as db
from services.inventory_evidence import conversion_aggregates, inventory, publishers
from services.agent_coverage import conversion_coverage, spend_coverage
from services.optimization_models import Review, rank, simulate, size_case

DISCOVERY = {
    "list_campaigns",
    "list_pretargeting_configs",
    "get_campaign_goals",
    "list_approved_changes",
}
DIAGNOSIS = {
    "find_wasted_qps",
    "compare_placement_efficiency",
    "find_high_value_inventory",
}
IMPACT = {
    "measure_change_impact",
    "detect_performance_regression",
    "recommend_rollback",
}
PLANNING = {"generate_optimization_plan", "prepare_manager_approval"}
COVERAGE = {
    "get_data_coverage",
    "get_conversion_tracking_status",
    "identify_missing_data",
}
CREATIVE = {"find_underperforming_creatives", "find_delivery_bottlenecks"}
SIMULATION = {
    "simulate_qps_reduction",
    "simulate_inventory_reallocation",
    "estimate_volume_at_risk",
}
OPERATIONS = (
    DISCOVERY
    | DIAGNOSIS
    | IMPACT
    | PLANNING
    | COVERAGE
    | CREATIVE
    | SIMULATION
    | {
        "simulate_creative_size_expansion",
        "detect_anomalies",
        "get_inventory_daily",
        "discover_similar_inventory",
        "get_publisher_quality",
        "get_conversion_aggregates",
    }
)


def missing(seat, spend):
    gaps = []
    if not seat["events"]:
        gaps.append(
            "No stored conversions in this window. Confirm AppsFlyer or S2S delivery with a test event."
        )
    elif seat["status"] != "exact_matches_observed":
        gaps.append(
            "Check click-ID propagation and attribution before optimizing outcomes."
        )
    if not seat["bidder_clicks"] and not any(
        source["exact_matches"] for source in seat["sources"]
    ):
        gaps.append(
            "Supply the bidder click log with the same opaque IDs as postbacks, or match outcomes privately."
        )
    if not seat["placement_rows"]:
        gaps.append(
            "Provide placement totals to compare individual slots, or join supply reports locally."
        )
    if not seat["goals"]:
        gaps.append(
            "Set each campaign's qualifying event, CPA target, attribution window and daily floor."
        )
    if not spend["reliable_allocation"]:
        gaps.append(
            "Creative cost is withheld. Reconcile daily allocations with buyer billing before using CPA."
        )
    if not spend["app_days"]:
        gaps.append(
            "No app breakdown. Check the app ID and name fields in performance reports."
        )
    if not spend["reported_clicks"]:
        gaps.append(
            "No positive click counts. Verify reporting before calculating CTR."
        )
    return gaps


def recommendations(rows, creatives, goals):
    items = []
    for row in goals:
        if row["daily_floor_met"] is False or row["cpa_on_target"] is False:
            items.append(
                {
                    "action": "Protect campaign volume and check acquisition cost",
                    "campaign_id": row["campaign_id"],
                    "name": row["name"],
                    "event_type": row["event_type"],
                    "observed_cpa": row["observed_cpa"],
                    "target_cpa": row["target_cpa"],
                    "minimum_observed": row["lowest_daily"],
                    "daily_floor": row["min_daily_conversions"],
                }
            )
            if len(items) == 3:
                break
    for r in rank(rows, "find_wasted_qps")[:3]:
        items.append(
            {
                "action": (
                    "Protect qualified demand. Verify incremental CPA before testing any cut."
                    if r.get("observed_qualified")
                    else "Check scheduling and eligibility. Test the lowest-yield traffic against a holdout."
                ),
                "observed_qualified": r.get("observed_qualified"),
                "segment": r["segment"],
                "spend_micros": r["spend_micros"],
                "impressions": r["impressions"],
                "label": r["label"],
                "request_share_pct": r["request_share_pct"],
                "impression_share_pct": r["impression_share_pct"],
                "avg_qps": r["avg_qps"],
                "no_delivery_requests": r["no_delivery_requests"],
                "idle_requests": r["idle_requests"],
                "days_observed": r["days_observed"],
                "signal": r["signal"],
            }
        )
    for c in creatives[:3]:
        items.append(
            {
                "action": "Protect the original and test another eligible format or size.",
                "creative_id": c["creative_id"],
                "billing_id": c["billing_id"],
                "size": c["creative_size"],
                "spend_micros": c["spend_micros"],
                "spend_rank": c["spend_rank"],
                "delivery_pct": c["delivery_pct"],
                "config_delivery_pct": c["config_delivery_pct"],
            }
        )
    return items


def draft(seat, report):
    title = f"Delivery review for {seat['display_name']} · {report['start_date']} to {report['end_date']}"
    spend = report["spend"]["canonical_spend_micros"]
    lines = [
        "Hello,",
        "",
        "Please review the following opportunities before we change traffic.",
    ]
    if spend is not None and seat["currency_code"]:
        lines.append(
            f"Reported buyer spend was {seat['currency_code']} {spend / 1e6:,.2f} "
            f"over {report['spend']['days_reported']} reporting days."
        )
    currency = seat["currency_code"]
    if not seat["events"] or not seat["goals"]:
        lines.append(
            "Use spend as a signal of buying intent. Please confirm which placements deliver quality conversions."
        )
    if report.get("protect"):
        protected = ", ".join(
            str(row["label"] or row["segment"]) for row in report["protect"]
        )
        lines.append(
            f"Protect delivery in {protected}. Check for more eligible supply in these segments before reducing requests."
        )
    for i, r in enumerate(report["recommendations"], 1):
        if "segment" in r:
            evidence = (
                f"{r['label'] or r['segment']} accounted for {r['request_share_pct']}% of requests "
                + (
                    f"and {r['impression_share_pct']}% of impressions."
                    if r["impression_share_pct"] is not None
                    else "with no measurable impression share."
                )
            )
            if r["signal"] == "complete" and r["impressions"] is not None:
                evidence += (
                    f" A hypothetical 5% cut would free about {r['avg_qps'] * 0.05:.2f} QPS"
                    f" and risk {r['impressions'] * 0.05:,.0f} impressions at historical rates."
                )
                if r.get("observed_qualified"):
                    evidence += f" About {r['observed_qualified'] * 0.05:,.1f} matched events would be exposed."
            else:
                evidence += " Confirm reporting coverage before sizing a test."
        elif "creative_id" in r:
            evidence = f"Creative {r['creative_id']} in {r['billing_id']} delivered on {r['delivery_pct']}% of reached queries versus {r['config_delivery_pct']}% in its configuration."
        else:
            evidence = f"{r['name'] or r['campaign_id']} needs review."
            if r["observed_cpa"] is not None:
                evidence += f" Cost per {r['event_type']} was {r['observed_cpa']:.2f} against a target of {r['target_cpa']}."
            if r["minimum_observed"] is not None:
                evidence += f" The lowest reported day had {r['minimum_observed']} qualifying events against a floor of {r['daily_floor']}."
        if currency and r.get("spend_micros") is not None:
            evidence += (
                f" Allocated spend was {currency} {r['spend_micros'] / 1e6:,.2f}."
            )
        if r.get("observed_qualified"):
            evidence += f" It contributed {r['observed_qualified']} exact goal matches across campaigns."
        lines.append(f"{i}. {evidence} {r['action']}")
    if not report["recommendations"]:
        lines.append("There is insufficient evidence to propose a traffic adjustment.")
    lines.extend(
        [
            "",
            *report["missing_data"],
            "",
            (
                "Which placements and budgets should we protect? Please confirm the event, attribution window, "
                "target CPA and daily conversion floor. Can you share a placement-level export if a postback is unavailable?"
            ),
            (
                "Please approve the scope, budget and holdout before any targeting or QPS change. "
                "Stop if qualified volume falls below the agreed floor or CPA exceeds target."
            ),
        ]
    )
    return {
        "subject": " ".join(title.splitlines()),
        "body": "\n".join(lines),
        "sent": False,
    }


async def impact(req):
    rows = await db.applied_change(req.buyer_id, req.proposal_id)
    if not rows:
        raise HTTPException(404, "Applied buyer proposal with a billing ID required.")
    change = rows[0]
    day = change["applied_at"].astimezone(UTC).date()
    n = req.days_each_side
    before = await db.change_window(
        req.buyer_id,
        change["billing_id"],
        day - timedelta(days=n),
        day - timedelta(days=1),
    )
    after = await db.change_window(
        req.buyer_id,
        change["billing_id"],
        day + timedelta(days=1),
        day + timedelta(days=n),
    )
    complete = (
        before["days_observed"] == after["days_observed"] == n
        and after["end_date"] < datetime.now(UTC).date()
    )
    retained = (
        db.ratio(after["impressions"], before["impressions"], 100) if complete else None
    )
    regression = retained < req.retain_pct if retained is not None else None
    return {
        "change": change,
        "before": before,
        "after": after,
        "retained_pct": retained,
        "regression": regression,
        "recommendation": (
            "Review rollback with the campaign manager"
            if regression
            else "Wait for complete windows or a nonzero baseline"
            if regression is None
            else "Monitor against campaign goals"
        ),
        "limitations": "Excludes change day. Regression tests impression retention only. Campaign outcomes cover the changed config only. Check campaign-wide floors separately. Confirm attribution lag and concurrent changes before inferring cause.",
    }


async def anomalies(req, rows):
    buyer, start, end = req.window
    length = (end - start).days + 1
    previous = await db.placements(
        buyer,
        start - timedelta(days=length),
        start - timedelta(days=1),
        req.dimension,
        False,
    )
    old = {r["segment"]: r for r in previous}
    results = []
    for r in rows:
        prior = old.get(r["segment"])
        if not prior or not prior["imp_per_million"] or r["imp_per_million"] is None:
            continue
        diff = r["imp_per_million"] - prior["imp_per_million"]
        results.append(
            {
                "segment": r["segment"],
                "spend_micros": r["spend_micros"],
                "impressions": r["impressions"],
                "change_pct": db.ratio(diff, prior["imp_per_million"], 100),
                "current_imp_per_million": r["imp_per_million"],
                "previous_imp_per_million": prior["imp_per_million"],
                "current_days": r["days_observed"],
                "prior_days": prior["days_observed"],
                "requests": r["requests"],
            }
        )
    return sorted(results, key=lambda r: abs(r["change_pct"]), reverse=True)[:25]


async def review(operation: str, req: Review):
    if operation not in OPERATIONS:
        raise HTTPException(404, "Unknown analysis.")
    buyer, start, end = req.window
    result = {"buyer_id": buyer, "read_only": True, "requires_manager_approval": True}
    if operation in IMPACT:
        return {**result, **await impact(req)}
    result.update(start_date=start, end_date=end)
    if operation == "list_pretargeting_configs":
        rows = await db.configurations(*req.window)
        return {
            **result,
            "total": len(rows),
            "configs": rows[req.offset : req.offset + 100],
        }
    if operation == "list_approved_changes":
        return {**result, "changes": await db.approved_changes(*req.window)}
    if operation == "simulate_creative_size_expansion":
        original, sizes = await db.size_evidence(
            *req.window, req.billing_id, req.creative_id
        )
        return {**result, "simulation": size_case(req, original, sizes)}
    coverage = await conversion_coverage([buyer], start, end)
    if not coverage:
        raise HTTPException(404, "Buyer unavailable.")
    seat = coverage[0]
    result.update(currency=seat["currency_code"])
    if operation in {"get_inventory_daily", "discover_similar_inventory"}:
        return {
            **result,
            **await inventory(req, operation == "discover_similar_inventory"),
        }
    if operation == "get_publisher_quality":
        return {**result, **await publishers(req)}
    if operation == "get_conversion_aggregates":
        return {**result, **await conversion_aggregates(req)}
    if operation == "get_conversion_tracking_status":
        return {**result, "tracking": seat}
    spend = await spend_coverage(*req.window)
    trusted = spend["reliable_allocation"]
    result.update(spend=spend, missing_data=missing(seat, spend))
    if operation in COVERAGE | PLANNING:
        traffic = await db.traffic_summary(*req.window)
        traffic["imp_per_million"] = db.ratio(
            traffic["impressions"], traffic["requests"], 1e6
        )
        traffic["spend_per_million"] = (
            db.ratio(spend["canonical_spend_micros"], traffic["requests"])
            if (
                not spend["missing_dates"]
                and traffic["days_observed"] == (end - start).days + 1
            )
            else None
        )
        result.update(traffic=traffic, tracking=seat)
        if operation in COVERAGE:
            return result
    if operation in {"get_campaign_goals", "list_campaigns"} | PLANNING:
        goals = await db.campaigns(*req.window, trusted)
        if req.campaign_id:
            goals = [g for g in goals if g["campaign_id"] == req.campaign_id]
            if not goals:
                raise HTTPException(404, "Campaign unavailable.")
        result.update(
            campaigns=goals[req.offset : req.offset + 100],
            campaign_count=len(goals),
            measurement="Current creative membership. Reported counts use UTC event dates. Qualified counts use UTC click dates (event dates for legacy matches without a click date), exact matches and clean/unknown fraud status. Open click windows are provisional. Missing days leave the floor unverified.",
        )
        if operation not in PLANNING:
            return result
    if operation in CREATIVE | PLANNING:
        creatives = await db.creative_rows(*req.window, trusted)
        weak = [
            r
            for r in creatives
            if r["delivery_pct"] is not None
            and r["config_delivery_pct"] is not None
            and r["delivery_pct"] < r["config_delivery_pct"]
        ]
        result.update(creative_sample=len(creatives), underperformers=weak[:10])
        if operation == "find_underperforming_creatives":
            return result
    rows = await db.placements(*req.window, req.dimension, trusted)
    result.update(
        dimension=req.dimension,
        segment_count=len(rows),
        basis="Buyer-wide bid requests. QPS averages include every requested day. A positive share gap flags investigation only. Never add different dimensions or equate reached queries with requests.",
    )
    if operation == "detect_anomalies":
        return {**result, "changes_vs_previous_window": await anomalies(req, rows)}
    if operation in SIMULATION:
        move = operation == "simulate_inventory_reallocation"
        if not move and req.destination:
            raise HTTPException(400, "Destination is only valid for reallocation.")
        scenario = simulate(req, rows, move)
        if seat["goals"]:
            targets = {r["segment"]: r for r in rows}
            source = targets[req.segment]
            replacement = (
                (
                    source["requests"]
                    * req.percent
                    / 100
                    / targets[req.destination]["requests"]
                )
                if move
                else 0
            )
            risk = await db.daily_risk(req, replacement)
            scenario["campaign_scenarios"] = risk
            complete = len(risk) == seat["goals"] and all(
                r["projected_floor_met"] is not None for r in risk
            )
            scenario["projected_floors_met"] = (
                False
                if any(r["projected_floor_met"] is False for r in risk)
                else True
                if complete
                else None
            )
            cap = scenario["max_reduction_qps_at_both_floors"]
            if complete and cap is not None:
                limits = [
                    r["max_cut_pct_without_replacement"]
                    for r in risk
                    if r["source_events"]
                ]
                if any(
                    r["baseline_minimum"] < r["min_daily_conversions"] for r in risk
                ):
                    limits.append(0)
                scenario["max_qps_with_modeled_campaign_floors"] = round(
                    min([cap] + [source["avg_qps"] * v / 100 for v in limits]), 3
                )
        result["simulation"] = scenario
    if seat["goals"]:
        qualified = await db.qualified_segments(*req.window, req.dimension)
        counts = {}
        for q in qualified:
            counts[q["segment"]] = counts.get(q["segment"], 0) + q["qualified"]
        for row in rows:
            row["observed_qualified"] = counts.get(row["segment"])
        if operation in SIMULATION:
            qualified = [r for r in qualified if r["segment"] == req.segment]
            for r in qualified:
                r["qualified_at_risk"] = round(r["qualified"] * req.percent / 100, 2)
        result["qualified_by_campaign_and_segment"] = qualified[:50]
    if operation in DIAGNOSIS:
        ranked = rank(rows, operation)
        result.update(
            matches=len(ranked), placements=ranked[req.offset : req.offset + 50]
        )
    if operation == "find_delivery_bottlenecks":
        result["stages"] = [
            {
                "segment": r["segment"],
                "spend_micros": r["spend_micros"],
                "impressions": r["impressions"],
                "requests": r["requests"],
                "bid_pct": r["bid_pct"],
                "imps_per_100_bids": db.ratio(r["impressions"], r["bids"], 100),
                "no_delivery_requests": r["no_delivery_requests"],
            }
            for r in rank(rows, "find_wasted_qps")[:20]
        ]
    if operation in PLANNING:
        result["recommendations"] = recommendations(rows, weak, goals)
        result["protect"] = rank(rows, "find_high_value_inventory")[:3]
        result["inventory_checks"] = {
            "tool": "rtbcat_discover_similar_inventory",
            "grains": ["placement"]
            if seat["placement_rows"]
            else ["app_creative", "app_country", "app_size", "web", "app"],
            "review": "Start from proven demand. Check the seed and each candidate with rtbcat_get_inventory_daily and rtbcat_get_publisher_quality. Validate outcomes privately or via exact matches. Require manager approval for a bounded test.",
        }
        result["draft"] = draft(seat, result)
    return result
