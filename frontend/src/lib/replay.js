export function replayBody(detail) {
  const { stream, temperature, max_tokens } = detail.parameters || {};
  return {
    model: detail.dashboard?.requested_model || detail.model,
    messages: (detail.messages || []).map(({ role, content }) => ({ role, content })),
    stream: stream ?? true,
    temperature,
    max_tokens,
    reasoning_effort: detail.dashboard?.effort,
  };
}

export function asCurl(detail, origin) {
  const quote = (value) => "'" + value.replaceAll("'", "'\\''") + "'";
  return (
    'curl ' +
    quote(origin + '/api/v1/chat/completions') +
    " -H 'Content-Type: application/json' --data-binary " +
    quote(JSON.stringify(replayBody(detail)))
  );
}
