<script>
  import { tick } from 'svelte';
  import Copy from '@tabler/icons-svelte/icons/copy';
  import Check from '@tabler/icons-svelte/icons/check';
  import Retry from '@tabler/icons-svelte/icons/refresh';
  import Down from '@tabler/icons-svelte/icons/chevron-down';
  import { duration, modelLabel, tokenBreakdown } from './lib/monitor.js';

  let { chat, message, copy } = $props();
  const id = $props.id();
  let expanded = $state(false);
  let copied = $state(false);
  let panel;
  const counts = $derived(tokenBreakdown(message.usage));
  const retryLabel = $derived(message.model === chat.model ? 'Retry' : 'Retry with ' + modelLabel(chat.model));

  $effect(() => {
    if (!copied) return;
    const timeout = setTimeout(() => (copied = false), 1800);
    return () => clearTimeout(timeout);
  });

  async function toggle() {
    expanded = !expanded;
    await tick();
    if (expanded) panel?.scrollIntoView({ block: 'nearest' });
  }
</script>

<footer>
  {#if message.text}
    <button
      aria-label={copied ? 'Copied' : 'Copy reply'}
      title={copied ? 'Copied' : 'Copy reply'}
      onclick={async () => (copied = await copy(message.text))}
    >
      {#if copied}<Check size={18} color="var(--ok)" />{:else}<Copy size={18} />{/if}
    </button>
  {/if}
  {#if chat.lastTurn && chat.lastTurn.userMessageId === message.userMessageId}
    {#if chat.lastTurn.assistantId === message.messageId}
      <button disabled={chat.sending} onclick={() => chat.regenerate()} title={'Regenerate with ' + chat.model}>
        <Retry size={17} />{retryLabel}
      </button>
    {:else}
      <button disabled={chat.sending} onclick={() => chat.useReply(message)}>Use this reply</button>
    {/if}
  {/if}
  {#if message.usage || message.requestId || message.model || message.resolved}
    <button class="usage" aria-controls={id} aria-expanded={expanded} onclick={toggle}>
      {#if message.ms != null}<span>{duration(message.ms)} ·</span>{/if}
      Usage <Down size={16} />
    </button>
  {/if}
</footer>
<div class="breakdown" {id} hidden={!expanded} bind:this={panel}>
  {#if counts.length}
    <dl>
      {#each counts as [name, count]}
        <div><dt>{name}</dt><dd>{count.toLocaleString()}</dd></div>
      {/each}
    </dl>
  {:else}
    <p>Token usage unavailable</p>
  {/if}
  {#if message.model}<p>Requested <code>{message.model}</code></p>{/if}
  {#if message.resolved && message.resolved !== message.model}
    <p>Resolved <code>{message.resolved}</code></p>
  {/if}
  {#if message.requestId}
    <a href={'/dashboard?request_id=' + encodeURIComponent(message.requestId)}>Inspect request</a>
  {/if}
</div>

<style>
  footer, button {
    display: flex;
    align-items: center;
    gap: 5px;
  }
  footer {
    flex-wrap: wrap;
    margin: 5px -5px 0;
    font-size: 14px;
    color: var(--muted);
  }
  button {
    border-radius: 12px;
    padding: 0 8px;
    min-width: 40px;
    min-height: 40px;
    justify-content: center;
    font-weight: 520;
  }
  button:hover, button[aria-expanded='true'] {
    background: var(--surface-muted);
    color: var(--accent);
  }
  @media (max-width: 380px) {
    footer { gap: 1px; font-size: 13px; }
    button { padding: 0 5px; }
  }
  .usage { margin-left: auto; white-space: nowrap; }
  .usage span { font-weight: 420; font-variant-numeric: tabular-nums; }
  .usage[aria-expanded='true'] :global(svg) { transform: rotate(180deg); }
  .breakdown {
    background: var(--surface-muted);
    color: var(--muted);
    padding: 14px 16px;
    border-radius: 16px;
    font-size: 13px;
    line-height: 1.65;
  }
  dl {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 24px;
    margin: 0 0 10px;
  }
  dd { margin: 0; font-size: 16px; font-weight: 600; font-variant-numeric: tabular-nums; }
  dd, code { color: var(--text); }
  p { margin: 0; }
  a { display: inline-block; padding-top: 8px; font-weight: 550; }
</style>
