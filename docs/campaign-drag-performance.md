# Campaign drag grouping performance

The campaigns page used to scan campaign memberships separately for every
selected creative, allocating `creative_ids.map(String)` arrays on each scan.
Large multi-select drops could block the main thread before the first mutation.
Both existing-campaign and new-campaign drops now resolve selected IDs in one
membership scan, then group the original payload in selection order.

The temporary index contains only selected IDs. Time is linear in campaign count,
memberships, and selection, with early exit when all selected IDs are found.
Additional index space is O(unique selection). A single-item drag keeps the original native
`map`/`includes` lookup without building an index. There is no persistent cache
to invalidate when the account or campaign memberships change.

## Reproduce

Use Node 22 or newer and install the dashboard lockfile dependencies locally:

```sh
cd dashboard
npm ci
npm run bench:campaign-drag > /tmp/campaign-drag-results.json
node --jitless --expose-gc benchmarks/campaign-drag.mjs --quick > /tmp/campaign-drag-jitless-results.json
./node_modules/.bin/vitest run
./node_modules/.bin/tsc --noEmit --incremental false
```

Run benchmark processes sequentially, without other local checks running.
The benchmark extracts the **actual old grouping block** from
`dashboard/src/app/campaigns/page.tsx` at commit
`b925eea359fc44976354c99bd1ab0b08b3748e51` using `git show`, and transpiles
the **current production helper** with the same ES2017 target as the dashboard.
That baseline commit must be present in the local Git history. The script asserts
ordered `Map` output parity for every case before timing. Setup, transpilation,
parity checks, and heap sampling are outside timed sections. It warms both
implementations and alternates measurement order, reporting all samples and
their median without removing outliers.

## Measurements

Measured 2026-12-25T21:33:42.189Z on AMD EPYC-Genoa Processor, Linux x64,
Node v22.16.0, with 1 available CPUs on a shared host. The normal and
interpreter-only runs were sequential, after local tests/typecheck/lint completed.
All 24 benchmark cases passed ordered output parity. Raw samples and heap deltas:
[campaign-drag.results.json](../dashboard/benchmarks/campaign-drag.results.json)
and [campaign-drag.jitless.results.json](../dashboard/benchmarks/campaign-drag.jitless.results.json).

Early selections use the first IDs; late selections use the final IDs in reverse
order; spread selections sample evenly across the account; missing IDs lie outside
the account. Selection payloads are strings. Normal runtime medians:

| Campaigns × creatives | Selected | Distribution | Membership IDs | Before ms | After ms | Speedup |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| 10 × 100 | 1 | early | string | 0.00252 | 0.00239 | 1.06× |
| 100 × 100 | 100 | early | string | 0.24738 | 0.04874 | 5.08× |
| 100 × 1000 | 1000 | early | string | 11.57951 | 0.21045 | 55.02× |
| 10 × 100 | 1 | spread | string | 0.00097 | 0.00097 | 1.01× |
| 100 × 100 | 100 | spread | string | 10.16567 | 0.34552 | 29.42× |
| 100 × 1000 | 1000 | spread | string | 1091.55001 | 4.38087 | 249.16× |
| 10 × 100 | 1 | late | string | 0.00786 | 0.01130 | 0.70× |
| 100 × 100 | 100 | late | string | 8.71952 | 0.17625 | 49.47× |
| 100 × 1000 | 1000 | late | string | 7307.81394 | 1.68986 | 4324.50× |
| 10 × 100 | 1 | missing | string | 0.00641 | 0.00622 | 1.03× |
| 100 × 100 | 100 | missing | string | 7.48877 | 0.10851 | 69.01× |
| 100 × 1000 | 1000 | missing | string | 2405.18842 | 2.30987 | 1041.27× |
| 100 × 1000 | 1 | late | string | 1.24090 | 0.83188 | 1.49× |
| 100 × 1000 | 2 | late | string | 2.87009 | 1.20259 | 2.39× |
| 100 × 1000 | 1000 | spread | number | 2394.72086 | 3.49685 | 684.82× |
| 100 × 1000 | 1000 | late | number | 6436.14192 | 3.00337 | 2142.97× |

Interpreter-only (`--jitless`) medians for the quick matrix:

| Campaigns × creatives | Selected | Distribution | Membership IDs | Before ms | After ms | Speedup |
| --- | ---: | --- | --- | ---: | ---: | ---: |
| 10 × 100 | 1 | early | string | 0.00113 | 0.00112 | 1.01× |
| 100 × 100 | 100 | early | string | 0.10973 | 0.02452 | 4.48× |
| 10 × 100 | 1 | spread | string | 0.00308 | 0.00270 | 1.14× |
| 100 × 100 | 100 | spread | string | 7.07359 | 0.65720 | 10.76× |
| 10 × 100 | 1 | late | string | 0.01217 | 0.01192 | 1.02× |
| 100 × 100 | 100 | late | string | 11.61207 | 0.60113 | 19.32× |
| 10 × 100 | 1 | missing | string | 0.01030 | 0.01010 | 1.02× |
| 100 × 100 | 100 | missing | string | 10.49840 | 0.56169 | 18.69× |

The evenly spread workloads improved **29.42×** at 10,000 creatives / 100 selected
and **249.16×** at 100,000 creatives / 1,000 selected with string memberships.
Interpreter-only spread/late/missing batches improved **10.76–19.32×**. Early
100-ID batches were **4.48–5.08×**, below the 10× target; single-item controls were
roughly unchanged, with one normal late control **0.00786 → 0.01130 ms (0.70×)**.
That 3.44-microsecond regression is retained in the report; these sub-millisecond
controls are sensitive to engine state and noise. Huge-account late/missing cases
have much larger wins; they are not representative of every distribution.

Observed single-call heap deltas for the 100,000-creative spread case were
2,884,056 → 197,648 bytes with string memberships, and 4,774,784 → 2,595,280 bytes
with numeric memberships. The early huge-account case increased 59,592 → 241,400
bytes. These GC-dependent samples do not establish a peak-memory reduction.
The structural bound is that only selected IDs are retained in the temporary
index; numeric normalization still creates temporary strings while scanning.

## Correctness and adverse conditions

The helper tests cover first-owner wins for overlapping membership, numeric/string
normalization (`'01'` remains distinct from `1`), missing IDs, duplicate selected
IDs, original payload types and order, empty input, reserved-looking keys, and
early exit. A 100,000-membership account test counts element visits and requires
exactly one scan, including a missing selected ID. Deterministic generated cases
compare the helper with the original per-ID lookup semantics.

Mutation tests extract and transpile the **actual page drag-end handler**, inject
the production helper and controlled mutation promises, and assert its operations.
They cover existing/new/unassigned destinations, destination-owned IDs excluded
from removals but included in the final payload, no-target/invalid/same-cluster
drops, creative targets, active-ID fallback, first-owner and selection order, and
the reserved `unassigned` sentinel. Five-second fake-timer delays check sequential
waiting. Rejected removals simulate dropped connections and stop later mutations;
rejected final adds/creates preserve the selection. These are mutation-boundary
simulations, not a live network, browser rendering, or transport/cache integration
test. Query mutation callbacks and invalidation behavior are unchanged.

Sequential operations still permit a partially completed move if a later request
fails after an earlier removal succeeded. This existing behavior is preserved;
there are no new retries, parallel writes, transactions, or rollback semantics.

## Limits

These are local Node microbenchmarks of synchronous grouping, not end-to-end
drag latency or browser rendering measurements. Network latency and the same
sequential API requests remain. A physical old device was not tested.
`--jitless` disables V8's optimizing/JIT execution as an interpreter-only
CPU-constrained simulation; it does not model a particular phone or browser.

Heap deltas sample `heapUsed` immediately after one call, with forced GC before
the call. They include the result and uncollected temporary garbage and are
**neither peak memory nor retained heap**. Numeric membership normalization can
allocate temporary strings while scanning; the selected-ID index bound does not
imply allocation-free execution. Absolute times and heap deltas depend on engine,
GC, hardware, and shared-host contention. The speedup claim applies to the
measured batch workloads, not every selection size or campaign distribution.
