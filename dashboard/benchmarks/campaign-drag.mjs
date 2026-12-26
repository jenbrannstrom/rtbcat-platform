/* Run from dashboard: node --expose-gc benchmarks/campaign-drag.mjs
 * Interpreter-only CPU simulation: node --jitless --expose-gc benchmarks/campaign-drag.mjs --quick
 * JSON goes to stdout; progress goes to stderr. No services or network needed.
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const baselineCommit = 'b925eea359fc44976354c99bd1ab0b08b3748e51';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const oldPage = execFileSync('git', ['show', `${baselineCommit}:dashboard/src/app/campaigns/page.tsx`], { cwd: root, encoding: 'utf8' });
const start = oldPage.indexOf('    const idsBySource = new Map<string, string[]>();', oldPage.indexOf('// Group IDs by their source cluster'));
const end = oldPage.indexOf('\n    // Remove from source clusters', start);
assert(start > 0 && end > start, 'Original grouping block must exist at the pinned baseline');
const oldJs = ts.transpileModule(`function baseline(campaigns, idsToMove) {\n${oldPage.slice(start, end)}\nreturn idsBySource;\n}`, {
  compilerOptions: { target: ts.ScriptTarget.ES2017 },
}).outputText;
const baseline = new Function(`${oldJs}\nreturn baseline;`)();

const helperJs = ts.transpileModule(readFileSync(path.join(root, 'dashboard/src/components/campaigns/group-creative-ids.ts'), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2017, module: ts.ModuleKind.CommonJS },
}).outputText;
const helperExports = {};
new Function('exports', helperJs)(helperExports);
const optimized = helperExports.groupCreativeIdsBySource;

const quick = process.argv.includes('--quick');
const scenarios = [];
for (const distribution of ['early', 'spread', 'late', 'missing']) {
  scenarios.push({ campaigns: 10, perCampaign: 100, selected: 1, distribution, type: 'string', samples: 9, iterations: 200 });
  scenarios.push({ campaigns: 100, perCampaign: 100, selected: 100, distribution, type: 'string', samples: 7, iterations: 1 });
  if (!quick) scenarios.push({ campaigns: 100, perCampaign: 1000, selected: 1000, distribution, type: 'string', samples: 3, iterations: 1 });
}
if (!quick) {
  for (const selected of [1, 2]) scenarios.push({ campaigns: 100, perCampaign: 1000, selected, distribution: 'late', type: 'string', samples: 7, iterations: 5 });
  for (const distribution of ['spread', 'late']) scenarios.push({ campaigns: 100, perCampaign: 1000, selected: 1000, distribution, type: 'number', samples: 3, iterations: 1 });
}

let sink;
function timed(fn, campaigns, selected, iterations) {
  const begin = performance.now();
  for (let i = 0; i < iterations; i++) sink = fn(campaigns, selected);
  return (performance.now() - begin) / iterations;
}
function median(values) { return [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)]; }
function heapDelta(fn, campaigns, selected) {
  if (!global.gc) return null;
  sink = undefined;
  global.gc();
  const before = process.memoryUsage().heapUsed;
  sink = fn(campaigns, selected);
  return process.memoryUsage().heapUsed - before;
}

const rows = [];
for (const scenario of scenarios) {
  const { campaigns: count, perCampaign, selected: size, distribution, type, samples, iterations } = scenario;
  process.stderr.write(`Measuring ${count}x${perCampaign}, ${size} selected, ${distribution}, ${type}\n`);
  const total = count * perCampaign;
  const campaigns = Array.from({ length: count }, (_, i) => ({
    id: `campaign-${i}`,
    creative_ids: Array.from({ length: perCampaign }, (_, j) => type === 'number' ? i * perCampaign + j : String(i * perCampaign + j)),
  }));
  const selected = Array.from({ length: size }, (_, i) => String(
    distribution === 'early' ? i : distribution === 'late' ? total - 1 - i : distribution === 'spread' ? Math.floor(i * total / size) : total + i,
  ));
  assert.deepEqual([...optimized(campaigns, selected)], [...baseline(campaigns, selected)]);
  // Warm each implementation; then alternate their measurement order.
  timed(baseline, campaigns, selected, iterations);
  timed(optimized, campaigns, selected, iterations);
  const before = [], after = [];
  for (let sample = 0; sample < samples; sample++) {
    for (const name of sample % 2 ? ['after', 'before'] : ['before', 'after']) {
      const result = timed(name === 'before' ? baseline : optimized, campaigns, selected, iterations);
      (name === 'before' ? before : after).push(result);
    }
  }
  const baselineMs = median(before), optimizedMs = median(after);
  rows.push({
    ...scenario, parity: true, baselineMs, optimizedMs, speedup: baselineMs / optimizedMs,
    baselineSamplesMs: before, optimizedSamplesMs: after,
    baselineHeapDeltaBytes: heapDelta(baseline, campaigns, selected),
    optimizedHeapDeltaBytes: heapDelta(optimized, campaigns, selected),
  });
}
assert(sink instanceof Map);
process.stdout.write(`${JSON.stringify({
  baselineCommit, measuredAt: new Date().toISOString(), node: process.version, flags: process.execArgv,
  platform: `${process.platform} ${process.arch}`, cpu: os.cpus()[0]?.model,
  availableParallelism: os.availableParallelism(),
  samplesNote: 'Median per-call runtime; setup/transpile/parity/heap samples excluded. Alternating order after warmup. No outlier removal.',
  memoryNote: 'Heap delta immediately after one call with GC before it: includes result plus uncollected garbage; not peak or retained heap. Selected-ID index has O(unique selection) entries.',
  simulationNote: process.execArgv.includes('--jitless') ? 'Interpreter-only V8 CPU-constrained simulation; not a physical old-device or browser measurement.' : 'Local Node microbenchmark; not a browser or end-to-end latency measurement.',
  rows,
}, null, 2)}\n`);
