<script>
  import { onMount } from 'svelte';
  import Header from './Header.svelte';
  import Sort from '@tabler/icons-svelte/icons/arrows-sort';
  import Down from '@tabler/icons-svelte/icons/chevron-down';
  import RequestRow from './RequestRow.svelte';
  import Search from '@tabler/icons-svelte/icons/search';
  import Adjust from '@tabler/icons-svelte/icons/adjustments-horizontal';
  import Close from '@tabler/icons-svelte/icons/x';
  import RequestDetail from './RequestDetail.svelte';
  import {
    streamOffset,
    needsDetailRefresh,
    filteredRequests,
    startedAt,
    requestStatus,
  } from './lib/monitor.js';
  import Pause from '@tabler/icons-svelte/icons/player-pause';
  import Play from '@tabler/icons-svelte/icons/player-play';
  import Back from '@tabler/icons-svelte/icons/chevron-left';
  import Forward from '@tabler/icons-svelte/icons/chevron-right';
  import Insights from './Insights.svelte';
  import { ranges, modelOf, projectOf, cost, elapsed, tokens, repeats, timeWindow, intervalLabel } from './lib/analytics.js';
  let { insights } = $props();
  const url = new URL(location.href);
  const defaults = {
    range: '24h',
    q: '',
    status: 'All',
    model: '',
    provider: '',
    project: '',
    seconds: '',
    tokens: '',
    sort: 'Newest',
    from: '',
    to: '',
    group: '',
  };
  function readFilters() {
    const params = new URLSearchParams(location.hash.slice(1));
    const values = { ...defaults };
    for (const key of Object.keys(defaults)) if (params.has(key)) values[key] = params.get(key);
    if (!Object.hasOwn(ranges, values.range)) values.range = defaults.range;
    if (!['All', 'Running', 'Failed', 'Completed', 'Cancelled'].includes(values.status))
      values.status = 'All';
    return values;
  }
  let f = $state(readFilters());
  let paused = $state(false);
  let requests = $state.raw([]);
  let selectedId = $state(url.searchParams.get('request_id'));
  let detail = $state(null);
  let error = $state('');
  let loading = $state(false);
  let connected = $state(false);
  let atLimit = $state(false);
  let received = $state(false);
  let pool = $state({});
  let filters;
  let now = $state(Date.now());
  let limit = $state(50);
  let rates = $state({});
  let filterInput = $state(),

    dialog,
    liveStream,
    detailController,
    retryTimer;
  let disposed = false,
    generation = 0;
  const cache = new Map();
  const distinct = (fn) => [...new Set(requests.map(fn).filter(Boolean))].sort();
  const models = $derived(distinct(modelOf));
  const projects = $derived(distinct(projectOf));
  const providerOf = (r) => r.model?.split('/')[0];
  const providers = $derived(distinct(providerOf));
  const span = $derived(ranges[f.range] * 60000);
  const oldest = $derived(requests.reduce((n, r) => Math.min(n, startedAt(r, now) || n), now));
  const start = $derived(span ? now - span : Math.min(oldest, now - 1800000));
  const selection = $derived(f.from && f.to && +f.to >= +f.from ? [+f.from, +f.to] : null);
  const matching = $derived(
    filteredRequests(requests, f.q).filter(
      (r) =>
        (!f.model || modelOf(r) === f.model) &&
        (!f.project || projectOf(r) === f.project) &&
        (!f.provider || providerOf(r) === f.provider) &&
        (!f.seconds || elapsed(r) >= +f.seconds * 1000) &&
        (!f.tokens || tokens(r) >= +f.tokens),
    ),
  );
  const period = $derived(timeWindow(matching, start, now, selection, span, atLimit ? oldest : null));
  const scoped = $derived(period.rows);
  const states = ['All', 'Running', 'Failed', 'Cancelled', 'Completed'];
  const hasStatus = (r, status) =>
    status === 'All' || requestStatus(r) === (status === 'Running' ? 'Live' : status);
  const filtered = $derived.by(() => {
    const rows = scoped.filter((r) => hasStatus(r, f.status));
    const value = (r) =>
      f.sort === 'Slowest'
        ? elapsed(r)
        : f.sort === 'Most tokens'
          ? tokens(r)
          : f.sort === 'Highest cost'
            ? cost(r, rates)
            : startedAt(r, now);
    return rows.sort((a, b) => (value(b) ?? -1) - (value(a) ?? -1));
  });
  const groups = $derived(f.group && f.sort === 'Newest' ? repeats(filtered) : filtered.map((r) => [r]));
  const index = $derived(filtered.findIndex((r) => r.request_id === selectedId));
  const activeFilters = $derived(
    [
      f.project,
      f.provider,
      f.model,
      f.seconds && '≥ ' + f.seconds + 's',
      f.tokens && '≥ ' + f.tokens + ' tokens',
      insights && f.q,
    ].filter(Boolean),
  );
  $effect(() => {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(f)) if (value !== defaults[key]) params.set(key, value);
    const target = new URL(location.href);
    target.hash = params.toString();
    if (target.href !== location.href) history.replaceState(history.state, '', target);
    limit = 50;
  });
  function choose(from = '', to = '') {
    f.from = String(from);
    f.to = String(to);
  }
  function search() {
    if (insights) filters.showPopover();
    else filters.hidePopover();
    filterInput?.focus();
  }
  function reset() {
    f = { ...defaults, range: f.range };
  }
  function drill(key, name) {
    const params = new URLSearchParams(location.hash.slice(1));
    params.set(key, name);
    params.delete('status');
    location.assign('/dashboard#' + params);
  }
  function infinite(node) {
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting) limit += 50;
      },
      { rootMargin: '240px' },
    );
    observer.observe(node);
    return { destroy: () => observer.disconnect() };
  }
  async function loadDetail({ missingRetries = 4 } = {}) {
    liveStream?.close();
    clearTimeout(retryTimer);
    retryTimer = undefined;
    detailController?.abort();
    const current = ++generation;
    error = '';
    if (!selectedId || disposed) {
      detail = null;
      loading = false;
      return;
    }
    const id = selectedId;
    detailController = new AbortController();
    loading = true;
    try {
      const response = await fetch('/dashboard/request/' + encodeURIComponent(id), {
        signal: detailController.signal,
      });
      if (current !== generation || disposed) return;
      // The request can leave the live list before its log is written.
      if (response.status === 404 && missingRetries > 0 && detail?.request_id === id && detail.is_active) {
        retryTimer = setTimeout(() => loadDetail({ missingRetries: missingRetries - 1 }), 500);
        return;
      }
      if (!response.ok)
        throw new Error(response.status === 404 ? 'Request not found' : 'Could not load request details');
      const data = await response.json();
      if (current !== generation || disposed) return;
      detail = data;
      if (data.is_active && data.stream !== false) {
        const source = new EventSource(
          '/dashboard/stream/' + encodeURIComponent(id) + '?offset=' + streamOffset(data.buffered_text),
        );
        liveStream = source;
        source.addEventListener('chunk', (event) => {
          if (current === generation && detail?.request_id === id) detail.buffered_text += event.data;
        });
        source.addEventListener('done', () => {
          source.close();
          if (current === generation && !disposed) loadDetail();
        });
        source.addEventListener('error', () => {
          source.close();
          // Reload the snapshot before reconnecting so replay cannot duplicate tokens.
          if (current === generation && !disposed) retryTimer = setTimeout(loadDetail, 500);
        });
      }
    } catch (reason) {
      if (reason.name !== 'AbortError' && current === generation && !disposed) {
        detail = null;
        error = reason.message;
      }
    } finally {
      if (current === generation) loading = false;
    }
  }

  function select(id, replace = false) {
    if (!id) return;
    const target = new URL(location.href);
    target.searchParams.set('request_id', id);
    if (replace) history.replaceState(history.state, '', target);
    else history.pushState({ fromMonitor: true }, '', target);
    syncSelection();
  }
  function syncSelection() {
    selectedId = new URLSearchParams(location.search).get('request_id');
    detail = null;
    if (selectedId) {
      dialog.showModal();
      dialog.scrollTop = 0;
    } else dialog.close();
    loadDetail();
  }
  function dismiss() {
    if (history.state?.fromMonitor) history.back();
    else {
      history.replaceState(null, '', location.pathname + location.hash);
      syncSelection();
    }
  }
  function move(step) {
    if (index >= 0) select(filtered[index + step]?.request_id, true);
  }
  function publish() {
    requests = [...cache.values()];
    now = Date.now();
  }
  onMount(() => {
    try {
      rates = JSON.parse(localStorage.getItem('agentbridge.rates') || '{}') || {};
    } catch {}
    const list = new EventSource('/dashboard/history');
    list.onmessage = (event) => {
      const data = JSON.parse(event.data);
      if (data.reset) cache.clear();
      for (const id of data.removed) cache.delete(id);
      for (const row of data.rows) cache.set(row.request_id, row);
      pool = data.capacity;
      if (!paused) atLimit = data.at_limit;
      connected = received = true;
      if (!paused) publish();
      if (!loading && !retryTimer && detail?.is_active && needsDetailRefresh(detail, [...cache.values()]))
        loadDetail();
      else if (detail?.is_active) {
        const active = cache.get(selectedId);
        if (active?.is_active) {
          detail.duration_ms = Math.round(active.elapsed_s * 1000);
          detail.timeline = active.timeline;
        }
      }
    };
    list.onerror = () => (connected = false);
    function keyboard(event) {
      if (!selectedId && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        search();
      }
      if (selectedId && !event.altKey && !event.metaKey && !window.getSelection()?.toString()) {
        if (event.key === 'ArrowLeft') move(-1);
        if (event.key === 'ArrowRight') move(1);
      }
    }
    function navigate() {
      if (new URLSearchParams(location.search).get('request_id') !== selectedId) syncSelection();
      else {
        f = readFilters();

      }
    }
    window.addEventListener('popstate', navigate);
    window.addEventListener('keydown', keyboard);
    if (selectedId) syncSelection();
    return () => {
      disposed = true;
      generation++;
      list.close();
      liveStream?.close();
      detailController?.abort();
      clearTimeout(retryTimer);
      window.removeEventListener('popstate', navigate);
      window.removeEventListener('keydown', keyboard);
    };
  });
</script>

<Header
  {insights}
  status={connected ? 'Connected' : received ? 'Reconnecting' : 'Connecting'}
  online={connected}
  capacity={connected ? pool : null}
/>
{#snippet searchField()}
  <div class="search">
    <Search size={19} />
    <input type="search" aria-label="Search requests" autocomplete="off" placeholder="Search requests"
      title="Search projects, prompts, models, errors and IDs (⌘K)"
      bind:this={filterInput} bind:value={f.q} />
  </div>
{/snippet}
{#snippet filterButton()}
  <button class="control" class:applied={!!activeFilters.length} aria-label="Filters" title="Filters"
    popovertarget="filters"><Adjust size={20} /></button>
{/snippet}

<main class="monitor">
  <div class="toolbar">
    <h1>{insights ? 'Insights' : 'Requests'}</h1>
    {#if !insights}
      <button class="control" class:applied={paused} aria-label={paused ? 'Resume updates' : 'Pause updates'}
        title={paused ? 'Resume updates' : 'Pause updates'}
        onclick={() => { paused = !paused; if (!paused) publish(); }}>
        {#if paused}<Play size={18} />{:else}<Pause size={18} />{/if}
      </button>
    {/if}
    <div class="range">
      <select aria-label="Time range" bind:value={f.range} onchange={() => choose()}>
        {#each Object.keys(ranges) as range}<option>{range}</option>{/each}
      </select>
      <Down size={16} />
    </div>
    {#if insights}
      {@render filterButton()}
    {:else}
      <div class="search-line">{@render searchField()}{@render filterButton()}</div>
    {/if}
  </div>
  <div popover="auto" id="filters" bind:this={filters}>
    {#if insights}{@render searchField()}{/if}
    {#each [['project', projects], ['provider', providers], ['model', models]] as [key, options]}
      <label>{key[0].toUpperCase() + key.slice(1)}
        <select bind:value={f[key]}>
          <option value="">All {key}s</option>
          {#each options as name}<option value={name}>{name}</option>{/each}
          {#if f[key] && !options.includes(f[key])}<option value={f[key]}>{f[key]}</option>{/if}
        </select>
      </label>
    {/each}
    <label>Minimum duration (seconds)<input type="number" min="0" step="0.1" value={f.seconds}
      oninput={(e) => (f.seconds = e.currentTarget.value)} /></label>
    <label>Minimum tokens<input type="number" min="0" value={f.tokens}
      oninput={(e) => (f.tokens = e.currentTarget.value)} /></label>
    {#if insights}
      <label class="pause"><input type="checkbox" checked={paused}
        onchange={() => { paused = !paused; if (!paused) publish(); }} />Pause updates</label>
    {:else}
      <label>Status<select bind:value={f.status}>{#each states as state}<option>{state}</option>{/each}</select></label>
    {/if}
    <div class="buttons"><button onclick={reset}>Clear filters</button>
      <button class="action-button" popovertarget="filters" popovertargetaction="hide">Done</button></div>
  </div>
  {#if activeFilters.length}
    <button class="model-filter" onclick={reset} title="Clear filters">{activeFilters.join(' · ')} <Close size={16} /></button>
  {/if}
  {#if selection && !insights}
    <button class="model-filter" onclick={() => choose()} title="Remove interval">{intervalLabel(selection)} <Close size={16} /></button>
  {/if}
  {#if paused}
    <button class="model-filter" onclick={() => { paused = false; publish(); }}>Updates paused · Resume</button>
  {/if}
  {#if atLimit && (!span || period.truncated)}
    <div class="retention">Retained history starts {new Date(oldest).toLocaleString()}.</div>
  {/if}
  {#if insights}
    {#if received}
      <Insights {period} {selection} {choose} {start} end={now} range={f.range}
        {models} bind:rates {drill} {reset} filtered={!!activeFilters.length} />
    {:else}<p class="empty-state" role="status">Connecting…</p>{/if}
  {:else}
    <div class="tabs" role="group" aria-label="Request status">
      {#each states as tab}
        {@const count = scoped.filter((r) => hasStatus(r, tab)).length}
        {#if tab !== 'Cancelled' || count || f.status === tab}
          <button class:optional={tab === 'Completed' || tab === 'Cancelled'}
            aria-pressed={f.status === tab} onclick={() => (f.status = tab)}>
            {tab} <span class:failures={tab === 'Failed' && count > 0}>{count}</span>
          </button>
        {/if}
      {/each}
      <button class="sort" class:applied={!!f.group || f.sort !== 'Newest'}
        aria-label="Sort and group requests" title="Sort and group requests" popovertarget="order">
        <span>{f.sort}{f.group && f.sort === 'Newest' ? ' · Grouped' : ''}</span><Sort size={18} />
      </button>
    </div>
    <div popover="auto" id="order">
      <label>Sort requests<select bind:value={f.sort}>
        {#each ['Newest', 'Slowest', 'Most tokens', 'Highest cost'] as name}<option>{name}</option>{/each}
      </select></label>
      <label class="pause"><input type="checkbox" disabled={f.sort !== 'Newest'}
        checked={f.sort === 'Newest' && !!f.group}
        onchange={(e) => (f.group = e.currentTarget.checked ? '1' : '')} />Group repeats</label>
      {#if f.sort !== 'Newest'}<small>Choose Newest to group consecutive requests.</small>{/if}
      <button class="action-button" popovertarget="order" popovertargetaction="hide">Done</button>
    </div>
    <div id="request-list">
      {#each groups.slice(0, limit) as group (group[0].request_id)}
        {#if group.length > 1}
          <details class="repeat">
            <summary>{group.length} similar requests · {projectOf(group[0])} · {modelOf(group[0])}</summary>
            {#each group as request (request.request_id)}<RequestRow
                {request}
                {now}
                {select}
                {rates}
              />{/each}
          </details>
        {:else}<RequestRow request={group[0]} {now} {select} {rates} />{/if}
      {:else}
        <div class="empty-state" role="status">
          {#if !received}Connecting…
          {:else if selection || activeFilters.length || f.q || f.status !== 'All'}No matching requests <button
              class="action-button"
              onclick={reset}>Clear filters</button
            >
          {:else if requests.length && span}No requests in this period <button
              class="action-button"
              onclick={() => (f.range = 'All')}>Show all history</button
            >
          {:else}No requests yet <a class="action-button" href="/dashboard/chat">Open Chat</a>{/if}
        </div>
      {/each}
      {#if groups.length > limit}{#key limit}<button
            class="action-button"
            use:infinite
            onclick={() => (limit += 50)}>Load more</button
          >{/key}{/if}
    </div>
  {/if}
</main>
<dialog
  bind:this={dialog}
  aria-label="Request details"
  oncancel={(event) => {
    event.preventDefault();
    dismiss();
  }}
>
  <div class="sheet-header">
    <strong>{detail?.dashboard?.project || detail?.dashboard?.operation || 'Request details'}</strong>
    <button class="control" aria-label="Previous request" disabled={index <= 0} onclick={() => move(-1)}
      ><Back /></button
    >
    <button
      class="control"
      aria-label="Next request"
      disabled={index < 0 || index === filtered.length - 1}
      onclick={() => move(1)}><Forward /></button
    >
    <button class="control" aria-label="Close request" onclick={dismiss}><Close size={20} /></button>
  </div>
  {#if error}
    <div class="empty-state" role="alert">
      {error}<button class="action-button" onclick={() => loadDetail()}>Retry</button>
    </div>
  {:else if detail}
    {#key detail.request_id}<RequestDetail {detail} refresh={loadDetail} />{/key}
  {:else if loading}<div class="empty-state" role="status">Loading…</div>{/if}
</dialog>

<style>
  .monitor {
    width: min(92%, 1080px);
    margin: clamp(18px, 3vh, 36px) auto 60px;
    font-size: 16px;
  }
  .toolbar, .search-line, .search, .model-filter, .tabs, .buttons, .sheet-header, .sort {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  h1 {
    margin: 0 auto 0 0;
    font-size: clamp(28px, 3vw, 36px);
    font-weight: 680;
    letter-spacing: -0.045em;
  }
  .range { position: relative; }
  .range select, .control, .search {
    height: 42px;
    border-radius: 16px;
    border: 1px solid var(--border);
    background: var(--surface);
  }
  .range select {
    appearance: none;
    cursor: pointer;
    font-size: 15px;
    font-weight: 550;
    padding: 0 34px 0 15px;
  }
  .range :global(svg) { position: absolute; top: 13px; right: 12px; pointer-events: none; }
  .control { width: 42px; flex: none; background: var(--surface-muted); }
  .control:hover, .sort:hover, .applied { background: #f5dfe8; }
  .control :global(svg) { width: 20px; height: 20px; }
  .search-line { width: min(42%, 430px); order: 0; }
  .search {
    min-width: 0;
    flex: 1;
    color: var(--muted);
    padding: 0 13px;
  }
  .search input {
    flex: 1;
    min-width: 0;
    padding: 0;
    border: 0;
    background: transparent;
    outline: 0;
    color: var(--text);
  }
  .search:focus-within { border-color: var(--accent); }
  .model-filter {
    display: inline-flex;
    margin: 12px 8px 0 0;
    padding: 9px 12px;
    border-radius: 14px;
    font-size: 14px;
    background: var(--surface-muted);
    max-width: 100%;
    overflow-wrap: anywhere;
  }
  .retention { color: var(--muted); font-size: 13px; margin: 10px 0; }
  [popover] {
    inset: min(28vh, 165px) max(4%, (100% - 1080px)/2) auto auto;
    margin: 0;
    width: min(340px, 92vw);
    max-height: 65dvh;
    padding: 18px;
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 10px 40px #5323381a;
    border-radius: 20px;
    border: 1px solid var(--border);
    font-size: 15px;
  }
  [popover]:popover-open { display: grid; gap: 14px; }
  #order { width: min(260px, 92vw); top: min(35vh, 215px); max-height: 60dvh; }
  label { display: grid; gap: 8px; min-width: 0; }
  label.pause { display: flex; align-items: center; min-height: 32px; }
  label select, label input[type="number"] {
    width: 100%;
    min-width: 0;
    padding: 9px;
    border: 1px solid var(--border);
    border-radius: 10px;
    background: white;
    font-size: 16px;
  }
  .buttons { justify-content: space-between; }
  .tabs {
    margin-top: 15px;
    border-bottom: 1px solid var(--border);
    gap: clamp(8px, 2vw, 26px);
    font-size: 15px;
    overflow-x: auto;
  }
  .tabs button {
    white-space: nowrap;
    color: var(--muted);
    padding: 13px 4px;
    border-bottom: 3px solid transparent;
  }
  .tabs button:focus-visible { outline-offset: -3px; }
  .tabs button[aria-pressed="true"] { border-color: var(--accent); color: var(--text); font-weight: 640; }
  .tabs span { font-variant-numeric: tabular-nums; margin-left: 3px; }
  .tabs .failures { color: var(--danger); font-weight: 650; }
  .tabs .sort { margin-left: auto; padding: 10px; font-size: 14px; border-radius: 14px; }
  .repeat { border-bottom: 1px solid var(--border); padding: 14px 0; font-size: 15px; overflow-wrap: anywhere; }
  summary { cursor: pointer; font-weight: 580; }
  .empty-state { padding: 60px 10px; display: grid; justify-items: center; gap: 16px; color: var(--muted); }
  dialog {
    padding: 0;
    color: var(--text);
    background: var(--surface);
    border: 0;
    border-radius: 26px;
    width: min(820px, 94vw);
    max-width: none;
    max-height: 90dvh;
    overscroll-behavior: contain;
    box-shadow: 0 24px 80px #331a302b;
    font-size: 16px;
  }
  dialog::backdrop { background: #35162a38; backdrop-filter: blur(5px); }
  .sheet-header {
    position: sticky;
    top: 0;
    z-index: 1;
    background: var(--surface);
    padding: 16px 4% 10px;
    font-size: 21px;
    letter-spacing: -0.03em;
    gap: 6px;
  }
  .sheet-header strong { margin-right: auto; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  @media (max-width: 740px) {
    .toolbar { flex-wrap: wrap; gap: 8px; }
    .search-line { width: 100%; margin-top: 6px; }
    .tabs { margin-top: 6px; font-size: 14px; justify-content: space-between; }
    .tabs .sort { margin-left: 0; }
    .sort span, .tabs .optional:not([aria-pressed="true"]) { display: none; }
    .tabs:has(.optional[aria-pressed="true"]) button:not([aria-pressed="true"]):not(:first-child):not(.sort) { display: none; }
    dialog { margin: auto 0 0; width: 100%; border-radius: 26px 26px 0 0; }
    .sheet-header { padding-top: 26px; font-size: 19px; }
    .sheet-header::before {
      content: '';
      position: absolute;
      top: 10px;
      left: calc(50% - 21px);
      width: 42px;
      height: 4px;
      background: var(--border-strong);
      border-radius: 4px;
    }
  }
  @media (max-width: 360px) {
    .tabs { font-size: 13px; gap: 2px; }
    .tabs span { margin-left: 0; }
    .sheet-header .control { width: 36px; }
  }
</style>
