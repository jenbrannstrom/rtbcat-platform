# Client agent acceptance test

This exercise used a disposable PostgreSQL database, a buyer-scoped token and the MCP server connected to the Agent API in process. The buyer, publishers, spend and outcomes are synthetic. No production traffic, client credentials or email delivery were used.

## Instruction given to a fresh agent

> Analyze my last 30 days of advertising activity. Find opportunities to reduce wasted QPS, improve effective ad spend and increase qualified conversion volume. Investigate the underlying causes, quantify the potential benefits, explain what data is missing, and prepare a prioritized email for my campaign manager. Do not make any changes.

The agent received the tool interface and no prior analysis. It could see only the Coastal Demo buyer. The review covered November 27 through December 26, 2026. The fixture generates equivalent dates relative to the day it runs.

## What the agent found

The buyer spent $3,000 across 300 million requests, six million bids and 600,000 impressions. The campaign recorded 300 matched purchases at $10 each against a $9 target. It averaged ten purchases per day with a daily floor of nine.

Coast had 80% of requests and just 5% of impressions. It also accounted for 240 purchases at $7.50 each. Valley had 60 purchases at $20 each. Both recorded one purchase per million requests. The agent protected Coast and identified the tradeoff between impression delivery and acquisition efficiency. Country and publisher views describe overlapping traffic.

The agent identified a drop in delivery around a recorded QPS change. It requested pacing, auction loss, placement and attribution evidence before drawing a causal conclusion. It prepared a draft and took no action.

## Manager email distilled from the agent review

**Subject — Protect Coast purchases and investigate lost delivery**

Hi,

We spent $3,000 last month at $10 per purchase. Our target is $9 and we need to keep at least nine purchases per day.

1. **Protect Coast.** A 5% traffic cut could free 4.63 QPS while risking 12 purchases, $90 of spend and 1,500 impressions over 30 days. Please keep this inventory available while we investigate the low impression rate.
2. **Check the last cap change.** Impressions fell about 9% in equal windows around the change. Please share hourly pacing, cap utilization, auction losses and eligible sizes. We need that evidence before considering a rollback.
3. **Test one change at a time.** Moving $12 from Valley to Coast at historical costs would imply roughly one additional purchase, with an estimated loss of 5,500 impressions and a need for 0.39 more QPS. Can we test that with a holdout and a fixed total budget? A separate size test could keep the original creative running alongside a 320 × 50 version.

Please confirm the purchase definition, attribution delay, fraud rules, margin and minimum delivery. We need explicit approval for each targeting or QPS change. Stop a test if volume falls below the floor or the agreed CPA or delivery guardrails fail.

## Second fresh session with the feed removed

A second agent received exactly the same prompt against a separate copy of the test buyer with conversion events, attribution, aggregates and campaign goals removed. It flagged the queued 120 to 115 QPS reduction for manager review. It traced the delivery decline to the period after bidding, asked for auction and pacing evidence, and correctly withheld CPA, ROAS and conversion lift.

Its draft described a conditional, budget-neutral test moving $18 from Coast to Valley. Historical delivery rates suggested 8,250 additional impressions and 0.58 fewer average QPS. The agent required tracking and a holdout before proceeding.

**Why that condition matters.** Using the outcomes hidden from the second agent, $18 at Coast's observed CPA buys 2.4 purchases and $18 at Valley's buys 0.9. The same scenario that improved delivery would lose an estimated 1.5 purchases at those rates. This is a synthetic counterexample to treating impression efficiency as a performance objective. Neither session changed traffic or sent a message.

## Follow-up checks

The automated test exercises every analysis operation. The [buyer workflow test](../tests/test_buyer_inventory.py) also covers credential revocation, CSV replay, late clicks, placement scoring, SDK onboarding and private joins. It verifies that a 20% Coast cut projects a low of 8.4 purchases per day, below the protected floor. The test checks 1.8× ROAS when every qualified purchase has a same-currency value and verifies that mixed currencies suppress ROAS. It also covers missing conversion activity, offsetting daily cost errors, a queued proposal that must remain unmeasurable, an out-of-scope buyer, and rejection of a send request.

Run `python -m pytest -q tests/test_agent_optimization.py` in the repository's Python environment. Set `RTBCAT_SQL_TEST_DSN` to a dedicated disposable PostgreSQL service with a database named `rtbcat_query_tests` and permission to create a sibling database. The integration test migrates and removes that sibling. Without the variable, the PostgreSQL case is skipped. The fixture lives in `tests/fixtures/agent_review.sql`.

Production coverage must be checked separately. Without a recorded feed, the agent can investigate delivery and spend but cannot estimate real CPA improvements or promise conversion lift.
