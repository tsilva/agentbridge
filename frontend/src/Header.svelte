<script>
  import robot from './robot.png';
  import Down from '@tabler/icons-svelte/icons/chevron-down';
  let { chat = false, insights = false, status, online, capacity } = $props();
</script>

<header class="topbar">
  <a class="brand" href="/dashboard"><img src={robot} alt="" />AgentBridge</a>
  <nav aria-label="Dashboard views">
    <a href="/dashboard" aria-current={!chat && !insights ? 'page' : undefined}>Monitor</a>
    <a href="/dashboard/chat" aria-current={chat ? 'page' : undefined}>Chat</a>
    <a href="/dashboard/insights" aria-current={insights ? 'page' : undefined}>Insights</a>
  </nav>
  <button class="connection" class:online popovertarget="capacity" title="Worker status">
    <span role="status">{status}</span><Down size={16} />
  </button>
  <div popover="auto" id="capacity">
    <strong>Workers in use</strong>
    {#if capacity?.size != null}
      <dl>
        <dt>Codex</dt><dd>{capacity.codex ?? 0} / {capacity.size}</dd>
        <dt>Claude</dt><dd>{capacity.claude ?? capacity.in_use ?? 0} / {capacity.size}</dd>
        <dt>Queued</dt><dd>{capacity.queued ?? 0}</dd>
      </dl>
    {:else}
      <p>Worker counts unavailable</p>
    {/if}
    {#if !chat}<button class="action-button" onclick={() => location.reload()}>Refresh</button>{/if}
  </div>
</header>

<style>
  #capacity {
    inset: 54px 4% auto auto;
    margin: 0;
    width: min(240px, 92vw);
    padding: 18px;
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 10px 40px #5323381a;
    border-radius: 20px;
    border: 1px solid var(--border);
    font-size: 15px;
  }
  @media (min-width: 801px) { #capacity { top: calc(var(--header-height) - 6px); } }
  dl {
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 10px;
    margin: 12px 0 0;
    color: var(--muted);
  }
  dd {
    margin: 0;
    text-align: right;
    color: var(--text);
    font-variant-numeric: tabular-nums;
  }
  .action-button {
    margin-top: 16px;
  }
</style>
