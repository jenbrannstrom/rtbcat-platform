"""Stateless agent analytics. Only the closed set of operations below is registered."""

from typing import Literal

from mcp.server.mcpserver import Context

from .common import ToolRuntime, compact_params

Dimension = Literal["geo", "publisher"]
DEFAULTS = (
    " Read only. Requires stats and creative-performance scopes. "
    "Omit both ISO dates for the last 30 completed UTC days, or supply 1 to 90 days inclusive."
)
BASIC = {
    "get_data_coverage": "Discover spend reconciliation, traffic, conversion sources and missing evidence before planning.",
    "identify_missing_data": "List reporting gaps and practical integration checks for this buyer.",
    "find_underperforming_creatives": "Review ten below-config creatives among the top 200 spend-ranked pairs. Delivery means impressions per reached query.",
    "list_approved_changes": "List up to 100 approved, queued, unverified or applied QPS proposals. Only confirmed applied changes have impact analysis.",
}
DISCOVER = {
    "get_publisher_quality": "Compare Google delivery with separate buyer-reported measurements. Valid impression percentage needs 100 measured and 50% coverage. Missing evidence is unscored. Pages of 50.",
    "list_campaigns": "Discover campaign IDs, goals and exact attributed results for current creative membership.",
    "list_pretargeting_configs": "Discover billing IDs, configuration names, states and delivery. Use billing IDs for investigate_config.",
}
COMPARE = {
    "compare_placement_efficiency": "Compare observed traffic, spend and impressions per million bid requests within a dimension.",
    "find_wasted_qps": "Rank positive request vs impression share gaps and idle traffic. Total QPS is not savings.",
    "find_high_value_inventory": "Protect inventory with observed qualifying events first, then rank by verified spend or impressions.",
}
PLAN = {
    "detect_anomalies": "Compare impression yield to the preceding equal-length window. Check days observed.",
    "find_delivery_bottlenecks": "Inspect bids, impression yield and high-spend creatives with delivery friction.",
    "generate_optimization_plan": "Start a buyer review here. Prioritize investigations, protected traffic, measurement gaps and an unsent email.",
    "prepare_manager_approval": "Prepare a prioritized campaign manager email for review. Never sends or applies changes.",
}
VERIFY = {
    "measure_change_impact": "Compare equal windows around an applied QPS proposal, excluding its change day.",
    "detect_performance_regression": "Test an applied change against a minimum impression retention percentage.",
    "recommend_rollback": "Review whether an applied proposal warrants rollback with the campaign manager. Never executes.",
}


def register_optimization_tools(server, runtime: ToolRuntime):
    async def run(op, context, buyer_id, start_date=None, end_date=None, **kwargs):
        return await runtime.request(
            context,
            "POST",
            "/agent/v1/optimization/" + op,
            json=compact_params(
                buyer_id=buyer_id, start_date=start_date, end_date=end_date, **kwargs
            ),
        )

    def tool(op, description):
        return server.tool(
            name="rtbcat_" + op, description=description, structured_output=False
        )

    def register(op, desc):
        if op in BASIC:

            @tool(op, desc + DEFAULTS)
            async def basic(
                context: Context,
                buyer_id: str,
                start_date: str | None = None,
                end_date: str | None = None,
            ):
                return await run(op, context, buyer_id, start_date, end_date)
        elif op in DISCOVER:

            @tool(
                op,
                desc
                + (
                    ""
                    if op == "get_publisher_quality"
                    else " Pages of 100 using offset."
                )
                + DEFAULTS,
            )
            async def discover(
                context: Context,
                buyer_id: str,
                start_date: str | None = None,
                end_date: str | None = None,
                offset: int = 0,
            ):
                return await run(
                    op, context, buyer_id, start_date, end_date, offset=offset
                )
        elif op in COMPARE:

            @tool(op, desc + " Pages of 50 using offset." + DEFAULTS)
            async def compare(
                context: Context,
                buyer_id: str,
                start_date: str | None = None,
                end_date: str | None = None,
                dimension: Dimension = "geo",
                offset: int = 0,
            ):
                return await run(
                    op,
                    context,
                    buyer_id,
                    start_date,
                    end_date,
                    dimension=dimension,
                    offset=offset,
                )
        elif op in PLAN:

            @tool(op, desc + DEFAULTS)
            async def plan(
                context: Context,
                buyer_id: str,
                start_date: str | None = None,
                end_date: str | None = None,
                dimension: Dimension = "geo",
            ):
                return await run(
                    op, context, buyer_id, start_date, end_date, dimension=dimension
                )
        elif op in VERIFY:

            @tool(
                op,
                desc
                + " Read only. Use 1–45 completed days each side and retain_pct in (0,100].",
            )
            async def verify(
                context: Context,
                buyer_id: str,
                proposal_id: str,
                days_each_side: int = 7,
                retain_pct: float = 99,
            ):
                return await run(
                    op,
                    context,
                    buyer_id,
                    proposal_id=proposal_id,
                    days_each_side=days_each_side,
                    retain_pct=retain_pct,
                )
        else:

            @tool(op, desc + DEFAULTS)
            async def reduction(
                context: Context,
                buyer_id: str,
                segment: str,
                dimension: Dimension = "geo",
                percent: float = 5,
                retain_pct: float = 99,
                start_date: str | None = None,
                end_date: str | None = None,
            ):
                return await run(
                    op,
                    context,
                    buyer_id,
                    start_date,
                    end_date,
                    segment=segment,
                    dimension=dimension,
                    percent=percent,
                    retain_pct=retain_pct,
                )

    @tool(
        "get_inventory_daily",
        "Daily app, app_creative, app_country, app_size, web domain or buyer-supplied placement rows. Use one grain at a time. Filter creative only on app_creative or placement, country only on app_country or placement. Supports min_spend_micros, property_ids (up to 100), and limit (1-500, default 50) for fast private conversion joins."
        + DEFAULTS,
    )
    async def inventory_daily(
        context: Context,
        buyer_id: str,
        grain: Literal[
            "app", "app_creative", "app_country", "app_size", "web", "placement"
        ] = "app",
        start_date: str | None = None,
        end_date: str | None = None,
        billing_id: str | None = None,
        creative_id: str | None = None,
        country: str | None = None,
        min_spend_micros: int | None = None,
        property_ids: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ):
        return await run(
            "get_inventory_daily",
            context,
            buyer_id,
            start_date,
            end_date,
            grain=grain,
            billing_id=billing_id,
            creative_id=creative_id,
            country=country,
            min_spend_micros=min_spend_micros,
            property_ids=property_ids,
            limit=limit,
            offset=offset,
        )

    @tool(
        "get_conversion_aggregates",
        "Aggregate S2S, AppsFlyer, Adjust, Branch, or CSV conversions by date, app_id, creative, billing_id, country, source_type, and event_type. Works without bidder click-log uploads. Supports limit (1-500, default 50)."
        + DEFAULTS,
    )
    async def conversion_aggregates_tool(
        context: Context,
        buyer_id: str,
        start_date: str | None = None,
        end_date: str | None = None,
        billing_id: str | None = None,
        creative_id: str | None = None,
        country: str | None = None,
        source_type: str | None = None,
        event_type: str | None = None,
        property_ids: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ):
        return await run(
            "get_conversion_aggregates",
            context,
            buyer_id,
            start_date,
            end_date,
            billing_id=billing_id,
            creative_id=creative_id,
            country=country,
            source_type=source_type,
            event_type=event_type,
            property_ids=property_ids,
            limit=limit,
            offset=offset,
        )

    @tool(
        "discover_similar_inventory",
        "Find observed alternatives to the highest spend property or a chosen seed_property_id within a config. Use placement for country and format or app_creative for shared creative. Pages of 50."
        + DEFAULTS,
    )
    async def similar(
        context: Context,
        buyer_id: str,
        grain: Literal[
            "app", "app_creative", "app_country", "app_size", "web", "placement"
        ] = "app",
        start_date: str | None = None,
        end_date: str | None = None,
        billing_id: str | None = None,
        creative_id: str | None = None,
        seed_property_id: str | None = None,
        offset: int = 0,
    ):
        return await run(
            "discover_similar_inventory",
            context,
            buyer_id,
            start_date,
            end_date,
            grain=grain,
            billing_id=billing_id,
            creative_id=creative_id,
            seed_property_id=seed_property_id,
            offset=offset,
        )

    for op, desc in {
        **BASIC,
        **DISCOVER,
        **COMPARE,
        **PLAN,
        **VERIFY,
        "simulate_qps_reduction": "Model reducing an observed segment by percent. Estimate maximum QPS under buyer impression and spend retention floors.",
        "estimate_volume_at_risk": "Estimate lost delivery, spend and observed exact events at risk under a proportional request cut.",
    }.items():
        register(op, desc)

    @tool(
        "get_conversion_tracking_status",
        "See sources, last event, attempts, failures, attribution and revenue coverage. Omit buyer_id for all granted seats (up to 50)."
        + DEFAULTS,
    )
    async def tracking(
        context: Context,
        buyer_id: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ):
        if buyer_id is None:
            return await runtime.request(
                context,
                "GET",
                "/agent/v1/conversion-coverage",
                params=compact_params(start_date=start_date, end_date=end_date),
            )
        return await run(
            "get_conversion_tracking_status", context, buyer_id, start_date, end_date
        )

    @tool(
        "get_campaign_goals",
        "Inspect event, target CPA, daily floor and evidence for one discovered campaign."
        + DEFAULTS,
    )
    async def goals(
        context: Context,
        buyer_id: str,
        campaign_id: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ):
        return await run(
            "get_campaign_goals",
            context,
            buyer_id,
            start_date,
            end_date,
            campaign_id=campaign_id,
        )

    @tool(
        "simulate_inventory_reallocation",
        "Move percent of segment requests to destination within one dimension. Use exact segment keys from compare_placement_efficiency."
        + DEFAULTS,
    )
    async def reallocate(
        context: Context,
        buyer_id: str,
        segment: str,
        destination: str,
        dimension: Dimension = "geo",
        percent: float = 5,
        retain_pct: float = 99,
        start_date: str | None = None,
        end_date: str | None = None,
    ):
        return await run(
            "simulate_inventory_reallocation",
            context,
            buyer_id,
            start_date,
            end_date,
            segment=segment,
            destination=destination,
            dimension=dimension,
            percent=percent,
            retain_pct=retain_pct,
        )

    @tool(
        "simulate_creative_size_expansion",
        "Compare a creative sample to an observed target_size from investigate_config size.name. Preserve the original."
        + DEFAULTS,
    )
    async def expand(
        context: Context,
        buyer_id: str,
        billing_id: str,
        creative_id: str,
        target_size: str,
        percent: float = 5,
        start_date: str | None = None,
        end_date: str | None = None,
    ):
        return await run(
            "simulate_creative_size_expansion",
            context,
            buyer_id,
            start_date,
            end_date,
            billing_id=billing_id,
            creative_id=creative_id,
            target_size=target_size,
            percent=percent,
        )
