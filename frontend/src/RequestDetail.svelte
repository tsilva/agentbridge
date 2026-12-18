<script>
  import Alert from '@tabler/icons-svelte/icons/alert-triangle';
  import More from '@tabler/icons-svelte/icons/dots';
  import External from '@tabler/icons-svelte/icons/external-link';
  import { modelOf, tokens } from './lib/analytics.js';
  import JsonView from './JsonView.svelte';
  import { asCurl } from './lib/replay.js';
  import { requestStatus, duration, projectSource, modelLabel, requestTitle } from './lib/monitor.js';
  let { detail, refresh } = $props();
  let copyStatus = $state('');
  let tab = $state('Overview');
  let formatted = $state(true);
  const parsed = $derived.by(() => {
    try {
      return { value: JSON.parse(detail.response) };
    } catch {
      return null;
    }
  });
  const first = $derived(detail.timeline?.entries?.find((e) => e.stage === 'first_output'));
  const replayable = $derived(
    !detail.is_active && detail.has_log !== false && detail.messages?.some((m) => m.role === 'user'),
  );
  async function rawLog(id) {
    const response = await fetch('/dashboard/log/' + encodeURIComponent(id));
    if (!response.ok) throw new Error('Log unavailable');
    return await response.json();
  }
  const labels = {
    received: 'Request received',
    queue: 'Wait for capacity',
    claude_acquire: 'Acquire Claude client',
    codex_start: 'Start Codex',
    provider: 'Provider execution',
    tool_callback: 'Tool callback',
    first_output: 'First streamed text',
    finished: 'Request finished',
  };
  const streaming = $derived(detail.is_active && detail.stream !== false);
  const status = $derived(requestStatus(detail));
  const model = $derived(modelOf(detail));
  const preview = $derived(requestTitle(detail));
  const started = $derived(detail.timestamp ? new Date(detail.timestamp) : null);
  let menu;
  const failure = $derived(
    JSON.stringify(
      {
        error: { message: detail.error, type: detail.exception_type || 'server_error' },
        request_id: detail.request_id,
        status: 'error',
      },
      null,
      2,
    ),
  );
  function format(content) {
    if (typeof content !== 'string') return JSON.stringify(content, null, 2);
    return content;
  }
  async function copy(value) {
    menu?.hidePopover();
    try {
      await navigator.clipboard.writeText(value);
      copyStatus = 'Copied';
    } catch {
      copyStatus = 'Could not copy to the clipboard.';
    }
  }
</script>

<div class="detail-shell">
  <header>
    <h3 class:failed={status === 'Failed'}>
      {#if status === 'Failed'}<Alert size={23} />{detail.error}
      {:else}{streaming ? 'Streaming' : status}{/if}
    </h3>
    <div class="summary">{modelLabel(model)} · {duration(detail.duration_ms)}
      {#if started} · {started.toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', hourCycle:'h23'})}{/if}
    </div>
    {#if preview && preview !== detail.request_id}
      <blockquote>{preview}</blockquote>
    {/if}
    <div class="detail-actions">
      {#if replayable}
        <a class="action-button primary" href={'/dashboard/chat?replay=' + encodeURIComponent(detail.request_id)}>
          Open in Chat <External size={17} />
        </a>
      {/if}
      <button class="action-button" popovertarget="detail-tools" aria-label="More request actions" title="More request actions">
        <More size={20} />
      </button>
      <div id="detail-tools" popover="auto" bind:this={menu}>
        <button onclick={() => copy(detail.request_id)}>Copy ID</button>
        {#if !detail.is_active && detail.has_log !== false}
          <a href={'/dashboard/log/' + detail.request_id} target="_blank" rel="noopener">Open Log</a>
        {/if}
        {#if replayable}
          <button title="Copy logged text and parameters without authentication headers"
            onclick={() => copy(asCurl(detail, location.origin))}>Copy as cURL</button>
        {/if}
      </div>
    </div>
  </header>
  {#if copyStatus}<p role="status">{copyStatus}</p>{/if}
  {#if replayable && (detail.attachments?.length || detail.dashboard?.partial)}
    <p class="notice">
      Replay includes logged text only. Reattach files and review any tool or output requirements before
      sending.
    </p>
  {/if}
  <nav aria-label="Request sections">
    {#each detail.has_log === false ? ['Overview', 'Raw JSON'] : ['Overview', 'Messages', 'Response', 'Raw JSON'] as section}
      <button aria-pressed={tab === section} onclick={() => (tab = section)}>{section === 'Raw JSON' ? 'JSON' : section}</button>
    {/each}
  </nav>
  {#if tab === 'Overview'}
    {#if streaming}<pre id="stream-output">{detail.buffered_text}</pre>{/if}
    <section aria-label="Token usage" class="tokens">
      <h4>Token usage</h4>
      <dl>
        {#each [['Input', detail.input_tokens], ['Cached input', detail.cached_input_tokens], ['Output', detail.output_tokens], ['Total', tokens(detail)]] as [label, value]}
          <dt>{label}</dt><dd>{value == null ? '–' : value.toLocaleString()}</dd>
        {/each}
      </dl>
    </section>
    <details class="technical">
      <summary>Technical details</summary>
      <dl>
        <dt>Request ID</dt><dd>{detail.request_id}</dd>
        {#if started}<dt>Started</dt><dd>{started.toLocaleString()}</dd>{/if}
        {#if first}<dt>First text</dt><dd>{duration(first.offset_ms)}</dd>{/if}
        {#if detail.dashboard?.project}<dt>Project source</dt><dd>{projectSource(detail.dashboard)}</dd>{/if}
        {#if detail.dashboard?.operation}<dt>Operation</dt><dd>{detail.dashboard.operation}</dd>{/if}
        <dt>Requested</dt><dd>{detail.dashboard?.requested_model || detail.model}</dd>
        <dt>Resolved</dt><dd>{model}</dd>
        {#if detail.dashboard?.cost_usd != null}<dt>Reported cost</dt><dd>${detail.dashboard.cost_usd}</dd>{/if}
      </dl>
    {#if detail.timeline?.entries?.length}
      <section class="panel timeline" aria-label="Request timeline">
        <div class="panel-header">
          <h4 class="panel-title">Timeline</h4>
          {#if detail.timeline.trace_id}
            <button
              class="action-button"
              title={detail.timeline.trace_id}
              onclick={() => copy(detail.timeline.trace_id)}>Copy Trace ID</button
            >
          {/if}
        </div>
        <ol class="timeline-entries">
          {#each detail.timeline.entries as entry}
            <li>
              <span class="offset">+{entry.offset_ms} ms</span>
              <span>{labels[entry.stage] || entry.stage}</span>
              {#if entry.duration_ms != null}
                <div class="track">
                  <div
                    style:width={Math.min(100, (entry.duration_ms / Math.max(1, detail.duration_ms)) * 100) +
                      '%'}
                  ></div>
                </div>
                <span class="duration">{duration(entry.duration_ms)}</span>
              {/if}
              {#if entry.outcome && (entry.stage === 'finished' || entry.outcome !== 'completed')}
                <span
                  class="badge"
                  class:badge-err={entry.outcome === 'failed' || entry.outcome === 'timeout'}
                  >{entry.outcome}</span
                >
              {:else if entry.duration_ms == null && entry.stage !== 'received' && entry.stage !== 'first_output'}
                <span class="badge badge-active">in progress</span>
              {/if}
            </li>
          {/each}
        </ol>
      </section>
    {/if}
    </details>
  {:else if tab === 'Messages'}
    <div class="panel">
      <div class="panel-header">
        <div class="panel-title">Messages</div>
        <span class="count-pill">{detail.messages?.length || 0}</span>
      </div>
      <div class="panel-body">
        {#each detail.messages || [] as message}<details open={message.role !== 'system'}>
            <summary>{message.role}</summary>
            <pre>{format(message.content)}</pre>
          </details>{:else}<p class="empty-state">No messages captured for this request.</p>{/each}
        {#if detail.attachments?.length}<h4>Attachments</h4>
          {#each detail.attachments as attachment}<a
              class="attachment-link"
              href={'/dashboard/attachment/' +
                detail.request_id +
                '/' +
                encodeURIComponent(attachment.filename)}
              target="_blank"
              rel="noopener">{attachment.filename}</a
            >{/each}{/if}
      </div>
    </div>
  {:else if tab === 'Response'}
    <div class="panel">
      <div class="panel-header">
        <div class="panel-title">{streaming ? 'Live stream' : 'Response'}</div>
        {#if parsed && detail.response && !detail.error}<button
            class="action-button"
            onclick={() => (formatted = !formatted)}>{formatted ? 'Show text' : 'Format JSON'}</button
          >{/if}
      </div>
      <div class="panel-body">
        {#if detail.error}<div class="error-card">
            <div class="error-title">Server error<small>{detail.error}</small></div>
            <div class="error-actions">
              <button class="action-button" onclick={() => copy(failure)}>Copy details</button><button
                class="action-button"
                onclick={() => refresh()}>Refresh</button
              >
            </div>
            <pre class="error-pre">{failure}</pre>
          </div>
        {:else if streaming}<pre id="stream-output">{detail.buffered_text}</pre>
        {:else if parsed && formatted && detail.response}<JsonView value={parsed.value} />
        {:else if detail.response}<pre class="response-pre">{format(detail.response)}</pre>
        {:else}<p class="empty-state">
            {detail.is_active
              ? 'Waiting for the provider response.'
              : 'No response body captured for this request.'}
          </p>{/if}
      </div>
    </div>
  {:else if detail.is_active || detail.has_log === false}
    <JsonView value={detail} />
  {:else}
    {#await rawLog(detail.request_id)}Loading log…
    {:then value}<JsonView {value} />
    {:catch}<p role="alert">Could not load the saved log.</p>{/await}
  {/if}
</div>

<style>
  .detail-shell { padding: 8px 4% max(20px, env(safe-area-inset-bottom)); overflow-wrap: anywhere; }
  .detail-actions, .panel-header, .error-actions, h3 {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .detail-actions { margin-top: 16px; }
  .panel-header { justify-content: space-between; flex-wrap: wrap; }
  h3 { margin: 0 0 6px; font-size: 20px; letter-spacing: -0.035em; }
  h3.failed { color: var(--danger); }
  h3 :global(svg) { flex-shrink: 0; }
  .summary { color: var(--muted); font-size: 15px; }
  blockquote {
    display: -webkit-box;
    -webkit-line-clamp: 3;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    line-height: 1.5;
    background: var(--surface-muted);
    border-radius: 15px;
    font-style: italic;
    padding: 12px 15px;
    margin: 16px 0;
  }
  .detail-actions .action-button { min-height: 42px; gap: 8px; }
  .primary { background: var(--accent); color: white; border: 0; }
  .primary:hover { background: var(--accent-strong); }
  #detail-tools {
    color: var(--text);
    padding: 8px;
    border: 1px solid var(--border);
    border-radius: 17px;
    box-shadow: 0 8px 40px #35162a26;
    min-width: 200px;
  }
  #detail-tools:popover-open { display: grid; }
  #detail-tools > * { text-decoration: none; color: inherit; text-align: left; padding: 12px; }
  #detail-tools > *:hover { background: var(--surface-muted); border-radius: 12px; }
  .badge,
  .count-pill {
    border-radius: 12px;
    font-size: 13px;
    padding: 3px 8px;
    color: var(--ok);
    background: #d7f9ed;
  }
  .badge-err,
  .error-card {
    color: var(--danger);
    background: var(--danger-bg);
  }
  .badge-active,
  .count-pill {
    color: var(--accent);
    background: var(--surface-muted);
  }
  dl {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 0;
    font-size: 15px;
    margin: 8px 0 18px;
  }
  dt, dd { padding: 9px 0; border-bottom: 1px solid var(--border); }
  dt { color: var(--muted); padding-right: 12px; }
  dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; font-weight: 540; }
  .tokens h4 { margin: 0; font-size: 17px; }
  .tokens dt:last-of-type, .tokens dd:last-of-type { font-weight: 650; color: var(--text); }
  nav {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    border-bottom: 1px solid var(--border);
    margin: 14px 0 20px;
  }
  nav button {
    padding: 12px 0;
    font-size: clamp(13px, 3.5vw, 15px);
    border-bottom: 3px solid transparent;
    color: var(--muted);
  }
  nav button[aria-pressed='true'] { color: var(--text); border-color: var(--accent); font-weight: 600; }
  .track {
    flex: 1;
    background: var(--surface-muted);
    height: 9px;
    border-radius: 12px;
  }
  .track div {
    min-width: 3px;
    height: 100%;
    border-radius: inherit;
    background: linear-gradient(100deg, #ffb685, #fc93bb, #beabff);
  }
  .notice {
    color: var(--muted);
    font-size: 14px;
  }
  .panel-header {
    min-height: 38px;
    margin-bottom: 10px;
  }
  .panel-title {
    font-weight: 630;
    font-size: 18px;
  }
  details,
  pre,
  .error-card {
    padding: 14px;
    border-radius: 14px;
    margin: 0 0 10px;
  }
  details,
  pre {
    background: var(--bg);
  }
  pre {
    font: 14px/1.6 var(--mono);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  details pre {
    padding: 10px 0 0;
    margin: 0;
  }
  summary {
    cursor: pointer;
    color: var(--accent);

    font-weight: 560;
  }
  .error-actions {
    margin: 10px 0;
  }
  .error-title small,
  .attachment-link {
    display: block;
    margin-top: 6px;
  }

  .technical { padding: 8px 0; background: none; }
  .timeline {
    margin-bottom: 20px;
  }
  .timeline h4 {
    margin: 0;
  }
  .timeline-entries {
    display: grid;
    gap: 8px;
    margin: 0;
    padding: 12px 16px;
    list-style: none;
  }
  .timeline-entries li {
    display: flex;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 4px 12px;
    font-size: 13px;
  }
  .offset,
  .duration {
    font-variant-numeric: tabular-nums;
  }
  .offset {
    min-width: 7ch;
  }
  .duration {
    opacity: 0.75;
  }
</style>
