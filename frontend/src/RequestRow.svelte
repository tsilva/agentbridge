<script>
  import Check from '@tabler/icons-svelte/icons/check';
  import Chevron from '@tabler/icons-svelte/icons/chevron-right';
  import Alert from '@tabler/icons-svelte/icons/exclamation-circle';
  import Cancel from '@tabler/icons-svelte/icons/circle-x';
  import Wave from '@tabler/icons-svelte/icons/waveform';
  import { duration, modelLabel, requestStatus, requestTitle, startedAt, projectSource } from './lib/monitor.js';
  import { cost, tokens, compact, money, modelOf, elapsed, projectOf } from './lib/analytics.js';
  let { request, now, select, rates } = $props();
  const status = $derived(requestStatus(request));
  const model = $derived(modelOf(request));
  const price = $derived(cost(request, rates));
  const start = $derived(startedAt(request, now));
  const when = $derived(new Date(start));
  const time = $derived(
    !Number.isFinite(start) ? '–' : when.toDateString() === new Date(now).toDateString()
      ? when.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
      : when.toLocaleDateString([], { day: 'numeric', month: 'short' }),
  );
  const summary = $derived(status === 'Failed' ? request.error : requestTitle(request));
</script>

<button class="request-row" data-request-id={request.request_id} data-status={status}
  aria-haspopup="dialog" title={request.request_id} onclick={() => select(request.request_id)}>
  <span class="state" role="img" aria-label={status === 'Live' ? 'Running' : status} title={status}>
    {#if status === 'Live'}<Wave size={18} />
    {:else if status === 'Failed'}<Alert size={20} />
    {:else if status === 'Cancelled'}<Cancel size={19} />
    {:else}<Check size={17} />{/if}
  </span>
  <span class="name" title={projectSource(request.dashboard)}>
    {projectOf(request)}{request.dashboard?.operation ? ' · ' + request.dashboard.operation : ''}
  </span>
  <span class="preview" title={summary}>{summary}</span>
  <span class="model" title={model}>{modelLabel(model)}</span>
  <span class="when" title={when.toLocaleString()}>{time}</span>
  <span class="usage" title={tokens(request) == null ? 'Usage unavailable' : tokens(request).toLocaleString() + ' tokens'}>
    {tokens(request) == null ? '–' : compact(tokens(request)) + ' tok'}
    {#if price != null}<small>{money(price)}</small>{/if}
  </span>
  <span class="elapsed">{duration(elapsed(request))}</span>
  <span class="arrow"><Chevron size={18} /></span>
</button>

<style>
  .request-row {
    display: grid;
    grid-template-columns: 28px minmax(0, 1fr) minmax(110px, 22%) 92px 74px 76px 18px;
    grid-template-areas:
      'state name model usage elapsed when arrow'
      'state preview model usage elapsed when arrow';
    align-items: center;
    gap: 5px 14px;
    width: 100%;
    padding: 16px 8px;
    text-align: left;
    border-bottom: 1px solid var(--border);
    font-size: 15px;
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }
  .request-row:hover { background: var(--surface-muted); }
  .state, .arrow { display: grid; place-items: center; }
  .state { grid-area: state; width: 26px; height: 26px; border-radius: 50%; color: var(--ok); background: #cef7e8; }
  [data-status="Live"] .state { color: #694494; background: #ebe0ff; }
  [data-status="Cancelled"] .state { color: var(--muted); background: #eee8ea; }
  [data-status="Failed"] { background: linear-gradient(90deg, #fff0f2, #fff4f6); }
  [data-status="Failed"]:hover { background: #ffe8ec; }
  [data-status="Failed"] .state, [data-status="Failed"] .preview { color: var(--danger); background: none; }
  .arrow { grid-area: arrow; }
  .name, .preview, .model { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .name { grid-area: name; font-weight: 630; font-size: 17px; color: var(--text); }
  .preview { grid-area: preview; font-size: 14px; }
  .model { grid-area: model; }
  .usage { grid-area: usage; text-align: right; }
  small { display: block; }
  .elapsed { grid-area: elapsed; text-align: right; color: var(--text); font-weight: 520; }
  .when { grid-area: when; text-align: right; }
  @media (max-width: 760px) {
    .request-row {
      grid-template-columns: 26px minmax(0, 1fr) auto 16px;
      grid-template-areas:
        'state name elapsed arrow'
        'state preview preview arrow'
        'state model when arrow';
      gap: 4px 10px;
      padding: 13px 3px;
      font-size: 14px;
    }
    .state { align-self: start; }
    .usage { display: none; }
    .preview { color: var(--text); }
    .when, .model { font-size: 13px; }
    .name { font-size: 16px; }
  }
</style>
