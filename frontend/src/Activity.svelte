<script>
  import { buckets, bucketInterval, compact, intervalLabel, stats, ranges } from './lib/analytics.js';
  import { duration } from './lib/monitor.js';
  import Down from '@tabler/icons-svelte/icons/chevron-down';
  let { rows, start, end, choose, selection, range, metric = $bindable() } = $props();
  const options = { tokens: 'Tokens', count: 'Requests', median: 'Median latency', failed: 'Failures' };
  const bins = { '30m': 30, '1h': 30, '6h': 24, '24h': 24, '7d': 28, All: 24 };
  const data = $derived(buckets(rows, start, end, bins[range]));
  const peak = $derived(Math.max(1, ...data.map((b) => b[metric] ?? 0)));
  const scale = $derived(peak === 1 ? 1 : 2 * Math.ceil(peak / 2));
  const summary = $derived(stats(rows));
  const format = $derived(metric === 'median' ? duration : compact);
  const per = $derived(ranges[range] / bins[range]);
  const unit = $derived(!per ? 'interval' : per === 1 ? 'minute' : per === 60 ? 'hour' : per > 60 ? per / 60 + ' hours' : per + ' min');
  let hover = $state(null);
  let anchor = $state(null);
  let chart;
  const highlighted = $derived(anchor != null && hover != null ? bucketInterval(data, anchor, hover) : selection);

  function indexAt(event) {
    const rect = chart.getBoundingClientRect();
    return Math.max(0, Math.min(data.length - 1, Math.floor(((event.clientX - rect.left) * data.length) / rect.width)));
  }
  function select(index) {
    choose(...bucketInterval(data, anchor ?? index, index));
    anchor = hover = null;
  }
  function tick(t) {
    return new Date(t).toLocaleString([], end - start >= 2 * 86400000
      ? { month: 'short', day: 'numeric' }
      : { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  }
</script>

<figure aria-label="Activity over time">
  <div class="top">
    <div class="picker">
      <select aria-label="Chart metric" bind:value={metric}>
        {#each Object.entries(options) as [key, label]}<option value={key}>{label}</option>{/each}
      </select>
      <Down size={16} />
    </div>
    <span>per {unit}</span>
  </div>
  <div class="value">
    {#if selection}<span>Full {range === 'All' ? 'history' : range} · </span>{/if}
    <strong>{format(summary[metric])}</strong>
    {#if metric === 'tokens' && summary.tokens == null}<span>No token data</span>{/if}
  </div>
  <div class="plot">
    <div class="ticks" aria-hidden="true">
      <span>{format(scale)}</span><span>{scale === 1 ? '' : format(scale / 2)}</span><span>0</span>
    </div>
    <div class="bars" bind:this={chart} role="group" aria-label="Select an interval by clicking or dragging"
      onpointerdown={(e) => {
        if (e.button !== 0) return;
        chart.setPointerCapture(e.pointerId);
        anchor = hover = indexAt(e);
      }}
      onpointermove={(e) => (hover = indexAt(e))}
      onpointerleave={() => (hover = null)}
      onpointercancel={() => (anchor = hover = null)}
      onpointerup={(e) => { if (anchor != null) select(indexAt(e)); }}>
      {#each data as b, i}
        {@const selected = highlighted && b.end > highlighted[0] && b.start <= highlighted[1]}
        <button
          aria-label={intervalLabel(bucketInterval(data, i, i)) + ' · ' + options[metric] + ' ' + format(b[metric]) + ', ' + b.count + ' requests'}
          aria-pressed={!!selected}
          onfocus={() => (hover = i)} onblur={() => (hover = null)}
          onclick={(e) => { if (!e.detail) select(i); }}
          class:lit={hover === i || selected}
          class:dim={highlighted && !selected}
          class:marked={selected}>
          {#if b[metric] > 0}
            <span class:peak={b[metric] === peak} style:height={(100 * b[metric]) / scale + '%'}></span>
          {/if}
        </button>
      {/each}
      {#if hover != null && data[hover]}
        {@const b = data[hover]}
        <div class="tip" style:left={Math.min(100, 100 * (hover + 0.5) / data.length) + '%'}
          style:transform={'translateX(-' + 100 * (hover + 0.5) / data.length + '%)'}>
          <b>{intervalLabel(bucketInterval(data, hover, hover))}</b>
          <div>{b.count} requests · {Number(b.rpm.toPrecision(3))}/min · {b.failed} failed</div>
          <div>{duration(b.median)} median · {compact(b.tokens)} tokens</div>
        </div>
      {/if}
    </div>
    <div class="axis"><span>{range === 'All' ? tick(start) : range + ' ago'}</span><span>{tick((end + start) / 2)}</span><span>Now</span></div>
  </div>
</figure>

<style>
  figure {
    border-radius: 22px;
    background: linear-gradient(110deg, #f8edf6, #f6eefb);
    padding: 14px clamp(14px, 2.2vw, 24px) 16px;
    margin: 0;
    font-variant-numeric: tabular-nums;
    color: #69576a;
    font-size: 13px;
  }
  .top, .value, .axis, .ticks, .picker { display: flex; align-items: center; justify-content: space-between; }
  .picker { position: relative; }
  select {
    appearance: none;
    cursor: pointer;
    field-sizing: content;
    padding: 7px 24px 7px 0;
    border: none;
    background: none;
    color: var(--text);
    font-weight: 610;
    font-size: 16px;
  }
  .picker :global(svg) { position: absolute; right: 0; pointer-events: none; }
  .value { justify-content: start; gap: 6px; margin-bottom: 12px; }
  strong { font-size: 25px; letter-spacing: -0.035em; color: var(--text); }
  .plot { display: grid; grid-template-columns: auto 1fr; gap: 7px 10px; font-size: 12px; }
  .ticks { flex-direction: column; align-items: end; margin: -5px 0; }
  .axis { grid-column: 2; }
  .bars {
    height: clamp(94px, 15vh, 154px);
    display: flex;
    position: relative;
    touch-action: pan-y;
    user-select: none;
    border-block: 1px solid #e6d8e6;
    background: linear-gradient(transparent 49.5%, #e6d8e6 50%, transparent 50.5%);
  }
  button { flex: 1; display: flex; align-items: end; justify-content: center; }
  button span {
    display: block;
    width: 74%;
    max-width: 32px;
    background: linear-gradient(#c594e6, #deb8f2);
    border-radius: 8px 8px 2px 2px;
    min-height: 3px;
  }
  button .peak, button.lit span { background: #86509f; }
  .dim { opacity: 0.48; }
  .marked { background: #b26fd629; border-bottom: 2px solid #80508c; }
  .tip {
    pointer-events: none;
    position: absolute;
    bottom: 86%;
    width: min(250px, 99%);
    background: #422c42;
    color: white;
    padding: 10px 12px;
    border-radius: 14px;
    line-height: 1.55;
    font-size: 12px;
  }
  @media (max-width: 600px) {
    .bars { height: 94px; }
    figure { padding-block: 10px 12px; }
    .plot { font-size: 11px; }
  }
</style>
