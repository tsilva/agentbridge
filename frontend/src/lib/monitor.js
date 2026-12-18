// Python offsets count Unicode code points, while JavaScript strings count UTF-16 units.
export const streamOffset = (text) => Array.from(text || '').length;

export function needsDetailRefresh(detail, requests) {
  return (
    !!detail?.is_active &&
    !requests.some((request) => request.request_id === detail.request_id && request.is_active)
  );
}

export function requestStatus(request) {
  if (request.is_active) return 'Live';
  if (
    request.cancelled ||
    request.timeline?.entries?.some((entry) => entry.stage === 'finished' && entry.outcome === 'cancelled')
  )
    return 'Cancelled';
  return request.error ? 'Failed' : 'Completed';
}

export function requestTitle(request) {
  if (request.preview) return request.preview.replace(/\s+/g, ' ');
  const last =
    Array.isArray(request.messages) && request.messages.findLast((message) => message?.role === 'user');
  const text =
    typeof last?.content === 'string' ? last.content.trim().slice(0, 160).replace(/\s+/g, ' ') : '';
  return text || request.attachments?.[0]?.filename || request.request_id;
}

export function modelLabel(model) {
  if (!model) return 'Unknown model';
  const name = model.split('/').pop();
  if (/^(codex|claudecode)\/latest-/.test(model)) {
    return name.replaceAll('-', ' ').replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
  }
  if (name.startsWith('latest-')) return name;
  if (model.startsWith('claudecode/')) return 'Claude ' + name.charAt(0).toUpperCase() + name.slice(1);
  return name
    .replace(/^gpt-/i, 'GPT-')
    .replace(/-(sol|luna|terra|astra)$/, (_, word) => ' ' + word[0].toUpperCase() + word.slice(1));
}

export function filteredRequests(requests, filter, status = 'All', model = '') {
  const query = filter.trim().toLowerCase();
  return requests.filter((request) => {
    const state = requestStatus(request);
    if ((model && model !== request.model) || (status !== 'All' && state !== status)) return false;
    const alias = request.is_active
      ? request.stream === false
        ? 'active'
        : 'streaming'
      : request.error
        ? 'error'
        : 'ok';
    return (
      !query ||
      [
        request.request_id,
        request.model,
        modelLabel(request.model),
        requestTitle(request),
        state,
        alias,
        request.error,
        request.dashboard?.project,
        request.dashboard?.operation,
        request.dashboard?.requested_model,
        request.dashboard?.resolved_model,
      ]
        .join(' ')
        .toLowerCase()
        .includes(query)
    );
  });
}

export function startedAt(request, now) {
  if (request.is_active && Number.isFinite(request.elapsed_s)) return now - request.elapsed_s * 1000;
  return Date.parse(request.timestamp);
}

export function duration(ms) {
  if (!Number.isFinite(ms)) return '–';
  return ms < 1000 ? Math.round(ms) + 'ms' : Number((ms / 1000).toFixed(2)) + 's';
}

export function projectSource(metadata) {
  if (!metadata?.project) return '';
  switch (metadata.project_source) {
    case 'runvault': return 'Runvault bundle';
    case 'runvault-service': return 'Runvault service';
    case 'repository': return 'Local Git repository';
    case 'explicit': return 'Caller label';
    case 'system-template': return 'Local system template';
    case 'backfill-request-id': return 'Historical request ID';
    case 'backfill-saved-payload': return 'Historical request match';
    case 'backfill-template':
    case 'backfill-saved-template': return 'Historical template match';
    case 'backfill-probe':
    case 'backfill-validation':
    case 'backfill-test': return 'Historical test run';
    default: return 'Saved label';
  }
}

// Cached input is a subset of input. Missing counts are different from reported zeroes.
export function tokenBreakdown(usage) {
  const input = usage?.prompt_tokens;
  const output = usage?.completion_tokens;
  const cached = usage?.prompt_tokens_details?.cached_tokens ?? usage?.cached_input_tokens;
  const total = usage?.total_tokens ?? (Number.isFinite(input) && Number.isFinite(output) ? input + output : null);
  return [
    ['Input', input],
    ['Cached input', cached],
    ['Output', output],
    ['Total tokens', total],
  ].filter(([, count]) => Number.isFinite(count));
}
