import test from 'node:test';
import assert from 'node:assert/strict';
import { tokenBreakdown, duration, filteredRequests, modelLabel, requestStatus, requestTitle, startedAt, projectSource } from './monitor.js';

const request = {
  request_id: 'chatcmpl-12345678', model: 'codex/gpt-6.1-sol',
  messages: [{ role: 'user', content: 'old message' }, { role: 'user', content: ' Review\n the webhook ' },
    { role: 'assistant', content: 'private reply' }],
};

test('titles are short user previews with sensible fallbacks for metadata and file-only calls', () => {
  assert.equal(requestTitle(request), 'Review the webhook');
  assert.equal(requestTitle({ ...request, messages: null }), request.request_id);
  assert.equal(requestTitle({ ...request, messages: [], attachments: [{ filename: 'report.pdf' }] }), 'report.pdf');
  assert.equal(modelLabel(request.model), 'GPT-6.1 Sol');
  assert.equal(modelLabel('claudecode/sonnet'), 'Claude Sonnet');
  assert.equal(modelLabel('openrouter/openai/gpt-4o'), 'GPT-4o');
  assert.equal(duration(0), '0ms');
  assert.equal(duration(1840), '1.84s');
  assert.equal(duration(undefined), '–');
});

test('status, model and free text filters compose and preserve existing aliases', () => {
  const failed = { ...request, error: 'Bad gateway' };
  const cancelled = { ...failed, timeline: { entries: [{ stage: 'finished', outcome: 'cancelled' }] } };
  const live = { ...request, is_active: true };
  const feed = [live, failed, request, cancelled];
  assert.equal(requestStatus(cancelled), 'Cancelled');
  assert.deepEqual(filteredRequests(feed, 'WebHook', 'Live', request.model), [live]);
  assert.deepEqual(filteredRequests(feed, 'gateway', 'Failed'), [failed]);
  assert.deepEqual(filteredRequests(feed, 'completed'), [request]);
  assert.deepEqual(filteredRequests(feed, '', 'Live', 'other'), []);
  assert.deepEqual(filteredRequests(feed, 'private reply'), []);
  assert.deepEqual(filteredRequests([{ request_id: 'a' }, { request_id: 'b', error: 'failed' }], 'ok'), [{ request_id: 'a' }]);
});

test('active starts follow elapsed time, and invalid timestamps remain unknown', () => {
  const now = Date.parse('2026-12-18T10:30:00Z');
  assert.equal(startedAt({ is_active: true, elapsed_s: 30 }, now), now - 30_000);
  assert.ok(Number.isNaN(startedAt({timestamp:'invalid'}, now)));
});

test('project badges distinguish automatic attribution and saved labels', () => {
  assert.equal(projectSource({}), '');
  assert.equal(projectSource({ project: 'demo' }), 'Saved label');
  for (const [source, label] of Object.entries({
    explicit: 'Caller label', repository: 'Local Git repository',
    runvault: 'Runvault bundle', 'runvault-service': 'Runvault service',
    'system-template': 'Local system template', 'backfill-template': 'Historical template match',
    'backfill-validation': 'Historical test run', 'backfill-request-id': 'Historical request ID',
  })) {
    assert.equal(projectSource({ project: 'demo', project_source: source }), label);
  }
});

test('model picker uses friendly family names while keeping the resolved version distinct', () => {
  assert.equal(modelLabel('codex/latest-sol'), 'Latest Sol');
  assert.equal(modelLabel('claudecode/latest-opus'), 'Latest Opus');
  assert.equal(modelLabel('codex/gpt-6.2-sol'), 'GPT-6.2 Sol');
  assert.equal(modelLabel('openrouter/vendor/latest-sol'), 'latest-sol');
});

test('usage preserves zero, never double counts cached input and omits unavailable fields', () => {
  assert.deepEqual(tokenBreakdown({
    prompt_tokens: 15427, completion_tokens: 7, prompt_tokens_details: { cached_tokens: 15000 },
  }), [['Input', 15427], ['Cached input', 15000], ['Output', 7], ['Total tokens', 15434]]);
  assert.deepEqual(tokenBreakdown({ prompt_tokens: 0, cached_input_tokens: 0 }), [['Input', 0], ['Cached input', 0]]);
  assert.deepEqual(tokenBreakdown({ total_tokens: 62 }), [['Total tokens', 62]]);
  assert.deepEqual(tokenBreakdown(null), []);
});
