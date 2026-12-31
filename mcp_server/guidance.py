"""Calm server instructions, built-in MCP playbooks, glossary resources, and guide tool."""

from __future__ import annotations

from typing import Literal

from mcp.server import MCPServer

GuideTopic = Literal[
    "overview",
    "quickstart",
    "glossary",
    "playbooks",
    "conversion_modes",
]

SERVER_INSTRUCTIONS = """\
You are connected to RTBcat Read-Only MCP (`https://mcp.rtb.cat/mcp`), an RTB
efficiency and inventory assistant.

Style rules (follow unless the user asks for full detail):
- Be calm, concise, and structured. Prefer one compact table (at most 5 rows)
  or at most 5 short bullets over long prose. Never dump raw JSON.
- Run one focused step at a time rather than calling many tools at once.
  If `buyer_id` is unknown, call `rtbcat_list_buyers` first.
- Always format `spend_micros` as currency (`spend_micros / 1_000_000`) and
  explain metrics in plain English (bid requests burn QPS and drive Google
  auto-throttle; reached queries pass pretargeting; impressions are won).
- Never claim changes were applied — this MCP is strictly read-only. Before
  suggesting any QPS cut, check volume/spend protection (`simulate_qps_reduction`
  or `estimate_volume_at_risk`).
- Respect the user's conversion privacy choice: support Private Mode (join
  RTBcat delivery/spend locally with their own conversion data) and Shared Mode
  (conversions ingested into RTBcat via S2S/AppsFlyer/MMP/CSV).
"""

GLOSSARY_DOC = """\
# RTBcat Data Glossary (Plain English)

## Core Funnel Metrics
- **Bid Requests:** Total auction traffic Google sends your bidder. This is what
  consumes QPS and triggers Google's auto-throttle when wasted.
- **Reached Queries:** Bid requests that passed Google pretargeting and reached
  your bidder.
- **Impressions:** Auctions your bidder actually won and served.
- **Canonical Spend (`spend_micros`):** Official buyer-level daily spend from
  Google (`rtb_buyer_spend_daily`). Divide `spend_micros` by `1,000,000` for
  currency (e.g., `30670000` = `$30.67`).
- **Quality Score:** `100 * (1 - invalid / measured)` from buyer-reported
  measurement. Requires >=100 measured impressions and >=50% coverage; `null`
  means insufficient measurement evidence, not bad traffic.

## Built-in Optimization Engines
1. **QPS Waste & Risk Simulator:** `rtbcat_find_wasted_qps`,
   `rtbcat_compare_placement_efficiency`, `rtbcat_simulate_qps_reduction`,
   `rtbcat_estimate_volume_at_risk`. Finds geos/publishers burning QPS with low
   win share and models safe cuts (99% impression/spend retention by default).
2. **Inventory Expansion:** `rtbcat_get_inventory_daily`,
   `rtbcat_discover_similar_inventory`, `rtbcat_find_high_value_inventory`.
   Surfaces top-spending/converting apps, CTV, and domains plus similar supply.
3. **Creative & Size Bottlenecks:** `rtbcat_find_delivery_bottlenecks`,
   `rtbcat_find_underperforming_creatives`, `rtbcat_simulate_creative_size_expansion`.
4. **Before/After Proof:** `rtbcat_list_approved_changes`,
   `rtbcat_measure_change_impact`, `rtbcat_detect_performance_regression`,
   `rtbcat_recommend_rollback`.
5. **Coverage & Trust Guardrails:** `rtbcat_get_data_coverage`,
   `rtbcat_identify_missing_data`, `rtbcat_get_conversion_tracking_status`.

## Inventory Grains & Join Keys
Use **one grain at a time** — never add totals across grains.
- `app`: `metric_date`, `billing_id`, `property_id` (app_id)
- `app_country`: `metric_date`, `billing_id`, `property_id`, `country`
- `app_size`: `metric_date`, `billing_id`, `property_id`, `creative_size`, `ad_format`
- `app_creative`: `metric_date`, `billing_id`, `property_id`, `creative_id`, `creative_size`, `ad_format`
- `web`: `metric_date`, `billing_id`, `property_id` (domain), `publisher_id`
- `placement`: `metric_date`, `billing_id`, `property_id`, `creative_id`, `publisher_id`, `placement_id`, `country`, `ad_format`
"""

QUICKSTART_DOC = """\
# RTBcat MCP Calm Quickstart (First 3 Steps)

Run **one step at a time** so answers stay short and actionable:

1. **Health & Data Check (30 sec)**
   - Tool: `rtbcat_get_data_coverage`
   - Ask: *"Check data coverage for buyer `<buyer_id>`. Give me 5 short bullets max: what is live, what is missing, and whether spend is reconciled."*

2. **Cut Wasted QPS (Opens Google Auto-Throttle)**
   - Tools: `rtbcat_find_wasted_qps` -> `rtbcat_simulate_qps_reduction`
   - Ask: *"Find the top 3 wasted QPS segments for buyer `<buyer_id>` in a 3-row table, then simulate a safe 10% cut on #1."*

3. **Buy More of What Works (Spend & Conversions)**
   - Tools: `rtbcat_get_inventory_daily` -> `rtbcat_discover_similar_inventory`
   - Ask: *"Show my top 5 apps by spend for `<date>` in a table, then find 5 similar apps to test."*

Works with any MCP-compatible AI: local AIs (Ollama, LM Studio, local agents),
Claude Desktop, Claude Code, Cursor, Gemini, and Claude.ai Web.
"""

CONVERSION_MODES_DOC = """\
# Two Conversion-Data Modes (Client Choice)

## Option A — Private Conversions (Default, Zero Data Shared)
Keep all conversion data inside your own database, warehouse, or local CSV.
1. Pull reconciled delivery and spend from RTBcat MCP (`rtbcat_get_daily_spend`
   or `rtbcat_get_inventory_daily` at `app`, `app_country`, `app_creative`, or `web`).
   Use `min_spend_micros`, `property_ids` (up to 100 app IDs/domains), `country`,
   and `limit` (up to 500) to pull relevant rows in 1-2 calls instead of paging.
2. Join locally inside your own environment or local AI on canonical keys:
   `buyer_id`, `metric_date`, `billing_id`, `property_id` (app_id or domain),
   and optionally `country` or `creative_id`.
3. No conversion rows, device IDs, or private CPA targets ever leave your stack.

## Option B — Shared Conversion Pipeline (In RTBcat DB)
Connect your MMP or S2S postbacks so RTBcat MCP optimizes directly on QPS +
spend + conversions:
- Supported endpoints: AppsFlyer, Adjust, Branch, RedTrack, Voluum, Generic S2S,
  Pixel, and CSV upload (`/conversions/...` or `/api/agent/v1/evidence/...`).
- Read aggregate S2S/AppsFlyer conversions directly with
  `rtbcat_get_conversion_aggregates` (works even without bidder click-log uploads)
  and check ingestion health with `rtbcat_get_conversion_tracking_status`.
"""

PLAYBOOKS_SUMMARY = """\
# Built-in RTBcat MCP Playbooks

Invoke any of these MCP prompts (or ask your AI to follow them):
1. `daily_briefing` — Calm 5-bullet account check (coverage, spend, anomalies, top next action).
2. `qps_waste_audit` — Top 3 wasted QPS leaks (geo or publisher) + safe cut simulation.
3. `expand_winning_apps` — Top 5 winning apps/CTV + top 5 similar inventory candidates.
4. `private_conversion_join` — Step-by-step local join with your private conversion CSV/DB.
5. `before_after_check` — Measure before/after impact and regression check on an applied QPS change.
"""

GUIDE_TOPICS: dict[GuideTopic, str] = {
    "overview": (
        QUICKSTART_DOC.strip()
        + "\n\n---\n\n"
        + PLAYBOOKS_SUMMARY.strip()
        + "\n\nUse `rtbcat_get_guide` with `topic='glossary'` or "
        "`topic='conversion_modes'` for metric definitions or private vs. shared conversion setup."
    ),
    "quickstart": QUICKSTART_DOC.strip(),
    "glossary": GLOSSARY_DOC.strip(),
    "playbooks": PLAYBOOKS_SUMMARY.strip(),
    "conversion_modes": CONVERSION_MODES_DOC.strip(),
}


def register_guidance(server: MCPServer) -> None:
    """Register built-in playbooks (prompts), docs (resources), and guide tool."""

    @server.resource(
        "rtbcat://docs/glossary",
        name="rtbcat_glossary",
        title="RTBcat Data Glossary",
        description="Plain-English definitions of RTBcat metrics, engines, and join keys.",
        mime_type="text/markdown",
    )
    def glossary_resource() -> str:
        return GLOSSARY_DOC

    @server.resource(
        "rtbcat://docs/quickstart",
        name="rtbcat_quickstart",
        title="RTBcat Calm Quickstart",
        description="Calm 3-step starting workflow for cloud and local AI clients.",
        mime_type="text/markdown",
    )
    def quickstart_resource() -> str:
        return QUICKSTART_DOC

    @server.resource(
        "rtbcat://docs/conversion-modes",
        name="rtbcat_conversion_modes",
        title="Private vs Shared Conversion Modes",
        description="How to keep conversions private (local join) or connect S2S/AppsFlyer to RTBcat.",
        mime_type="text/markdown",
    )
    def conversion_modes_resource() -> str:
        return CONVERSION_MODES_DOC

    @server.prompt(
        name="daily_briefing",
        title="Calm Daily Briefing",
        description="5-bullet account check: data coverage, canonical spend, anomalies, and one next action.",
    )
    def daily_briefing(buyer_id: str = "") -> str:
        target = f"buyer `{buyer_id}`" if buyer_id.strip() else "the granted buyer (call `rtbcat_list_buyers` first if needed)"
        return (
            f"Run a calm daily briefing for {target}.\n"
            "1. Call `rtbcat_get_data_coverage` and `rtbcat_get_daily_spend` (last 7 completed UTC days).\n"
            "2. Reply in at most 5 short bullets: data freshness, total spend (formatted as currency), "
            "any missing reports or conversion gaps, and the single highest-impact next step.\n"
            "Do not dump raw JSON or call extra tools unless asked."
        )

    @server.prompt(
        name="qps_waste_audit",
        title="QPS Waste Audit",
        description="Find the top 3 wasted QPS leaks to open Google auto-throttle and simulate a safe cut.",
    )
    def qps_waste_audit(buyer_id: str = "", dimension: str = "geo") -> str:
        dim = "publisher" if dimension.strip().lower() == "publisher" else "geo"
        target = f"buyer `{buyer_id}`" if buyer_id.strip() else "the granted buyer (call `rtbcat_list_buyers` first if needed)"
        return (
            f"Run a calm QPS waste audit for {target} on dimension `{dim}`.\n"
            f"1. Call `rtbcat_find_wasted_qps` with `dimension=\"{dim}\"`.\n"
            "2. Present only the top 3 segments in a compact table (Segment, Bid Request Share, Impression Share, QPS Waste Signal).\n"
            "3. Call `rtbcat_simulate_qps_reduction` (percent=10, retain_pct=99) on the #1 segment.\n"
            "4. End with 2 short sentences: expected QPS freed and whether volume/spend stays protected. Never claim any change was applied."
        )

    @server.prompt(
        name="expand_winning_apps",
        title="Expand Winning Apps & CTV",
        description="Show top 5 spending apps/CTV and find 5 similar properties to buy more of.",
    )
    def expand_winning_apps(
        buyer_id: str = "",
        start_date: str = "",
        end_date: str = "",
    ) -> str:
        target = f"buyer `{buyer_id}`" if buyer_id.strip() else "the granted buyer (call `rtbcat_list_buyers` first if needed)"
        window = (
            f"from {start_date} to {end_date}"
            if start_date.strip() and end_date.strip()
            else "for the latest complete day (check `rtbcat_get_daily_spend` first if unsure)"
        )
        return (
            f"Find winning inventory and expansion candidates for {target} {window}.\n"
            "1. Call `rtbcat_get_inventory_daily` (`grain=\"app\"`) and show only the top 5 apps by spend in a table (App, Property ID, Spend, Reached Queries, Impressions).\n"
            "2. Call `rtbcat_discover_similar_inventory` (`grain=\"app\"`) and show only the top 5 similar candidates in a second compact table.\n"
            "3. Add at most 3 short bullets on what to test next. No raw JSON."
        )

    @server.prompt(
        name="private_conversion_join",
        title="Private Conversion Join",
        description="Join RTBcat delivery/spend locally with private conversion data without uploading outcomes.",
    )
    def private_conversion_join(buyer_id: str = "", grain: str = "app") -> str:
        selected_grain = grain.strip() or "app"
        target = f"buyer `{buyer_id}`" if buyer_id.strip() else "the granted buyer (call `rtbcat_list_buyers` first if needed)"
        return (
            f"Help the user join RTBcat delivery/spend for {target} with their PRIVATE local conversion data at grain `{selected_grain}`.\n"
            "1. Do NOT ask the user to upload conversions to RTBcat.\n"
            f"2. Call `rtbcat_get_inventory_daily` (`grain=\"{selected_grain}\"`, using `property_ids` for the user's converting apps or `min_spend_micros` + `limit=250` to avoid slow paging) for the requested window and confirm the exact join keys (`metric_date`, `billing_id`, `property_id`, plus grain-specific keys).\n"
            "3. Compute CPA = total spend / total conversions (never average daily CPAs) and summarize the top 5 winners and top 5 high-spend/zero-conversion leaks in compact tables."
        )

    @server.prompt(
        name="before_after_check",
        title="Before/After Change Impact",
        description="Verify whether an applied QPS change improved efficiency or caused a regression.",
    )
    def before_after_check(buyer_id: str = "", proposal_id: str = "") -> str:
        target = f"buyer `{buyer_id}`" if buyer_id.strip() else "the granted buyer (call `rtbcat_list_buyers` first if needed)"
        if proposal_id.strip():
            step1 = f"1. Call `rtbcat_measure_change_impact` and `rtbcat_detect_performance_regression` for proposal `{proposal_id}`.\n"
        else:
            step1 = (
                "1. Call `rtbcat_list_approved_changes` to find applied proposals, then run "
                "`rtbcat_measure_change_impact` and `rtbcat_detect_performance_regression` on the most recent applied proposal.\n"
            )
        return (
            f"Run a calm before/after impact check for {target}.\n"
            + step1
            + "2. Reply with a 4-line summary: change date, QPS/request delta, impression & spend retention vs floor, and keep/review/rollback recommendation."
        )

    @server.tool(
        name="rtbcat_get_guide",
        description=(
            "Read only. Return RTBcat's calm quickstart, metric glossary, built-in playbooks, "
            "or private vs shared conversion guide. No API call; works with all local and cloud AI clients."
        ),
        structured_output=False,
    )
    async def get_guide(topic: GuideTopic = "overview") -> str:
        return GUIDE_TOPICS[topic]
