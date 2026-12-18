<script>
  import Star from '@tabler/icons-svelte/icons/star';
  import Down from '@tabler/icons-svelte/icons/chevron-down';
  import { tick } from 'svelte';
  import { modelLabel } from './lib/monitor.js';
  let { models, targets, value = $bindable(), disabled, name = 'Model', favorites = $bindable() } = $props();
  let query = $state('');
  let popup,
    search = $state();
  const id = $props.id();
  const sections = ['Favorites', 'Latest', 'Codex', 'Claude Code', 'OpenRouter'];
  function group(slug) {
    if (slug.includes('/latest-')) return 'Latest';
    return { codex: 'Codex', claudecode: 'Claude Code', openrouter: 'OpenRouter' }[slug.split('/')[0]];
  }
  function star(slug) {
    favorites = favorites.includes(slug) ? favorites.filter((f) => f !== slug) : [...favorites, slug];
    try {
      localStorage.setItem('agentbridge.favorites', JSON.stringify(favorites));
    } catch {}
  }
  const matches = $derived(
    models
      .map((m) => m.slug)
      .filter((slug) =>
        [slug, modelLabel(slug), targets[slug]].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
      ),
  );
  const options = $derived(
    sections.map((section) => ({
      section,
      items: matches.filter((s) => (section === 'Favorites' ? favorites.includes(s) : group(s) === section)),
    })),
  );
  function choose(slug) {
    value = slug;
    popup.hidePopover();
  }
</script>

<button class="picker" {disabled} popovertarget={id} aria-label={name + ' · ' + value} title={value}>
  <span class="selected-label"><span>{modelLabel(value)}</span><Down size={16} /></span>
  <small>{targets[value] ? modelLabel(targets[value]) : value.split('/').slice(0, -1).join(' / ')}</small>
</button>
<div
  class="popup"
  {id}
  popover="auto"
  bind:this={popup}
  ontoggle={async (e) => {
    if (e.newState === 'open') {
      query = '';
      await tick();
      search.focus();
    }
  }}
>
  <input
    type="search"
    bind:this={search}
    bind:value={query}
    aria-label={'Search ' + name.toLowerCase()}
    placeholder="Find a model…"
    onkeydown={(e) => {
      if (e.key === 'Enter' && matches.length) choose(matches[0]);
    }}
  />
  {#each options as option}
    {#if option.items.length}
      <h4>{option.section}</h4>
      {#each option.items as slug}
        <div class="choice" class:selected={slug === value}>
          <button class="select" onclick={() => choose(slug)}
            >{slug}{#if targets[slug]}<small>{modelLabel(targets[slug])}</small>{/if}</button
          >
          <button
            class="star"
            aria-label={'Favorite ' + slug}
            aria-pressed={favorites.includes(slug)}
            onclick={() => star(slug)}
            ><Star size={16} fill={favorites.includes(slug) ? '#ffbb5a' : 'none'} /></button
          >
        </div>
      {/each}
    {/if}
  {/each}
  {#if !matches.length}<p>No matching models</p>{/if}
</div>

<style>
  .selected-label,
  .choice,
  .select {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .picker {
    min-width: 0;
    display: grid;
    justify-items: start;
    gap: 2px;
    font-size: 16px;
    font-weight: 640;
    padding: 4px 0;
    border-radius: 10px;
    text-align: left;
    grid-template-columns: minmax(0, 1fr);
  }
  .picker:hover { color: var(--accent); }
  .selected-label, .picker small { max-width: 100%; }
  .selected-label span, .picker small {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .selected-label :global(svg) { flex-shrink: 0; }
  .picker small { font-size: 13px; }
  small {
    font-size: 12px;
    color: var(--muted);
    font-weight: 420;
  }
  .popup {
    top: min(25dvh, calc(var(--header-height) + 65px));
    bottom: auto;
    margin: 0 auto;
    width: min(440px, 93vw);
    max-height: min(520px, 70dvh);
    border: 1px solid var(--border);
    border-radius: 22px;
    box-shadow: 0 12px 60px #48203622;
    padding: 0 14px 14px;
    color: inherit;
    font-size: 14px;
  }
  input {
    position: sticky;
    top: 0;
    width: 100%;
    padding: 16px 8px;
    font-size: 16px;
    border: 0;
    border-bottom: 1px solid var(--border);
    outline-offset: -3px;
  }
  h4 {
    margin: 14px 8px 6px;
    color: var(--muted);
    font-size: 13px;
  }
  .choice {
    border-radius: 11px;
  }
  .selected,
  .choice:hover {
    background: var(--surface-muted);
  }
  .select {
    padding: 10px 8px;
    text-align: left;
    flex: 1;
    justify-content: space-between;
    overflow-wrap: anywhere;
    flex-wrap: wrap;
  }
  .star {
    padding: 9px;
    color: var(--muted);
  }
</style>
