<script>
  import Activity from './Activity.svelte';
  import Next from '@tabler/icons-svelte/icons/chevron-right';
  import Close from '@tabler/icons-svelte/icons/x';
  import { modelLabel, duration } from './lib/monitor.js';
  import { projectOf, modelOf, summaries, money, compact, metrics, compare, stats, ranked, intervalLabel } from './lib/analytics.js';
  let { period, selection, choose, start, end, range, models, rates = $bindable(), drill, reset, filtered } = $props();
  let chartMetric = $state('tokens');
  let group = $state('model');
  let sort = $state('tokens');
  let ascending = $state(false);
  const rows = $derived(period.rows);
  const prior = $derived(stats(period.prior));
  const options = [...metrics, ['failed', 'Failures', compact], ['cost', 'Est. cost', money]];
  const format = $derived(options.find(([key]) => key === sort)[2]);
  const groups = $derived(ranked(summaries(rows, rates, group === 'model' ? modelOf : projectOf), sort, ascending));
  const missing = $derived(rows.filter((r) => !r.dashboard?.project).length);
  const additive = $derived(['count', 'tokens', 'failed', 'cost'].includes(sort));
  const max = $derived(sort === 'success' ? 100 : additive ? totals?.[sort] : groups.reduce((n, g) => Math.max(n, g[sort] ?? 0), 0));
  const showAll = $derived(range === 'All' ? 'Show all history' : 'Show all ' + range);

  let selected = $state('');
  let input = $state(),
    output = $state(),
    cached = $state(),
    error = $state('');
  const totals = $derived(summaries(rows, rates, () => 'All')[0]);
  function save(remove = false) {
    const next = { ...rates };
    if (remove) delete next[selected];
    else next[selected] = { input, output, cached };
    try {
      localStorage.setItem('agentbridge.rates', JSON.stringify(next));
      rates = next;
      error = '';
      selected = '';
    } catch {
      error = 'Unable to save rates in this browser.';
    }
  }
</script>

{#snippet summary()}
  <section class="summary" aria-label="Period totals">
    {#each metrics as [key, label, render]}
      {#if selection || key !== 'tokens'}
        {@const delta = compare(key, totals[key], prior[key])}
        <div>
          <span>{label}</span>
          <strong>{render(totals[key])}</strong>
          {#if period.prior.length && delta}
            <small title={'Previously ' + render(prior[key])}>{delta}</small>
          {/if}
        </div>
      {/if}
    {/each}
  </section>
  {#if period.prior.length}
    <p class="comparison">Compared with the previous {selection ? 'interval of equal length' : range}</p>
  {:else if period.truncated}
    <p class="comparison">Previous period unavailable in retained history</p>
  {/if}
{/snippet}

{#if !selection && totals}{@render summary()}{/if}
{#if period.chart.length || selection}
  <Activity rows={period.chart} {start} {end} {range} {choose} {selection} bind:metric={chartMetric} />
{/if}
{#if selection}
  <div class="selection">
    <div><span>Selected interval</span><strong>{intervalLabel(selection)}</strong></div>
    <button class="action-button" aria-label="Clear interval" onclick={() => choose()}><Close size={18} /></button>
  </div>
  {#if totals}{@render summary()}{/if}
{/if}
{#if !totals}
  <div class="empty" role="status">
    <strong>0 requests</strong>
    {#if selection}
      <p>No {filtered ? 'matching ' : ''}activity during this interval.</p>
      <button class="action-button" onclick={() => choose()}>{showAll}</button>
    {:else if filtered}
      <p>No requests match these filters.</p>
      <button class="action-button" onclick={reset}>Clear filters</button>
    {:else}
      <p>No requests recorded in this period.</p><a href="/dashboard/chat">Open Chat</a>
    {/if}
  </div>
{:else}
  <div class="controls">
    <div class="switch" role="group" aria-label="Group by">
      <button aria-pressed={group === 'model'} onclick={() => (group = 'model')}>Models</button>
      <button aria-pressed={group === 'project'} onclick={() => (group = 'project')}>
        Projects{#if missing}<i title="Some requests have no project"></i>{/if}
      </button>
    </div>
    <div class="sort">
      <select aria-label="Rank by" bind:value={sort}>
        {#each options as [key, label]}<option value={key}>{label}</option>{/each}
      </select>
      <button aria-label={ascending ? 'Sort descending' : 'Sort ascending'} onclick={() => (ascending = !ascending)}>
        {ascending ? '↑' : '↓'}
      </button>
    </div>
  </div>
  <div class="groups">
    {#each groups as item (item.key)}
      {@const share = max > 0 && item[sort] != null ? item[sort] / max * 100 : null}
      <button class="ranking" onclick={() => drill(group, item.key)} title={'View requests · ' + item.key}>
        <strong>{group === 'model' ? modelLabel(item.key) : item.key}</strong>
        <span class="amount">{format(item[sort])}{sort === 'cost' && item.priced && item.priced < item.count ? '*' : ''}</span>
        <span class="arrow"><Next size={18} /></span>
        <span class="track"><span style:width={(share ?? 0) + '%'}></span></span>
        <span class="caption">
          {item.count.toLocaleString()} {item.count === 1 ? 'request' : 'requests'}
          {#if additive && share != null} · {Number(share.toFixed(1))}%{/if}
          {#if group === 'model'} · {item.key.split('/')[0]}{/if}
        </span>
        <span class="details">{metrics[1][2](item.success)} success · {duration(item.median)} median</span>
      </button>
    {/each}
  </div>
  {#if missing}
    <button class="unlabeled" onclick={() => drill('project', 'Unlabeled')}>
      {missing} {missing === 1 ? 'request' : 'requests'} without a project <Next size={16} />
    </button>
  {/if}
  <div class="totals">
    {#if totals.priced}
      <span>Estimated cost <b>{money(totals.cost)}</b> · {totals.priced} of {rows.length} priced{totals.priced < rows.length ? ' *' : ''}</span>
    {:else}<span>Cost unavailable</span>{/if}
    <button popovertarget="rates">{totals.priced ? 'Model rates' : 'Set rates'} ↗</button>
  </div>
  {#if totals.priced && totals.priced < rows.length}<p>* Excludes unpriced requests.</p>{/if}
{/if}

<div popover="auto" id="rates">
  <h3>Model rates</h3>
  <p>
    USD per million tokens, saved in this browser. Reported costs take priority. Leave cached input blank to
    use the input rate.
  </p>
  <form
    onsubmit={(e) => {
      e.preventDefault();
      save();
    }}
  >
    <select
      required
      aria-label="Model rate"
      bind:value={selected}
      onchange={(e) => {
        const rate = rates[e.currentTarget.value];
        input = rate?.input;
        output = rate?.output;
        cached = rate?.cached;
      }}
      ><option value="">Choose a model</option>{#each models as name}<option value={name}>{name}</option
        >{/each}</select
    >
    {#if selected}
      <label>Input <input required min="0" step="any" type="number" bind:value={input} /></label>
      <label>Cached input <input min="0" step="any" type="number" bind:value={cached} /></label>
      <label>Output <input required min="0" step="any" type="number" bind:value={output} /></label>
      <button class="action-button" type="submit">Save rates</button>
      {#if rates[selected]}<button type="button" onclick={() => save(true)}>Remove rates</button>{/if}
    {/if}
    {#if error}<span role="alert">{error}</span>{/if}
    <button type="button" popovertarget="rates" popovertargetaction="hide">Done</button>
  </form>
</div>
<style>
  .summary {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 12px;
    margin: 22px 0 16px;
  }
  .summary div { flex: 1; }
  .summary span, .selection span, p, .totals, .caption, .details {
    color: var(--muted);
    font-size: 14px;
    line-height: 1.5;
  }
  .summary span, .selection span { display: block; }
  .summary strong, .empty strong {
    display: inline-block;
    font-size: clamp(23px, 3vw, 29px);
    letter-spacing: -0.035em;
    font-weight: 650;
    margin-top: 4px;
  }
  small { font-size: 13px; margin-left: 6px; color: var(--accent); }
  .comparison { margin: -5px 0 15px; font-size: 13px; }
  .controls, .switch, .sort, .totals, .unlabeled, .selection {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .selection { margin: 22px 0 12px; }
  .selection strong { display: block; margin-top: 4px; font-size: 17px; }
  .empty { margin: 26px 0; }
  .empty .action-button { color: white; background: var(--accent); padding: 12px 18px; }
  .controls { flex-wrap: wrap; margin: 22px 0 8px; }
  .switch, .sort { border-radius: 30px; gap: 0; font-size: 15px; background: #f7e9ef; }
  .switch button {
    border-radius: 30px;
    font-weight: 540;
    padding: 11px 22px;
    position: relative;
  }
  .switch button[aria-pressed='true'] { background: #503548; color: white; }
  i { position: absolute; top: 6px; right: 9px; width: 7px; height: 7px; border-radius: 50%; background: #fb786f; }
  .sort { border: 1px solid var(--border); background: white; padding-left: 10px; }
  .sort select {
    border: 0;
    background: transparent;
    cursor: pointer;
    field-sizing: content;
    padding: 9px 3px;
  }
  .sort button { width: 36px; height: 38px; font-size: 18px; }
  .ranking {
    width: 100%;
    padding: 16px 3px;
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto 18px;
    gap: 6px 12px;
    align-items: center;
    text-align: left;
    border-bottom: 1px solid var(--border);
  }
  .ranking:hover { background: var(--surface-muted); }
  .ranking strong { font-size: 17px; font-weight: 610; overflow-wrap: anywhere; }
  .amount { text-align: right; font-variant-numeric: tabular-nums; font-weight: 550; }
  .arrow { grid-column: 3; grid-row: 1 / 4; color: var(--muted); }
  .track { grid-column: 1 / 3; height: 7px; background: #f2e7ef; border-radius: 10px; overflow: hidden; }
  .track span { display: block; height: 100%; background: linear-gradient(90deg, #c591e4, #ad70d2); border-radius: inherit; }
  .caption, .details { font-size: 13px; overflow-wrap: anywhere; }
  .details { text-align: right; }
  .unlabeled, .totals button { color: #763688; font-weight: 520; min-height: 44px; }
  .unlabeled { padding: 14px 0; font-size: 15px; }
  .totals { border-top: 1px solid var(--border); padding-top: 4px; }
  .totals button { white-space: nowrap; }
  #rates {
    width: min(92vw, 400px);
    padding: 24px;
    border: 1px solid var(--border);
    border-radius: 22px;
    color: inherit;
    font-size: 15px;
    box-shadow: 0 18px 70px #50253726;
  }
  h3 {
    margin: 0;
  }
  form {
    display: grid;
    gap: 12px;
  }
  label {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  #rates select,
  #rates input {
    min-width: 0;
    border: 1px solid var(--border);
    padding: 8px;
    border-radius: 10px;
  }
  input {
    width: 50%;
  }
  @media (max-width: 620px) {
    .summary { gap: 12px 6px; }
    .summary span { font-size: 13px; }
    .summary div { min-width: 28%; }
    .summary div:nth-last-child(4), .summary:has(:nth-child(4)) div { min-width: 40%; }
    small { display: block; margin: 2px 0 0; }
    .details { display: none; }
    .caption { grid-column: 1 / 3; }
    .ranking { padding: 14px 0; }
    .switch button { padding: 11px 16px; }
    i { right: 5px; }
    .sort, .switch { font-size: 14px; }
    .controls { margin-top: 17px; }
  }
  @media (max-width: 375px) {
    .switch button { padding-inline: 12px; }
    .sort { padding-left: 6px; }
    .sort button { width: 28px; }
    .summary span { font-size: 12px; }
  }
</style>
