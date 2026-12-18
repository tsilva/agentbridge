<script>
  import { onMount, tick, untrack } from 'svelte';
  import './chat.css';
  import ModelPicker from './ModelPicker.svelte';
  import { replayBody } from './lib/replay.js';
  import { modelLabel } from './lib/monitor.js';
  import Header from './Header.svelte';
  import Arrow from '@tabler/icons-svelte/icons/arrow-up';
  import Attach from '@tabler/icons-svelte/icons/paperclip';
  import Compare from '@tabler/icons-svelte/icons/layout-columns';
  import Settings from '@tabler/icons-svelte/icons/adjustments-horizontal';
  import Robot from '@tabler/icons-svelte/icons/robot-face';
  import ReplyActions from './ReplyActions.svelte';
  import { createChat } from './lib/chat-state.svelte.js';
  import { markdownToHtml } from './lib/markdown.js';
  let { models, defaultModel } = $props();
  const replay = new URLSearchParams(location.search).get('replay') || '';
  const chat = untrack(() => createChat(defaultModel, sessionStorage, fetch, undefined, replay));
  let targets = $state({});
  let capacity = $state(null);
  const partner = $derived(
    models.find(
      (m) =>
        m.slug !== chat.model &&
        m.slug.startsWith(chat.model.split('/')[0] + '/') &&
        targets[m.slug] !== chat.model &&
        targets[chat.model] !== m.slug,
    )?.slug || models.find((m) => m.slug !== chat.model)?.slug,
  );
  let favorites = $state([]);
  let ready = $state(!replay);
  let replayError = $state('');
  const groups = $derived.by(() => {
    const list = [];
    for (const message of chat.messages) {
      const previous = list.at(-1)?.[0];
      if (
        message.alternative &&
        previous?.userMessageId === message.userMessageId &&
        list.at(-1).length === 1
      )
        list.at(-1).push(message);
      else list.push([message]);
    }
    return list;
  });
  let prompt = $state();
  let fileInput = $state();
  let messageList = $state();
  let dragging = $state(false);
  let copyError = $state('');

  onMount(() => {
    try {
      favorites = JSON.parse(localStorage.getItem('agentbridge.favorites') || '[]');
    } catch {}
    fetch('/dashboard/aliases')
      .then((r) => (r.ok ? r.json() : {}))
      .then((value) => (targets = value))
      .catch(() => {});
    if (chat.restore(models)) ready = true;
    else if (replay)
      fetch('/dashboard/request/' + encodeURIComponent(replay))
        .then(async (r) => {
          if (!r.ok) throw new Error('Request unavailable');
          const detail = await r.json();
          if (!detail.messages?.some((m) => m.role === 'user')) throw new Error('No user message to replay');
          chat.loadReplay(replayBody(detail));
          ready = true;
        })
        .catch((err) => (replayError = err.message));
    fetch('/health')
      .then((response) => {
        if (chat.status === 'Checking') chat.status = response.ok ? 'Healthy' : 'Error';
      })
      .catch(() => {
        if (chat.status === 'Checking') chat.status = 'Offline';
      });
    const pool = new EventSource('/dashboard/pool/stream');
    pool.onmessage = (e) => (capacity = JSON.parse(e.data));
    pool.onerror = () => (capacity = null);
    return () => {
      pool.close();
      chat.destroy();
    };
  });

  $effect(() => {
    chat.draft;
    if (prompt) {
      prompt.style.height = 'auto';
      prompt.style.height = Math.min(prompt.scrollHeight, 180) + 'px';
      prompt.style.overflowY = prompt.scrollHeight > 180 ? 'auto' : 'hidden';
    }
  });
  $effect(() => {
    chat.messages.map((message) => message.text);
    tick().then(() => {
      if (messageList) messageList.scrollTop = messageList.scrollHeight;
    });
  });
  async function copy(value) {
    try {
      await navigator.clipboard.writeText(value);
      copyError = '';
      return true;
    } catch {
      copyError = 'Could not copy to the clipboard.';
      return false;
    }
  }
  function details(message) {
    return JSON.stringify(
      {
        status: message.status,
        statusText: message.statusText,
        request_id: message.requestId || null,
        error: message.body?.error || message.body || null,
      },
      null,
      2,
    );
  }
</script>

<Header chat status={chat.status} online={chat.status === 'Healthy'} {capacity} />
<main class="main" class:wide={!!chat.second || groups.some((g) => g.length > 1)}>
  {#if !ready}<p role="status">{replayError || 'Preparing replay…'}</p>
    <a href="/dashboard/chat">Return to Chat</a>
  {:else}
    {#if replay}<div class="notice">
        Replay · Review logged text, system prompt and prior turns. Reattach files before sending. <a
          href="/dashboard/chat">Return to Chat</a
        >
      </div>{/if}
    <section class="tools" class:comparing={!!chat.second} aria-label="Model settings">
      <ModelPicker {models} {targets} bind:favorites bind:value={chat.model} disabled={chat.sending} />
      {#if chat.second}
        <span class="versus">vs</span>
        <ModelPicker
          models={models.filter((m) => m.slug !== chat.model)}
          {targets}
          bind:favorites
          bind:value={chat.second}
          disabled={chat.sending}
          name="Comparison model"
        />
      {/if}
      <div class="tool-actions">
        <button
          disabled={chat.sending || (!chat.second && !partner)}
          aria-pressed={!!chat.second}
          aria-label={chat.second ? 'End comparison' : 'Compare'}
          onclick={() => (chat.second = chat.second ? '' : partner)}
        >
          <Compare size={19} />{chat.second ? 'End' : 'Compare'}
        </button>
        <button popovertarget="settings" aria-label="Settings" class:configured={!!chat.system || !!chat.effort}>
          <Settings size={19} /><span>Settings</span>
        </button>
      </div>
      <div popover="auto" id="settings">
        <label
          >System prompt<textarea
            rows="5"
            bind:value={chat.system}
            disabled={chat.sending}
            placeholder="Optional instructions for this chat"
          ></textarea></label
        >
        {#if [chat.model, chat.second].some((s) => s && !s.startsWith('claudecode/'))}
          <label
            >Reasoning effort · Codex and supported OpenRouter models
            <select bind:value={chat.effort} disabled={chat.sending}
              >{#each ['', 'minimal', 'low', 'medium', 'high', 'xhigh'] as effort}<option value={effort}
                  >{effort || 'Model default'}</option
                >{/each}</select
            >
          </label>
        {/if}
        <button class="action-button" popovertarget="settings" popovertargetaction="hide">Done</button>
      </div>
    </section>
    {#if chat.second}<div class="notice">
        {chat.second === chat.model
          ? 'Select two different models.'
          : 'Send runs both models. Follow-ups use the first successful model in the pair unless you choose the other.'}
      </div>{/if}
    <section
      id="messages"
      class="messages"
      aria-label="Conversation"
      aria-live="polite"
      bind:this={messageList}
    >
      {#if !chat.messages.length}<div class="empty">
          <strong>Send a test message</strong>Type a message or attach a file to begin.
        </div>{/if}
      {#each groups as group}
        <div class:pair={group.length > 1} class="turn">
          {#each group as message}
            {#if message.role === 'error'}
              <article class="message error">
                <div class="error-title">Server error</div>
                <div class="error-summary">
                  {[message.status || '', message.statusText || 'Request failed']
                    .filter(Boolean)
                    .join(' ')}{message.body?.error?.message ? ': ' + message.body.error.message : ''}
                </div>
                <details class="error-details" open>
                  <summary>Details</summary>
                  <pre>{details(message)}</pre>
                </details>
                <div class="error-actions">
                  {#if message.retryRequest}<button
                      class="secondary"
                      disabled={chat.sending}
                      onclick={() => chat.retry(message)}>Retry</button
                    >{/if}
                  <button class="secondary" onclick={() => copy(details(message))}>Copy details</button>
                </div>
              </article>
            {:else}
              <article class="message {message.role}" data-message-id={message.messageId}
                aria-label={message.role === 'user' ? 'You' : 'Assistant'}>
                {#if message.role === 'assistant'}
                  <div class="message-header">
                    <Robot size={19} color="#ef696d" />
                    {message.model && (group.length > 1 || message.model !== chat.model)
                      ? modelLabel(message.model) : 'Assistant'}
                  </div>
                  {#if message.pendingRequest && !message.text}<div
                      class="message-body typing"
                      role="status"
                      aria-label="Assistant is typing"
                    >
                      <span class="typing-indicator" aria-hidden="true"
                        ><span></span><span></span><span></span></span
                      >
                    </div>
                  {:else}<div class="message-body markdown">{@html markdownToHtml(message.text)}</div>{/if}
                {:else}<div class="message-body">{message.text}</div>{/if}
                {#if message.files?.length}<div class="attached-files">
                    {#each message.files as name}<span class="file-pill">{name}</span>{/each}
                  </div>{/if}
                {#if message.role === 'assistant' && !message.pendingRequest}
                  {#key message.messageId}
                    <ReplyActions {chat} {message} {copy} />
                  {/key}
                {/if}
              </article>
            {/if}
          {/each}
        </div>
      {/each}
    </section>
    {#if copyError}<p role="alert">{copyError}</p>{/if}
    <form
      id="composer"
      class="composer"
      class:dragging
      aria-label="Message composer"
      onsubmit={(event) => {
        event.preventDefault();
        if (chat.model !== chat.second) chat.send();
      }}
      ondragover={(event) => {
        event.preventDefault();
        dragging = true;
      }}
      ondragleave={() => {
        dragging = false;
      }}
      ondrop={(event) => {
        event.preventDefault();
        dragging = false;
        chat.addFiles(event.dataTransfer.files);
      }}
    >
      <div class="drop-hint">Drop files to attach</div>
      <div id="attached-files" class="attached-files">
        {#each chat.files as file, index}<span class="file-pill"
            >{file.name}<button
              class="remove-file"
              type="button"
              aria-label={'Remove ' + file.name}
              onclick={() => chat.removeFile(index)}>×</button
            ></span
          >{/each}
      </div>
      <div class="input-row">
        <button
          id="attach-button"
          class="icon-button"
          title="Attach files"
          type="button"
          aria-label="Attach files"
          onclick={() => fileInput.click()}><Attach size={20} /></button
        >
        <textarea
          id="prompt"
          aria-label="Message"
          placeholder="Send a test message…"
          rows="1"
          bind:this={prompt}
          bind:value={chat.draft}
          onkeydown={(event) => {
            if (event.key === 'Enter' && !event.isComposing && !event.shiftKey && !event.altKey) {
              event.preventDefault();
              if (chat.model !== chat.second) chat.send();
            }
          }}
        ></textarea>
        <button
          id="send"
          class="primary"
          type="submit"
          aria-label="Send message"
          title="Send message"
          disabled={chat.sending || chat.model === chat.second || (!chat.draft.trim() && !chat.files.length)}
          ><Arrow size={20} /></button
        >
      </div>
      <input
        id="file-input"
        class="hidden-input"
        type="file"
        tabindex="-1"
        aria-hidden="true"
        multiple
        accept="image/*,application/pdf,text/plain,.txt"
        bind:this={fileInput}
        onchange={(event) => {
          chat.addFiles(event.currentTarget.files);
          event.currentTarget.value = '';
        }}
      />
    </form>
  {/if}
</main>

<style>
  .main.wide {
    width: min(1280px, 100%);
  }
  .turn {
    display: contents;
  }
  .turn.pair {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 24px;
  }
  .turn.pair .message {
    min-width: 0;
    width: 100%;
  }
  .tools {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 10px;
    border-bottom: 1px solid var(--border);
    padding: 9px 0;
    font-size: 14px;
  }
  .tools.comparing {
    grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto;
  }
  .versus { color: var(--muted); }
  .tool-actions, .tool-actions button {
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .tool-actions { margin-right: -8px; }
  .tool-actions button {
    justify-content: center;
    font-weight: 560;
    min-width: 40px;
    min-height: 42px;
    padding: 0 8px;
    border-radius: 14px;
  }
  .tool-actions button:hover, .tool-actions button[aria-pressed='true'] {
    background: var(--surface-muted);
    color: var(--accent);
  }
  .configured::after {
    content: '';
    width: 7px;
    height: 7px;
    background: var(--signal);
    border-radius: 50%;
  }
  @media (max-width: 420px) {
    .tool-actions span { display: none; }
    .tool-actions { gap: 0; }
  }
  @media (max-width: 620px) {
    .tools.comparing {
      grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
      gap: 2px 10px;
    }
    .comparing .tool-actions { grid-column: 1 / -1; justify-self: end; }
  }
  .notice {
    text-align: center;
    padding-top: 8px;
    font-size: 13px;
    color: var(--muted);
  }
  #settings {
    width: min(440px, 92vw);
    border: 1px solid var(--border);
    border-radius: 20px;
    box-shadow: 0 12px 60px #48203622;
    color: inherit;
    padding: 20px;
  }
  label {
    display: grid;
    gap: 10px;
    margin-bottom: 16px;
  }
  #settings textarea {
    width: 100%;
    min-height: 110px;
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 10px;
    resize: vertical;
  }
  @media (max-width: 680px) {
    .turn.pair {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
