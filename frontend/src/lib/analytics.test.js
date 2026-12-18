import assert from 'node:assert/strict';
import test from 'node:test';
import { stats, buckets, cost, summaries, repeats, modelOf, ranked, timeWindow, bucketInterval, projectOf } from './analytics.js';
import { asCurl } from './replay.js';

test('time buckets count boundaries once and exclude active latency and unknown usage', () => {
  const rows = [
    { timestamp: new Date(0).toISOString(), duration_ms: 0, input_tokens: 0 },
    { timestamp: new Date(60000).toISOString(), duration_ms: 1000, error: 'oops' },
    { elapsed_s: 0, is_active: true },
  ];
  const result = buckets(rows, 0, 120000, 2);
  assert.deepEqual(
    result.map((b) => b.rpm),
    [1, 2],
  );
  assert.equal(result[1].failed, 1);
  assert.equal(result[1].tokens, null);
  assert.deepEqual(stats(rows), { count: 3, success: 50, median: 500, tokens: 0, failed: 1 });
});

test('prices honor cache, prefer reported zeros and count incomplete estimates', () => {
  const a = { model: 'codex/test', input_tokens: 100, output_tokens: 10, cached_input_tokens: 50 };
  const rates = { 'codex/test': { input: 2, cached: 1, output: 5 } };
  assert.equal(cost(a, rates), 0.0002);
  assert.equal(cost({ ...a, dashboard: { cost_usd: 0 } }, rates), 0);
  assert.equal(cost(a, {}), null);
  const groups = summaries([a, { model: a.model }], rates, modelOf);
  assert.equal(groups[0].priced, 1);
  assert.equal(groups[0].count, 2);
});

test('repeats stay within consecutive projects, models and outcomes', () => {
  const a = { preview: 'hello', model: 'codex/a' };
  assert.deepEqual(
    repeats([a, a, { ...a, error: 'bad' }, a, { ...a, dashboard: { project: 'other' } }]).map(
      (g) => g.length,
    ),
    [2, 1, 1, 1],
  );
});

test('curl uses the requested alias, quotes shell input and excludes authentication metadata', () => {
  const command = asCurl(
    {
      model: 'codex/test',
      dashboard: { requested_model: 'codex/latest-sol' },
      api_key: 'do-not-copy',
      messages: [{ role: 'user', content: "it's $HOME" }],
    },
    'http://localhost:8082',
  );
  assert.ok(command.includes("it'\\''s $HOME"));
  assert.ok(command.includes('codex/latest-sol'));
  assert.ok(!command.includes('do-not-copy'));
});

test('empty selections keep the full chart but have no totals, groups or costs', () => {
  const rows = [0, 1000, 2999, 4000].map((t) => ({
    timestamp: new Date(t).toISOString(), input_tokens: 10, dashboard: { cost_usd: 2 },
  }));
  const data = buckets(rows, 0, 4000, 4);
  const selected = timeWindow(rows, 0, 4000, bucketInterval(data, 3, 3), 4000, null);
  assert.deepEqual(selected.rows, [rows[3]]);
  const empty = timeWindow(rows.slice(0, 3), 0, 4000, bucketInterval(data, 3, 3), 4000, null);
  assert.equal(empty.chart.length, 3);
  assert.equal(stats(empty.rows).count, 0);
  assert.deepEqual(summaries(empty.rows, {}, projectOf), []);
});

test('drag in either direction compares the selected interval with its immediate predecessor', () => {
  const rows = [0, 999, 1000, 1999, 2000, 2999, 3000, 3999, 4000].map((t) => ({
    timestamp: new Date(t).toISOString(), input_tokens: t,
  }));
  const data = buckets(rows, 0, 5000, 5);
  const interval = bucketInterval(data, 3, 2);
  assert.deepEqual(interval, bucketInterval(data, 2, 3));
  assert.deepEqual(interval, [2000, 3999]);
  const result = timeWindow(rows, 0, 5000, interval, 5000, null);
  assert.deepEqual(result.prior, rows.slice(0, 4));
  assert.deepEqual(result.rows, rows.slice(4, 8));
  assert.equal(stats(result.rows).tokens, 11998);
  assert.deepEqual(timeWindow(rows, 0, 5000, interval, 5000, 999).prior, []);
  assert.equal(timeWindow(rows, 0, 5000, null, 0, null).rows.length, 9);
});

test('rank both ways with unknown measurements last and include unattributed projects', () => {
  const groups = summaries([
    {dashboard: {project:'A'}, input_tokens: 0},
    {dashboard: {project:'B'}},
    {input_tokens: 4},
    {input_tokens: 6},
  ], {}, projectOf);
  assert.deepEqual(ranked(groups, 'tokens', false).map(g => g.key), ['Unlabeled','A','B']);
  assert.deepEqual(ranked(groups, 'tokens', true).map(g => g.key), ['A','Unlabeled','B']);
  assert.equal(groups[0].tokens, 10);
});
