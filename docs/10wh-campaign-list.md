# 10WH campaign list membership batching

The dashboard calls `GET /campaigns?include_performance=false`. For 100 populated
campaigns, the old endpoint issued one campaign query plus a membership query and
a disapproval query per campaign: **201 serial queries**. The new path reads
membership and disapproval flags together for only the listed IDs: **2 queries**,
a 100.5× reduction in query count. Each membership batch contains at most 100
unique campaign IDs, and an empty campaign list adds no query.

The change retains the existing campaign selection SQL, updated-at ordering,
100-campaign default page, seat/status/buyer filters, and authorization before
service access. Empty/missing campaigns have empty creative lists and zero
counts. SQL groups creative IDs into arrays and counts matching disapproval flags,
returning at most one row per requested campaign. A left join retains orphan
assignments for unscoped callers; buyer scope
still requires an exact matching creative owner. SQL `IS NOT NULL` semantics for
disapproval/restriction JSON are retained, including empty arrays, empty objects,
and JSON literal null. Creative ID ordering remains unspecified as in the old
SQL; parity comparisons normalize those arrays while preserving campaign order.

Performance and country methods are unchanged. Metric source precedence, zero
and null values, and per-campaign metric queries are preserved. This change
introduces no batch read of `rtb_daily`.

## Measurement method

The benchmark loads the actual repository and service source from baseline
`b925eea359fc44976354c99bd1ab0b08b3748e51` and the fixed working tree. It compiles
the actual list endpoint and its Pydantic response models, replacing only app
startup/dependency wiring and the query boundary. Both revisions execute their
unmodified SQL against the same real PostgreSQL TEMP-table fixtures on a local
Unix socket. It checks normalized full-response equality for every sample.

Each case runs three times per revision with alternating before/after order.
The table reports medians; raw samples, Python process CPU, versions and source
SHA-256 hashes are in `10wh-campaign-list-results.json`. Setup, imports, and
comparison normalization are outside the timers. Pydantic response construction
and model serialization are inside. Artificial query delays model added serial
round-trip latency; scheduler delay can increase observed elapsed time.

This is a disposable local PostgreSQL benchmark, **not production latency**.
It uses a persistent connection and excludes the real database adapter's fresh
connection/thread-executor overhead. It bypasses real authorization dependencies
and HTTP transport, and does not emulate old devices, browser rendering, mobile
networks or an HTTP client disconnect. Benchmark metric tables are empty; the
regression tests separately seed overlapping RTB/config/performance facts to
check the existing metric precedence and null behavior.

## Results

| Case | Serial SQL calls before → after | Median before (ms) | Median after (ms) | Speedup |
| --- | ---: | ---: | ---: | ---: |
| empty | 1 → 1 | 0.273 | 0.320 | 0.85× |
| single | 3 → 2 | 1.446 | 1.577 | 0.92× |
| dashboard_100 | 201 → 2 | 188.175 | 11.909 | 15.80× |
| dashboard_100_1ms | 201 → 2 | 581.026 | 8.291 | 70.08× |
| dashboard_100_10ms | 201 → 2 | 3311.805 | 56.020 | 59.12× |
| huge_account_10000 | 201 → 2 | 595.786 | 56.466 | 10.55× |
| huge_membership_100000 | 201 → 2 | 7917.808 | 855.782 | 9.25× |
| performance_100_1ms | 301 → 102 | 1595.504 | 513.948 | 3.10× |
| country_100_1ms | 401 → 202 | 1217.653 | 481.180 | 2.53× |

The grouped SQL returns one membership array/count per campaign, avoiding a
Python result dictionary per assignment. At 100,000 assignments, peak traced
Python allocations fell from **16.67 MiB to 7.18 MiB** (57% lower). This is a
separate pass excluded from timings, and measures Python allocations rather than
total RSS or PostgreSQL memory.

The separate real `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` for that fixture
reports a whole-page hash aggregate producing 100 rows from a 100,000-row join.
Its aggregate node reports **4,888 kB** peak memory; the join's hash-build node
reports **6,858 kB**. Both used one batch, with zero reported disk usage/temp
block spill. The legacy representative single-campaign membership statement
returns 1,000 rows and reports a 56 kB hash build; the old endpoint repeats that
query for each campaign and separately counts disapprovals. These are per-node
figures from different statement scopes, not process RSS, a summed peak, or a
production memory bound. Grouping reduces Python allocation while increasing
per-statement PostgreSQL state. The full plans are committed in the results JSON.

The dashboard 100-campaign cases meet the 10× threshold in these fixtures.
Empty/single-campaign, assignment-heavy, and performance/country-enabled cases
do not. The 10,000-campaign case measured 10.55× in this run, versus 7.87× in the
prior run, so a repeatable 10× win for huge-account selection is not established.
Scheduling noise is visible in the raw samples; no confidence interval or
production extrapolation is claimed.

## Reproduce

Use project runtime requirements plus pytest/pytest-asyncio in an isolated
virtual environment. Start a disposable PostgreSQL instance listening only on a
Unix socket under `/tmp`; the harness rejects other host locations. For example,
with PostgreSQL binaries on PATH, as a non-root user:

```bash
TASK_PG_DATA=$(mktemp -d /tmp/10wh-campaign-data.XXXXXX)
TASK_PG_SOCKET=$(mktemp -d /tmp/10wh-campaign-socket.XXXXXX)
initdb -D "$TASK_PG_DATA" --auth=trust
pg_ctl -D "$TASK_PG_DATA" -l "$TASK_PG_DATA/postgres.log" -o "-k $TASK_PG_SOCKET -p 55438 -c listen_addresses=''" start
TASK_PG_DSN="postgresql:///postgres?host=$TASK_PG_SOCKET&port=55438"
python scripts/benchmark_campaign_list.py --dsn "$TASK_PG_DSN" --repeats 3 --measure-memory --output /tmp/campaign-list-results.json
TENWH_TEST_POSTGRES_DSN="$TASK_PG_DSN" python -m pytest -q tests/test_campaign_list_batch.py tests/test_campaign_performance_repo.py tests/test_campaigns_exception_passthrough.py tests/test_campaigns_router_exception_observability.py tests/test_campaign_cluster_naming.py tests/test_auth_guardrails_static.py tests/test_response_model_regressions.py
pg_ctl -D "$TASK_PG_DATA" stop
```

The baseline commit must be available in the local git history. `--baseline`
and `--fixed` accept alternative git revisions; omitting `--fixed` reads the
working tree. Each fixture connection creates only TEMP tables, which disappear
when it closes. No application DSN is read. Integration tests skip unless the
explicit `TENWH_TEST_POSTGRES_DSN` is set; normal empty/batching/scope/failure/
cancellation/authorization unit tests do not need PostgreSQL.

## Validation and risk

**60 tests passed** with real PostgreSQL fixtures enabled. Coverage includes
0/1/100/10,000 campaigns; campaign order/page/filter behavior; buyer, null-owner,
orphan and JSON edge cases; deduplication and 251 IDs across three real SQL
batches; all optional-metric flag combinations; metric period/precedence/null
parity; authorization before service access; simulated failures at both query
boundaries; a physically closed local PostgreSQL connection; and cancellation
without starting remaining batches. A dropped boundary query returns the
existing HTTP 500 behavior without retries or a partial response. Cancellation
of an await does not prove termination of an already running database query.

Candidate priority is high for dashboard pages with many small campaigns.
Functional risk is low: read-only, no schema migration, and unchanged selection,
authorization and metric code. Operational risk remains medium for campaigns
with very many creatives: the batch bounds campaign IDs, **not assignment
count**. Grouping reduces Python allocations but PostgreSQL builds a page-wide
join/aggregate and membership arrays. Its memory requirements and plans depend
on cardinality and statistics; the local plan is not a production bound. Response
payload size and result memory still scale with creative fanout. The grouped
version is retained because it improves runtime in the measured dashboard cases
and removes the Python peak-memory regression. This is not a 10× claim for every
account size, membership size or metric flag.
