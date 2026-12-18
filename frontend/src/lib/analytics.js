import { duration, requestStatus, startedAt } from './monitor.js';

export const ranges = { '30m': 30, '1h': 60, '6h': 360, '24h': 1440, '7d': 10080, All: 0 };
const numbers = Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 });
export const compact = (n) => (n == null ? '–' : numbers.format(n));
export const money = (n) =>
  n == null ? '–' : n > 0 && n < 0.0001 ? '<$0.0001' : '$' + n.toFixed(n < 1 ? 4 : 2);
export const tokens = (r) =>
  r.input_tokens == null && r.output_tokens == null ? null : (r.input_tokens || 0) + (r.output_tokens || 0);
export const modelOf = (r) => r.dashboard?.resolved_model || r.model || 'Unknown';
export const projectOf = (r) => r.dashboard?.project || 'Unlabeled';
export const elapsed = (r) => (r.is_active ? r.elapsed_s * 1000 : r.duration_ms);
export function cost(r, rates) {
  if (Number.isFinite(r.dashboard?.cost_usd)) return r.dashboard.cost_usd;
  const price = Object.hasOwn(rates, modelOf(r)) && rates[modelOf(r)];
  if (!price || r.input_tokens == null || r.output_tokens == null) return null;
  const cached = Math.min(r.input_tokens, r.cached_input_tokens || 0);
  return (
    ((r.input_tokens - cached) * price.input +
      cached * (price.cached ?? price.input) +
      r.output_tokens * price.output) /
    1e6
  );
}

export function stats(rows) {
  const done = rows.filter((r) => !r.is_active);
  const times = done
    .map(elapsed)
    .filter(Number.isFinite)
    .sort((a, b) => a - b);
  const i = Math.floor(times.length / 2);
  const measured = rows.map(tokens).filter(Number.isFinite);
  return {
    count: rows.length,
    success: done.length
      ? (100 * done.filter((r) => requestStatus(r) === 'Completed').length) / done.length
      : null,
    median: times.length ? (times[i] + times[times.length - i - 1]) / 2 : null,
    tokens: measured.length ? measured.reduce((a, b) => a + b, 0) : null,
    failed: rows.filter((r) => requestStatus(r) === 'Failed').length,
  };
}

export function buckets(rows, start, end, size) {
  const step = (end - start) / size;
  const groups = Array.from({ length: size }, () => []);
  for (const r of rows) {
    const time = startedAt(r, end);
    if (time >= start && time <= end) groups[Math.min(size - 1, Math.floor((time - start) / step))].push(r);
  }
  return groups.map((group, i) => ({
    ...stats(group),
    start: start + i * step,
    end: start + (i + 1) * step,
    rpm: (group.length * 60000) / step,
  }));
}

export function summaries(rows, rates, groupBy) {
  const groups = new Map();
  for (const row of rows) {
    const key = groupBy(row);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  return [...groups]
    .map(([key, group]) => {
      const costs = group.map((row) => cost(row, rates)).filter(Number.isFinite);
      return {
        key,
        ...stats(group),
        cost: costs.length ? costs.reduce((a, b) => a + b, 0) : null,
        priced: costs.length,
      };
    })
    .sort((a, b) => b.count - a.count);
}

export const metrics = [
  ['count', 'Requests', compact],
  ['success', 'Success rate', (n) => (n == null ? '–' : Number(n.toFixed(1)) + '%')],
  ['median', 'Median latency', duration],
  ['tokens', 'Tokens', compact],
];

export function compare(key, value, prior) {
  if (value == null || prior == null || (!prior && key !== 'success')) return '';
  const n = Math.round((value - prior) * (key === 'success' ? 1 : 100 / prior) * 10) / 10;
  return (n > 0 ? '+' : '') + n + (key === 'success' ? ' pp' : '%');
}

export function repeats(rows) {
  const groups = [];
  for (const row of rows) {
    const group = groups.at(-1);
    const last = group?.[0];
    if (
      last &&
      row.preview &&
      last.preview === row.preview &&
      row.model === last.model &&
      row.dashboard?.project === last.dashboard?.project &&
      row.dashboard?.operation === last.dashboard?.operation &&
      row.dashboard?.requested_model === last.dashboard?.requested_model &&
      requestStatus(last) === requestStatus(row)
    )
      group.push(row);
    else groups.push([row]);
  }
  return groups;
}

// The chart keeps its context. Everything below it shares one selection, including drill-downs.
export function timeWindow(matching, start, end, selection, span, retainedFrom) {
  const [from, to] = selection ?? [start, end];
  const length = selection ? to - from + 1 : span;
  const truncated = retainedFrom != null && from - length < retainedFrom;
  const chart = [], rows = [], prior = [];
  for (const row of matching) {
    const t = startedAt(row, end);
    if (!span || (t >= start && t <= end)) chart.push(row);
    if (selection ? t >= from && t <= to : !span || (t >= start && t <= end)) rows.push(row);
    if (length && !truncated && t >= from - length && t < from) prior.push(row);
  }
  return { chart, rows, prior, truncated };
}

export function intervalLabel([from, to]) {
  const fmt = (t) => new Date(t).toLocaleString([], {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  return fmt(from) + ' – ' + fmt(to + 1);
}

export function ranked(groups, key, ascending) {
  return [...groups].sort((a, b) => {
    if (a[key] == null || b[key] == null) return Number(a[key] == null) - Number(b[key] == null);
    return (ascending ? 1 : -1) * (a[key] - b[key]) || a.key.localeCompare(b.key);
  });
}

export function bucketInterval(data, start, end) {
  const last = Math.max(start, end);
  return [Math.ceil(data[Math.min(start, end)].start), Math.ceil(data[last].end) - (last === data.length - 1 ? 0 : 1)];
}
