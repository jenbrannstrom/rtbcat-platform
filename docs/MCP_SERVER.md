# RTBcat Read-Only MCP Server

The RTBcat MCP server is a stateless Streamable HTTP adapter over the
buyer-scoped `/agent/v1` API. It forwards the caller's own bearer credential on
every tool call. The MCP process has no database connection, service secret,
credential store, or credential-minting capability.

Start with the [buyer agent runbook](BUYER_AGENT.md) for a verified connection, private SQL joins, optional click and outcome imports, and a review prompt. This release defines 34 read tools. Check discovery against the installed version.

## Core tools

| Tool | Description and limits |
|---|---|
| `rtbcat_list_buyers` | Lists only buyers visible to the caller's token and seat grants. |
| `rtbcat_search_creatives` | Searches one buyer's creatives over an inclusive window of at most 90 days; pages contain at most 100 rows and opaque cursors must be returned unchanged. |
| `rtbcat_get_creative` | Returns buyer-checked creative detail and destination diagnostics; inaccessible and nonexistent creatives share the same not-found response. |
| `rtbcat_get_creative_asset` | Returns buyer-checked thumbnail, video, HTML, and native asset reference URLs only; it never fetches asset bytes. |
| `rtbcat_get_daily_spend` | Returns canonical buyer-grain daily spend for an inclusive window of at most 90 days, including explicit missing-date evidence. |
| `rtbcat_get_creative_performance` | Returns precomputed evidence for 1–100 creatives over an inclusive window of at most 90 days. |
| `rtbcat_investigate_config` | Investigates a billing configuration for up to 90 days. Requires both `agent:stats:read` and `agent:creative-performance:read`. |
| `rtbcat_check_data_quality` | Compares canonical buyer spend with creative allocation for one buyer over an inclusive window of at most 90 days. |
| `rtbcat_lookup_publisher` | Looks up live app/site ownership, declared managers, seller accounts and Google Marketplace contacts. Requires the separate `agent:publishers:read` scope. Source failures return explicit partial results. |

Every buyer argument is checked by the Agent API against both the token's hard
scope and the identity's seat grants. Creative-performance batches are rejected
as a whole if any requested creative is outside that buyer.

Publisher lookup is live metadata collection, not a precomputed analytics read.
It accepts an Android package ID, numeric Apple app ID, website domain, or an
explicit publisher/company name. Company-name results are search candidates.
Google credentials remain in the API process; the MCP adapter only forwards the
caller token. Existing tokens need explicit issuance with `agent:publishers:read`
to use this new tool. See [Publisher lookup](PUBLISHER_LOOKUP.md) for Google API
setup, source interpretation, limits, and the standalone CSV command.

Clicks are never available in creative evidence:
`rtbcat_get_creative_performance` always returns `clicks_available: false` and
`total_clicks: null`. Canonical daily-spend rows can contain buyer-grain clicks
from `rtb_buyer_spend_daily`; they are not creative-level clicks.

## Buying efficiency and conversion coverage

The 25 analysis tools below require both `agent:stats:read` and `agent:creative-performance:read`. They use the same buyer and current seat checks as the core tools. Each name below has the `rtbcat_` prefix. Start with `rtbcat_generate_optimization_plan` and a `buyer_id`. Omit both dates for the last 30 completed UTC days, or supply `start_date` and `end_date` for 1–90 inclusive days. The dashboard exposes the review under Creatives → Attribution readiness.

- **Inventory.** `get_inventory_daily` returns 50 rows at a time for a single grain. Choose `app`, `app_creative`, `app_country`, `app_size`, `web` or `placement`. `discover_similar_inventory` finds observed alternatives to a spend leader or `seed_property_id` with comparable context. `get_publisher_quality` reports measured validity separately from Google delivery. All three accept `offset` and return `next_offset`. The [field and join contract](BUYER_AGENT.md#private-joins) describes the dimensions and spend checks.
- **Coverage.** `get_conversion_tracking_status` accepts an optional buyer ID. Omit it to inspect up to 50 granted seats. It separates receipt attempts, rejected records, stored events, exact and fallback attribution, daily aggregates and the latest stored event. `get_data_coverage` and `identify_missing_data` add reconciliation, report gaps, click counts and app coverage. No recorded activity cannot distinguish absent tracking from requests that failed upstream.
- **Discovery.** `list_campaigns`, `get_campaign_goals` and `list_pretargeting_configs` return IDs and delivery evidence. Campaign and configuration listings page by 100 with `offset`. Current creative membership determines campaign attribution. Set each campaign's qualifying event, target CPA and daily floor in the dashboard.
- **Investigation.** `find_wasted_qps`, `compare_placement_efficiency` and `find_high_value_inventory` take `dimension` equal to `geo` or `publisher` and page by 50. `find_delivery_bottlenecks`, `find_underperforming_creatives` and `detect_anomalies` separate bidding, delivery, format and prior-period signals. Compare each dimension independently. Summing geography and publisher figures double counts traffic.
- **Simulation.** Use an observed `segment` ID and `percent` with `estimate_volume_at_risk` or `simulate_qps_reduction`. Add a distinct `destination` for `simulate_inventory_reallocation`. Reallocation moves the same request volume and frees zero QPS. `retain_pct` defaults to 99 for spend and impressions. Campaign floors are assessed on the weakest modeled day. Missing days or unmapped events leave protection unverified. `simulate_creative_size_expansion` compares the original with a configuration benchmark using `billing_id`, `creative_id` and `target_size`. All simulations assume stable historical rates. Check actual supply, budget and eligibility with the manager.
- **Decision.** `generate_optimization_plan` and `prepare_manager_approval` produce prioritized checks, protected inventory and an unsent email. Obtain manager approval for every targeting or QPS change. These tools have no send, approve or apply operation.
- **Follow-up.** `list_approved_changes` distinguishes queued QPS proposals from confirmed applications. Pass an applied `proposal_id` to `measure_change_impact`, `detect_performance_regression` or `recommend_rollback`. These take `days_each_side` from 1 to 45 and exclude the application date. The regression flag compares impression retention with `retain_pct`. Review the affected configuration's spend and matched outcomes alongside campaign-wide volume floors. Concurrent changes and attribution delays can explain differences.

Spend is reported in micros. Creative allocations must reconcile to canonical buyer spend within 1% each day. Geo and publisher allocation reports also check reconciliation. The new inventory tools return separate partial supply reports and buyer-provided amounts. Treat spend as evidence of buying intent when outcomes are missing. A high request share relative to impression share is a reason to investigate. Average QPS is computed from bid requests over the entire window. Reached queries measure another stage.

Qualified events require a matching campaign goal, an exact click-ID match, eligible last-click attribution for new click-log matches, and clean or unknown fraud status. Confirm the treatment of unknown fraud status with the manager. CPA uses reconciled spend per qualified event. ROAS requires every qualified purchase, first purchase or subscription to have a value in the seat currency. Confirm attribution maturity before interpreting these observed metrics.

The adapter calls `POST /agent/v1/optimization/{operation}` or `GET /agent/v1/conversion-coverage`. The API audits the read and returns aggregates without event payloads. Apply migrations through 079 before starting this release. The migration preserves the legacy conflict target. New physical event keys include buyer ID. Use `coalesce(provider_event_id,event_id)` for the original external ID in trusted internal reports. An old writer can continue recording receipts but has no buyer verification or timestamp provenance, so those rows cannot qualify automatically. Event-day receipts and click-day goals use different dates. Treat an open click window as provisional. The CSV unit and app grouping corrections apply to future imports and refreshes. Reprocess affected historical reports from source before trusting corrected historical allocations.

See the [fresh-agent acceptance test](MCP_AGENT_ACCEPTANCE.md) for the exact prompt, synthetic scenario, example email and reproducible integration check.

## Investigating a delivery alert

1. Call `rtbcat_investigate_config` with `buyer_id`, `billing_id`, `start_date` and `end_date`. Use the inclusive dates from the dashboard. The tool returns up to 50 creatives ranked by spend, plus separate lists of up to 25 sizes, countries and publishers. The account benchmark weights delivery by reached queries. Only actual bid requests measure endpoint traffic.
2. Repeat with `creative_id` to inspect one creative, including IDs outside the top 50. Check observed apps, conversion events, the campaign goal and reporting coverage. The app and placement lists are limited to 25 rows per section. Geo and publisher traffic totals are buyer-wide context. Never infer a creative’s publisher from a separate config total.
3. Protect the campaign’s daily volume floor when evaluating cost per qualifying event. Attribution can include estimated matches. Treat spend as a signal of intent when outcomes are missing. Unreconciled spend amounts, CPM and shares are withheld. An empty result means no observations in that scope.
4. Draft a manager email with the hypothesis, proposed test, protected inventory and stop conditions. Ask for missing conversion evidence, target CPA, volume floor and budget. Obtain explicit approval for every targeting or QPS change. The tool can neither send email nor modify traffic.

The API route is `GET /agent/v1/config-investigation`. Unsupported MCP arguments fail with JSON-RPC error `-32602`. Apply database migration 078 before deploying the API. Campaign goals are buyer-specific and editable by seat admins in the configuration’s creative review.

## Authentication and revocation

Use one per-identity `cat_agent_*` bearer token per client or workflow. Paste
the plaintext value returned at issuance into the MCP client's secret-aware
configuration and send it as `Authorization: Bearer ...`. The MCP server passes
that value through for the current request only; it does not mint, cache, store,
or log credentials.

A sudo user session issues credentials through `POST /agent/v1/tokens` (or
`/api/agent/v1/tokens` through the production edge). The request selects the
identity, buyer scope or `all_granted_buyers`, required read scopes, and expiry.
The plaintext credential is returned once. See [Agent API](AGENT_API.md) for
the complete issuance body and supported scopes.

Revoke a credential with a sudo user session through
`DELETE /agent/v1/tokens/{id}`. Revocation takes effect on the next tool call;
no MCP server restart is required. Replacing a revoked value in the client's
configuration is the only workstation-side rotation step.

## Configuration

Configuration is read once when the MCP process starts.

| Environment variable | Default | Meaning |
|---|---:|---|
| `CATSCAN_MCP_ENABLED` | off | Enables `/mcp` for `1`, `true`, `yes`, or `on` (case-insensitive). The process and `/health` remain available while disabled. |
| `RTBCAT_API_BASE_URL` | `http://api:8000` | Base URL for the Agent API. |
| `CATSCAN_MCP_PORT` | `8010` | Listener port. |
| `CATSCAN_MCP_RATE_LIMIT_PER_MINUTE` | `60` | In-process token-bucket capacity and per-minute refill rate for each hashed credential. |

`GET /health` is public and always returns HTTP 200 with
`{"enabled": true}` or `{"enabled": false}`. When disabled, `/mcp` returns
HTTP 503. This supports a healthy-container, dark-edge rollout.

## Spend safety

Creative search and creative-performance evidence uses allocated spend. When a
non-canonical provenance block contains an `allocation_status` other than
`reconciled`, the MCP result replaces every `*spend_micros` and
`avg_cpm_micros` field outside the allocation evidence with `null`, adds
`spend_figures_withheld: true`, and copies the untouched `allocation` block to
the result's top level. Spend rank, ordering, impressions, freshness,
`latest_complete_date`, and `missing_source_dates` remain available.

Reconciled evidence passes through unchanged. Canonical daily spend also passes
through unchanged when its allocation status is `not_applicable`, because its
spend comes directly from the canonical buyer-grain lane.

## Client configuration

For Grok Bot, follow [the setup and token-rotation guide](GROK_BOT.md). The
repository includes `integrations/grok/stdio_bridge.py` for clients that require a
command-based connector. Clients with Streamable HTTP support can connect directly.

The production endpoint is `https://mcp.rtb.cat/mcp` using Streamable HTTP.
Availability is governed by the deployment's kill switch
(`CATSCAN_MCP_ENABLED`); when it is off the endpoint returns HTTP 503 while
`/health` stays reachable.
Replace the placeholder with the per-identity value returned once by the token
endpoint, preferably through the client's supported secret substitution:

```json
{
  "mcpServers": {
    "rtbcat": {
      "type": "streamable-http",
      "url": "https://mcp.rtb.cat/mcp",
      "headers": {
        "Authorization": "Bearer <cat_agent_token_returned_once>"
      }
    }
  }
}
```
