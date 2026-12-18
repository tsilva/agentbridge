import { buildUserContent } from './attachments.js';
import { streamResponse } from './stream.js';

export function createChat(
  initialModel,
  storage,
  transport = fetch,
  prepare = buildUserContent,
  replay = '',
) {
  const stateKey = 'agentbridge.chat.state.v1' + (replay ? '.' + replay : '');
  let system = $state('');
  let effort = $state('');
  let second = $state('');
  let lastTurn = $state(null);
  let options = $state({});
  let model = $state(initialModel);
  let draft = $state('');
  let files = $state([]);
  let conversation = $state([]);
  let messages = $state([]);
  let sending = $state(false);
  let status = $state('Checking');
  let destroyed = false;
  const controllers = new Set();

  function save() {
    try {
      storage.setItem(stateKey + '.draft', draft);
      storage.setItem(
        stateKey,
        JSON.stringify({
          model,
          system,
          effort,
          options,
          second,
          lastTurn,
          conversationMessages: conversation,
          renderedMessages: messages,
        }),
      );
    } catch {
      // Attachment data can exceed storage quota. Preserve visible history if possible.
      try {
        storage.setItem(
          stateKey,
          JSON.stringify({ model, conversationMessages: [], renderedMessages: messages }),
        );
      } catch {
        /* Keep the live chat usable. */
      }
    }
  }

  function restore(models) {
    try {
      draft = storage.getItem(stateKey + '.draft') || '';
      const saved = JSON.parse(storage.getItem(stateKey) || 'null');
      if (!saved || !Array.isArray(saved.renderedMessages)) return;
      if (models.some((item) => item.slug === saved.model) || (replay && saved.model)) model = saved.model;
      system = saved.system || '';
      effort = saved.effort || '';
      second = saved.second || '';
      options = saved.options || {};
      lastTurn = saved.lastTurn || null;
      conversation = Array.isArray(saved.conversationMessages) ? saved.conversationMessages : [];
      messages = saved.renderedMessages.map((message) =>
        message.pendingRequest
          ? {
              role: 'error',
              status: 0,
              statusText: 'Request interrupted',
              requestId: message.requestId,
              retryRequest: message.pendingRequest,
            }
          : message,
      );
      if (messages.some((message) => message.role === 'error')) status = 'Error';
      save();
      return true;
    } catch {
      /* Ignore unavailable storage or malformed saved state. */
    }
  }

  function loadReplay(body) {
    model = body.model;
    system = body.messages
      .filter((m) => m.role === 'system')
      .map((m) => m.content)
      .join('\n\n');
    const history = body.messages.filter((m) => m.role !== 'system');
    const last = history.findLastIndex((m) => m.role === 'user');
    conversation = history.slice(0, last);
    messages = conversation.map((m) => ({ role: m.role, text: m.content, messageId: crypto.randomUUID() }));
    draft = history[last]?.content || '';
    effort = body.reasoning_effort || '';
    options = { temperature: body.temperature, max_tokens: body.max_tokens };
    save();
  }

  function appendError(statusCode, statusText, body, requestId, retryRequest) {
    messages.push({ role: 'error', status: statusCode, statusText, body, requestId, retryRequest });
    status = 'Error';
    save();
  }

  function addFiles(selected) {
    for (const file of selected) {
      if (file.type.startsWith('image/') || file.type === 'application/pdf' || isText(file)) files.push(file);
      else
        appendError(0, 'Unsupported attachment', {
          error: {
            message: `${file.name} is not an image, PDF, or TXT file.`,
            type: 'invalid_attachment',
            code: 'unsupported_file_type',
          },
        });
    }
  }

  function isText(file) {
    return file.type === 'text/plain' || /\.txt$/i.test(file.name);
  }

  async function submit(payload, userMessageId, alternative = false) {
    status = 'Sending';
    const controller = new AbortController();
    controllers.add(controller);
    const start = performance.now();
    const pendingRequest = { payload, userMessageId, alternative };
    const assistantId = crypto.randomUUID();
    messages.push({
      role: 'assistant',
      messageId: assistantId,
      text: '',
      model: payload.model,
      pendingRequest,
      userMessageId,
      alternative,
      files: [],
    });
    save();
    let requestId;
    try {
      const response = await transport('/api/v1/chat/completions', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-AgentBridge-Project': 'Dashboard',
          'X-AgentBridge-Operation': replay ? 'Replay' : 'Chat',
        },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      requestId = response.headers.get('x-request-id');
      for (const message of messages) {
        if ((!alternative && message.messageId === userMessageId) || message.messageId === assistantId)
          message.requestId = requestId;
      }
      save();
      if (!response.ok) {
        const text = await response.text();
        let body;
        try {
          body = JSON.parse(text);
        } catch {
          body = { raw: text };
        }
        const error = new Error(response.statusText);
        Object.assign(error, { status: response.status, statusText: response.statusText, details: body });
        throw error;
      }
      let usage, resolved;
      const text = await streamResponse(
        response,
        (delta) => {
          const assistant = messages.find((message) => message.messageId === assistantId);
          if (assistant) assistant.text += delta;
        },
        (chunk) => {
          if (chunk.usage) usage = chunk.usage;
          if (chunk.model) resolved = chunk.model;
        },
      );
      const assistant = messages.find((message) => message.messageId === assistantId);
      if (assistant)
        Object.assign(assistant, {
          text,
          pendingRequest: null,
          usage,
          resolved,
          ms: performance.now() - start,
        });
      // Commit only successful turns, using the exact history that was submitted.
      // A successful comparison remains usable if the primary fails. A later
      // primary completion always takes precedence until the user picks a reply.
      if (!alternative || lastTurn?.userMessageId !== userMessageId) {
        conversation = [
          ...payload.messages.filter((m) => m.role !== 'system'),
          { role: 'assistant', content: text },
        ];
        lastTurn = { userMessageId, assistantId };
      }
      status = 'Healthy';
      save();
    } catch (error) {
      if (destroyed) return; // Preserve the pending request for reload recovery.
      messages = messages.filter((message) => message.messageId !== assistantId);
      appendError(
        error.status || 0,
        error.statusText || (error.type === 'stream_error' ? 'Stream failed' : 'Request failed'),
        error.details || { error: { message: error.message, type: 'network_error', code: 'request_failed' } },
        requestId,
        pendingRequest,
      );
    } finally {
      controllers.delete(controller);
    }
  }

  function prepared(target, history) {
    return {
      ...options,
      model: target,
      messages: system.trim() ? [{ role: 'system', content: system }, ...history] : history,
      stream: true,
      ...(effort && !target.startsWith('claudecode/') ? { reasoning_effort: effort } : {}),
    };
  }

  async function regenerate() {
    if (sending || !lastTurn || conversation.length < 2) return;
    sending = true;
    try {
      await submit(prepared(model, conversation.slice(0, -1)), lastTurn.userMessageId);
    } finally {
      sending = false;
    }
  }

  function useReply(message) {
    if (!lastTurn || message.userMessageId !== lastTurn.userMessageId || sending || message.pendingRequest)
      return;
    conversation = [...conversation.slice(0, -1), { role: 'assistant', content: message.text }];
    lastTurn.assistantId = message.messageId;
    save();
  }

  async function send() {
    if (sending || (!draft.trim() && !files.length)) return;
    sending = true;
    status = 'Sending';
    const draftSnapshot = draft;
    const payload = prepared(model, conversation);
    const compare = second && second !== model ? prepared(second, conversation) : null;
    const fileSnapshot = [...files];
    try {
      const content = await prepare(draftSnapshot.trim(), fileSnapshot);
      if (destroyed) return;
      const userMessage = { role: 'user', content };
      payload.messages = [...payload.messages, userMessage];
      if (compare) compare.messages = payload.messages;
      const userMessageId = crypto.randomUUID();
      messages.push({
        role: 'user',
        messageId: userMessageId,
        text:
          draftSnapshot.trim() ||
          `Attached ${fileSnapshot.length} file${fileSnapshot.length === 1 ? '' : 's'}`,
        files: fileSnapshot.map((file) => file.name),
      });
      if (draft === draftSnapshot) draft = '';
      files = files.filter((file) => !fileSnapshot.includes(file));
      save();
      await Promise.all([submit(payload, userMessageId), compare && submit(compare, userMessageId, true)]);
      if (messages.some((m) => m.retryRequest?.userMessageId === userMessageId)) status = 'Error';
    } catch (error) {
      if (!destroyed)
        appendError(0, 'Request preparation failed', {
          error: { message: error.message, type: 'request_preparation_error' },
        });
    } finally {
      sending = false;
    }
  }

  async function retry(message) {
    if (sending || !message.retryRequest) return;
    sending = true;
    const request = $state.snapshot(message.retryRequest);
    messages = messages.filter((item) => item !== message);
    try {
      await submit(request.payload, request.userMessageId, request.alternative);
    } finally {
      sending = false;
    }
  }

  return {
    get model() {
      return model;
    },
    set model(value) {
      model = value;
      save();
    },
    get draft() {
      return draft;
    },
    set draft(value) {
      draft = value;
      save();
    },
    get files() {
      return files;
    },
    get messages() {
      return messages;
    },
    get sending() {
      return sending;
    },
    get status() {
      return status;
    },
    set status(value) {
      status = value;
    },
    get system() {
      return system;
    },
    set system(value) {
      system = value;
      save();
    },
    get effort() {
      return effort;
    },
    set effort(value) {
      effort = value;
      save();
    },
    get second() {
      return second;
    },
    set second(value) {
      second = value;
      save();
    },
    get lastTurn() {
      return lastTurn;
    },
    restore,
    send,
    retry,
    addFiles,
    loadReplay,
    regenerate,
    useReply,
    removeFile(index) {
      files.splice(index, 1);
    },
    destroy() {
      destroyed = true;
      for (const controller of controllers) controller.abort();
    },
  };
}
