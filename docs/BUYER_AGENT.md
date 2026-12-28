# Buyer agent runbook

Goal: grow qualified conversions while protecting volume. Treat spend as evidence of demand. Never infer profit, fraud, lift or recoverable QPS from spend or win rate alone.

## Connect and verify

1. Use a checkout that includes migration 079 and the matching API and MCP releases. Check tool names at runtime. The HTTP endpoint is `https://mcp.rtb.cat/mcp`. The MCP adapter only reads. Never send an upload credential to it.
2. A platform administrator uses **Admin → Agent tokens** or the [issuance API](AGENT_API.md) to issue a short-lived token for one explicitly selected buyer and a user with seat access. Require `agent:stats:read` and `agent:creative-performance:read`. Add `agent:creatives:read` for search, `agent:assets:read` for asset links or `agent:publishers:read` for live seller research as needed. Store the one-time value in the client secret store as `RTBCAT_AGENT_TOKEN`. Never paste credentials in prompts, CLI arguments, logs or files.
3. From the checkout root in a Python 3.12+ virtual environment, inject the secret into the process and run the following. Set `BUYER` to the assigned seat ID. Keep IDs as strings.

```sh
python -m pip install -r requirements-mcp.txt
python -m integrations.pilot.agent config
python -m integrations.pilot.agent check "$BUYER"
```

The first agent command prints a local stdio configuration without credentials. Configure the host to supply the environment variable to that process. Direct HTTP clients can instead inject the token as a Bearer header. The check initializes MCP, verifies discovery and a single active hard-scoped buyer, then reads spend and coverage for the last seven completed UTC days. It stops on a wider or mismatched seat. A connected agent can still have missing data. A 401 calls for checking expiry and revocation. A 403 calls for checking scopes and current seat grants. Do not broaden the token as a workaround. Rotate by testing a replacement, switching the secret and revoking the old token.

## Choose a data path

**Private by default.** Run the join inside the buyer's environment with an approved local process. No outcomes, device IDs, prompts containing private rows or local DB credentials need to go to RTBcat. Local agent hosting and model retention are the buyer's decision. Skip all upload steps. For a delivery-only review, jump to the final section.

**Shared evidence.** Use the import path only with the buyer's consent. The bidder exports a stable opaque ID per click, propagates it to the conversion tracker and supplies the click log. Google aggregate reports cannot generate that ID. Use exactly one event source for a given outcome. Never duplicate a provider feed via CSV.

## Private joins

Use explicit start and end dates, inclusive UTC, 1–90 days. Choose mature acquisition cohorts. Set `START` and `END` locally. Store exports in a private directory outside version control.

```sh
umask 077
python -m integrations.pilot.agent check "$BUYER" --start "$START" --end "$END" --export spend > "$PRIVATE_DIR/daily.json"
python integrations/pilot/private_review.py "$PRIVATE_DIR/daily.json" "$PRIVATE_DIR/outcomes.csv" "$BUYER"
python -m integrations.pilot.agent check "$BUYER" --start "$START" --end "$END" --export app_creative > "$PRIVATE_DIR/inventory.json"
```

- **Daily spend** comes from `rtbcat_get_daily_spend`. Join `rows[].buyer_account_id` and `metric_date` to local `buyer_id` and `acquisition_date_utc`. Use `buyer.currency` and `spend_micros / 1,000,000`. Require `source_status=present` for every day. The offline script expects a CSV header `buyer_id,acquisition_date_utc,qualified_conversions,mature` and exactly one row per day, with nonnegative counts, explicit genuine zeros and `mature=true`. Use one consistent buyer-wide definition. Do not use total buyer spend as campaign cost.
- **Inventory** comes from `rtbcat_get_inventory_daily`. The CLI follows `next_offset` until null and retries a rate-limited page up to three times. Split large windows if throttling persists. Read `buyer_id`, `grain`, `currency` from the envelope. Each row key includes `metric_date`, `billing_id`, `inventory_type` and `property_id` plus the dimensions below. Never add totals across grains. Store IDs as text and dates as ISO dates. Preserve the source's country and size codes. Blank keys in the local SQL example represent absent dimensions only.
- **Campaigns** use `rtbcat_list_campaigns` and `rtbcat_get_campaign_goals`. Billing ID identifies a pretargeting configuration. For local campaign CPA use an unambiguous buyer + creative + effective date mapping. Split costs only if a verified allocation is available. Check currency, scope, event, acquisition window and attribution maturity before dividing cost by count. A current creative assignment may differ from historical ownership.

| Grain | Property | Additional key fields |
|---|---|---|
| app | app ID | none |
| app_country | app ID | country |
| app_size | app ID | creative_size, ad_format |
| app_creative | app ID | creative_id, creative_size, ad_format |
| web | publisher domain | publisher_id where present |
| placement | bidder app ID or domain | creative_id, publisher_id, placement_id, country, ad_format |

Google rows without an identifiable property are excluded. Native reports can be partial. A missing canonical day or allocation above 101% of that day's buyer spend suppresses native cost. Buyer CSV amounts are self-reported. Reconcile any proposed budget against canonical spend. Reached queries and bid requests are different counters. Missing spend or matches must stay unknown.

PostgreSQL example using [private_join.sql](../integrations/pilot/private_join.sql) in a single private connection. It creates temporary objects only. Bind the full JSON export as one parameter. Preaggregate one qualified event definition locally to its exact delivery key, including zero rows for verified mature zeros. Run separately for each grain and event definition. Reject missing dates, overlapping exports and local outcomes without delivery before calculating totals.

```sql
-- psycopg binding, pass (json_text,) as parameters
INSERT INTO delivery_export VALUES (%s::jsonb);
-- Load local_goals from the buyer database at the declared primary key.
SELECT status, count(*) FROM local_delivery_review GROUP BY status;
SELECT buyer_id, currency, grain, billing_id, property_id, placement_id,
       sum(cost) / nullif(sum(qualified),0) AS cpa, sum(qualified) AS volume
FROM local_delivery_review
GROUP BY 1,2,3,4,5,6
HAVING bool_and(status IN ('ready','zero_events'));
```

Use this example for a single selected buying context. Check the manager's daily floor at campaign level on a complete calendar. CPA is total cost divided by total qualified conversions. Never average daily CPAs. A zero denominator leaves CPA undefined.

## Optional evidence import

An administrator issues a **different** token with only `agent:evidence:import`, a single explicit buyer and a seat administrator identity. Store it as `RTBCAT_IMPORT_TOKEN` only in the uploader. For an edge with Basic Auth, inject `RTBCAT_EDGE_USER` and `RTBCAT_EDGE_PASSWORD`. Default API origin is `https://scan.rtb.cat`. Override `RTBCAT_API_ORIGIN` only for a trusted HTTPS deployment. The API checks current admin access on every request.

Use UTF-8 CSV with exact column names, ≤2,000 rows and ≤2,000,000 bytes per request. Keep values free of surrounding whitespace. Use timezone-aware timestamps. Do not include user IDs, device IDs, URLs with query strings or extra columns. The [example files](../integrations/pilot/examples/) contain synthetic rows. Replace them with authorized input and current dates. The uploader enforces raw retention for clicks and events and summary retention for placements. Cleanup removes expired click keys even from retained conversion records. Confirm retention is long enough for the full attribution window. Never submit examples to a live buyer.

| Kind | Required columns | Optional columns |
|---|---|---|
| clicks | buyer_id, click_id, click_ts, billing_id, creative_id | publisher_id, country, app_id or domain, placement_id, ad_format |
| conversions | buyer_id, event_id, event_ts, click_id, event_type, attribution_type | fraud_status, event_value and currency together, creative_id, billing_id |
| placements | buyer_id, metric_date, billing_id, creative_id, publisher_id, inventory_type, property_id, placement_id, country, ad_format, requests, impressions, spend_micros | measured_impressions and invalid_impressions together |

- Use one immutable row per buyer + click. A placement is an actual slot ID such as a tag ID. To match a slot supply every optional click dimension and exactly one property. `inventory_type` is `app` or `web`. Submit one complete daily total per placement key in buyer currency micros. Counts must satisfy invalid ≤ measured ≤ impressions ≤ requests. Omit measurement fields when unavailable.
- Conversion uniqueness is buyer + source + event ID. This uploader uses `manual_csv`. Supply `last_click` only if verified, otherwise `unknown`. Allowed fraud values are `clean`, `unknown` (default), `suspected`, `confirmed_fraud`. Use a three-letter uppercase currency with a monetary value. Valid event types are install, open, registration, tutorial_complete, level_achieved, first_purchase, first_deposit, purchase, subscription, add_to_cart, checkout and custom.
- Existing [provider connectors](CONVERSION_CONNECTORS_SETUP_GUIDE.md) can supply conversions instead. Map the same stable click ID, buyer, event timestamp, event type and attribution type. For exact attribution send the single-seat upload token in the `X-CatScan-Agent-Token` header from a trusted server. Keep any configured provider signature or secret checks enabled. Never embed upload credentials in pixels, URLs or browser code. If the provider cannot set a private header, use a buyer-controlled server relay or the CSV path. Unbound legacy postbacks can appear in gross receipts but are ineligible for new exact matches. Request and payload buyer IDs must agree with the token. Confirm the binding with a test event before forwarding real data. An AppsFlyer user ID or a tracker campaign token cannot substitute for a unique click ID.

```sh
python -m integrations.pilot.agent upload "$BUYER" clicks "$PRIVATE_DIR/clicks.csv"
python -m integrations.pilot.agent upload "$BUYER" clicks "$PRIVATE_DIR/clicks.csv" --commit
```

Repeat the dry run and authorized commit for `placements` and optionally `conversions`. A dry run sends rows to the server and rolls the transaction back. It cannot see another dry run's uncommitted data. The HTTP contract is `POST /api/agent/v1/evidence/{buyer_id}/{kind}?commit=false`, `Content-Type: text/csv`. The CLI uses `X-CatScan-Agent-Token`. Inspect `new_rows`, `duplicates`, `committed` and aggregate `event_matches`. Exact repeats are safe. A conflicting key returns 409 and rolls back the batch. Correct the source or request an audited correction. Never generate new IDs to bypass a conflict.

Verify with `rtbcat_get_data_coverage` over the actual dates. Inspect `tracking.bidder_clicks`, `placement_rows`, events and exact matches by source. Coverage and reported event counts use UTC receipt event dates. Qualified outcomes, CPA, volume and risk use UTC click dates. Legacy exact matches without a recorded click date fall back to event date. Check both windows for delayed postbacks. Late clicks trigger reprocessing. An exact match requires the same buyer and click ID, no conflicting supplied creative, billing ID, publisher or click time, and an observed conversion within 720 hours following the click. Organic and view-through events cannot establish a click match. Only matching goals with eligible last-click events and clean or unknown fraud status count toward new placement outcomes. Confirm acceptance of unknown fraud with the manager. Fallback matches are diagnostic. Placement `matched_goal_events` uses click-day cohorts with complete slot keys and one current campaign mapping. Null means no confirmed matches. `click_window_closed` indicates elapsed time, never completeness. Manager windows that differ from 30 days require a separate local calculation.

## Review instruction for the buyer's agent

> Use only my assigned seat. Find ways to win more of the inventory I already buy and identify similar supply. Start with rtbcat_generate_optimization_plan. Protect the approved conversion event, target CPA and minimum daily volume per campaign. Inspect rtbcat_get_inventory_daily, rtbcat_discover_similar_inventory and rtbcat_get_publisher_quality. Compare individual slots inside each property. Identify the evidence missing for each conclusion. Use spend as buying intent when outcomes are unavailable. Prepare a short unsent campaign-manager email with the evidence, a capped holdout test, daily volume and cost stop rules. Never send it or change targeting or QPS.

Discovery selects the highest reported spend row for the chosen grain, optionally filtered by billing ID, creative or seed property. It returns observed alternatives in the same config and inventory type with matching available context. Shared publishers rank first, then spend. Compare candidate quality against the seed before proposing any test. This cannot discover unseen market supply or guarantee available headroom. The publisher score is the percentage of measured impressions reported valid. Require ≥100 measured and ≥50% coverage. Missing evidence yields null. An average can hide poor slots and unmeasured fraud. No score proves authenticity.

Estimate incremental CPA as incremental spend divided by incremental qualified conversions against a comparable holdout. Report the change in daily qualified volume alongside it. Avoid proposals that reduce a valuable campaign below its floor. Release of QPS is useful only when demand can be preserved or redirected. Every targeting and QPS action requires separate campaign-manager approval.
