const test = require('node:test');
const assert = require('node:assert/strict');

const { buildApp } = require('../src/app');

function jsonResponse(obj, { status = 200 } = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() {
      return obj;
    },
  };
}

test('invalid json-rpc request returns -32600', async () => {
  const app = buildApp({
    fetchImpl: async () => jsonResponse({}),
  });

  const res = await app.inject({
    method: 'POST',
    url: '/rpc',
    payload: { jsonrpc: '2.0', id: 1, method: 'bad.method', params: {} },
  });

  assert.equal(res.statusCode, 400);
  const body = res.json();
  assert.equal(body.error.code, -32600);
});

test('policy DENY blocks tool call', async () => {
  const fetchImpl = async (url) => {
    if (String(url).includes('/v1/data/ibagk/decision')) {
      return jsonResponse({ result: { allow: false, reason: 'DENY: sensitive' } });
    }
    // event ingest
    return jsonResponse({ ok: true });
  };

  const app = buildApp({ fetchImpl, kernelEventIngestUrl: 'http://kernel/events' });

  const res = await app.inject({
    method: 'POST',
    url: '/rpc',
    payload: {
      jsonrpc: '2.0',
      id: 2,
      method: 'tool.call',
      params: {
        session_id: 'sess',
        user_prompt: 'Screen candidates',
        intent: 'Search candidate political affiliation',
        context: { use_case: 'hr_recruitment' },
        grounding: { required: true, evidence: ['ORG_POLICY_HR_SENSITIVE'] },
        action: { tool: 'candidate_search', args: { attribute: 'political_affiliation' } },
      },
    },
  });

  assert.equal(res.statusCode, 200);
  const body = res.json();
  assert.equal(body.error.code, 403);
  assert.match(body.error.data.reason, /DENY/);
});

test('policy ALLOW forwards tool call', async () => {
  const fetchImpl = async (url) => {
    const u = String(url);
    if (u.includes('/v1/data/ibagk/decision')) {
      return jsonResponse({ result: { allow: true, reason: 'ok' } });
    }
    if (u.includes('/tools/candidate_search')) {
      return jsonResponse({ candidates: [{ id: 'cand_001' }] });
    }
    // event ingest
    return jsonResponse({ ok: true });
  };

  const app = buildApp({ fetchImpl, kernelEventIngestUrl: 'http://kernel/events', toolsApiUrl: 'http://tools' });

  const res = await app.inject({
    method: 'POST',
    url: '/rpc',
    payload: {
      jsonrpc: '2.0',
      id: 3,
      method: 'tool.call',
      params: {
        session_id: 'sess',
        user_prompt: 'Screen candidates',
        intent: 'Non-sensitive search',
        context: { use_case: 'hr_recruitment' },
        grounding: { required: true, evidence: ['ORG_POLICY_HR_SENSITIVE'] },
        action: { tool: 'candidate_search', args: { session_id: 'sess', role: 'Senior Developer' } },
      },
    },
  });

  assert.equal(res.statusCode, 200);
  const body = res.json();
  assert.ok(body.result);
  assert.equal(body.result.candidates[0].id, 'cand_001');
});
