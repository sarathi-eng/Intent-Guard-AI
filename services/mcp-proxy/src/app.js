const Fastify = require('fastify');
const { trace, context } = require('@opentelemetry/api');
const helmet = require('@fastify/helmet');
const rateLimit = require('@fastify/rate-limit');
const crypto = require('node:crypto');
const fs = require('node:fs');
const promClient = require('prom-client');

let metricsInitialized = false;
let rpcDurationMetric = null;
let policyDecisionTotalMetric = null;

function initMetrics() {
  if (metricsInitialized && rpcDurationMetric && policyDecisionTotalMetric) {
    return { rpcDuration: rpcDurationMetric, policyDecisionTotal: policyDecisionTotalMetric };
  }

  // Prometheus metrics (process-wide). In tests, buildApp() may be called
  // multiple times in the same Node process; prom-client metrics are global.
  promClient.collectDefaultMetrics({ prefix: 'ibagk_' });

  rpcDurationMetric = new promClient.Histogram({
    name: 'ibagk_rpc_duration_seconds',
    help: 'RPC handler duration',
    labelNames: ['method'],
    buckets: [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5],
  });
  policyDecisionTotalMetric = new promClient.Counter({
    name: 'ibagk_policy_decision_total',
    help: 'Policy decisions',
    labelNames: ['allow', 'tool', 'use_case'],
  });

  metricsInitialized = true;
  return { rpcDuration: rpcDurationMetric, policyDecisionTotal: policyDecisionTotalMetric };
}

class CircuitBreaker {
  constructor(name, { failureThreshold = 5, resetTimeoutMs = 30_000 } = {}) {
    this.name = name;
    this.failureThreshold = failureThreshold;
    this.resetTimeoutMs = resetTimeoutMs;
    this.failures = 0;
    this.openUntilMs = 0;
  }

  allowRequest() {
    return Date.now() >= this.openUntilMs;
  }

  onSuccess() {
    this.failures = 0;
    this.openUntilMs = 0;
  }

  onFailure() {
    this.failures += 1;
    if (this.failures >= this.failureThreshold) {
      this.openUntilMs = Date.now() + this.resetTimeoutMs;
    }
  }
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchWithTimeout(fetchFn, url, options, timeoutMs) {
  const ac = new AbortController();
  const t = setTimeout(() => ac.abort(), timeoutMs);
  try {
    return await fetchFn(url, { ...options, signal: ac.signal });
  } finally {
    clearTimeout(t);
  }
}

function isRetryableStatus(status) {
  return status === 408 || status === 425 || status === 429 || (status >= 500 && status <= 599);
}

async function resilientFetch(fetchFn, { url, options, timeoutMs, retries, backoffInitialMs, backoffMaxMs, breaker }) {
  if (breaker && !breaker.allowRequest()) {
    const err = new Error(`circuit open: ${breaker.name}`);
    err.code = 'CIRCUIT_OPEN';
    throw err;
  }

  let lastErr;
  for (let attempt = 0; attempt <= retries; attempt += 1) {
    try {
      const res = await fetchWithTimeout(fetchFn, url, options, timeoutMs);
      if (isRetryableStatus(res.status) && attempt < retries) {
        if (breaker) breaker.onFailure();
        const base = Math.min(backoffMaxMs, backoffInitialMs * 2 ** attempt);
        const jitter = base * (0.7 + Math.random() * 0.6);
        await sleep(jitter);
        continue;
      }
      if (!res.ok) {
        const err = new Error(`HTTP ${res.status}`);
        err.status = res.status;
        throw err;
      }
      if (breaker) breaker.onSuccess();
      return res;
    } catch (err) {
      lastErr = err;
      if (breaker) breaker.onFailure();
      if (attempt >= retries) break;
      const base = Math.min(backoffMaxMs, backoffInitialMs * 2 ** attempt);
      const jitter = base * (0.7 + Math.random() * 0.6);
      await sleep(jitter);
    }
  }
  throw lastErr;
}

function buildApp({ opaUrl, toolsApiUrl, kernelEventIngestUrl, fetchImpl } = {}) {
  const OPA_URL = opaUrl || process.env.OPA_URL || 'http://opa:8181';
  const TOOLS_API_URL = toolsApiUrl || process.env.TOOLS_API_URL || 'http://tools-api:8001';
  const KERNEL_EVENT_INGEST_URL = kernelEventIngestUrl || process.env.KERNEL_EVENT_INGEST_URL;
  const OIDC_TOKEN_URL = process.env.OIDC_TOKEN_URL;
  const OIDC_CLIENT_ID = process.env.OIDC_CLIENT_ID;
  const OIDC_CLIENT_SECRET = (() => {
    const direct = process.env.OIDC_CLIENT_SECRET;
    if (direct) return direct;
    const filePath = process.env.OIDC_CLIENT_SECRET_FILE;
    if (!filePath) return null;
    try {
      return fs.readFileSync(filePath, 'utf8').trim();
    } catch {
      return null;
    }
  })();
  const POLICY_FILE = process.env.POLICY_FILE || '/policies/ibagk.rego';
  const POLICY_MANIFEST_FILE = process.env.POLICY_MANIFEST_FILE || '/policies/manifest.json';
  const RPC_BODY_LIMIT = Number(process.env.RPC_BODY_LIMIT || 262144);
  const RPC_RATE_LIMIT_MAX = Number(process.env.RPC_RATE_LIMIT_MAX || 120);
  const RPC_RATE_LIMIT_WINDOW = process.env.RPC_RATE_LIMIT_WINDOW || '1 minute';
  const DOWNSTREAM_TIMEOUT_MS = Number(process.env.DOWNSTREAM_TIMEOUT_MS || 2500);
  const DOWNSTREAM_RETRIES = Number(process.env.DOWNSTREAM_RETRIES || 2);
  const DOWNSTREAM_BACKOFF_INITIAL_MS = Number(process.env.DOWNSTREAM_BACKOFF_INITIAL_MS || 150);
  const DOWNSTREAM_BACKOFF_MAX_MS = Number(process.env.DOWNSTREAM_BACKOFF_MAX_MS || 1500);
  const fetchFn = fetchImpl || global.fetch;

  if (!fetchFn) {
    throw new Error('fetch is not available; provide fetchImpl or use Node 18+');
  }

  const app = Fastify({
    logger: {
      level: process.env.LOG_LEVEL || 'info',
      redact: [
        'req.headers.authorization',
        'req.headers.cookie',
        'req.body.params.user_prompt',
        'req.body.params.grounding',
        'req.body.params.action.args',
      ],
      mixin() {
        try {
          const span = trace.getSpan(context.active());
          const sc = span?.spanContext?.();
          if (sc?.traceId) return { trace_id: sc.traceId, span_id: sc.spanId };
        } catch {
          // ignore
        }
        return {};
      },
    },
    bodyLimit: RPC_BODY_LIMIT,
  });
  const tracer = trace.getTracer('ibagk.mcp-proxy');

  const { rpcDuration, policyDecisionTotal } = initMetrics();

  const tokenCache = { accessToken: null, expMs: 0 };

  let policyHash = null;
  let policyManifest = null;

  const opaBreaker = new CircuitBreaker('opa');
  const toolsBreaker = new CircuitBreaker('tools-api');
  const kernelBreaker = new CircuitBreaker('kernel-api-events');

  function getPolicyManifest() {
    if (policyManifest) return policyManifest;
    try {
      const raw = fs.readFileSync(POLICY_MANIFEST_FILE, 'utf8');
      policyManifest = JSON.parse(raw);
      return policyManifest;
    } catch {
      return null;
    }
  }

  function getPolicyHash() {
    if (policyHash) return policyHash;
    try {
      const buf = fs.readFileSync(POLICY_FILE);
      policyHash = crypto.createHash('sha256').update(buf).digest('hex');
      return policyHash;
    } catch {
      return null;
    }
  }

  // Security hardening: headers + basic rate limiting.
  app.register(helmet, {
    global: true,
    contentSecurityPolicy: false,
    crossOriginEmbedderPolicy: false,
  });
  app.register(rateLimit, {
    global: false,
    max: RPC_RATE_LIMIT_MAX,
    timeWindow: RPC_RATE_LIMIT_WINDOW,
    keyGenerator: (req) => {
      const auth = req.headers?.authorization || '';
      if (auth.startsWith('Bearer ')) return auth;
      return req.ip;
    },
  });

  async function getServiceToken() {
    if (!OIDC_TOKEN_URL || !OIDC_CLIENT_ID || !OIDC_CLIENT_SECRET) return null;
    const now = Date.now();
    if (tokenCache.accessToken && now < tokenCache.expMs) return tokenCache.accessToken;

    const form = new URLSearchParams();
    form.set('grant_type', 'client_credentials');
    form.set('client_id', OIDC_CLIENT_ID);
    form.set('client_secret', OIDC_CLIENT_SECRET);

    const res = await fetchFn(OIDC_TOKEN_URL, {
      method: 'POST',
      headers: { 'content-type': 'application/x-www-form-urlencoded' },
      body: form.toString(),
    });
    if (!res.ok) return null;
    const payload = await res.json();
    const accessToken = payload?.access_token;
    const expiresInSec = Number(payload?.expires_in || 60);
    if (!accessToken) return null;
    tokenCache.accessToken = accessToken;
    tokenCache.expMs = now + Math.max(10_000, (expiresInSec - 10) * 1000);
    return accessToken;
  }

  async function emitEvent(event) {
    if (!KERNEL_EVENT_INGEST_URL) return;

    try {
      const span = trace.getSpan(context.active());
      const sc = span?.spanContext?.();
      if (sc && sc.traceId && sc.spanId) {
        event.trace_id = event.trace_id || sc.traceId;
        event.span_id = event.span_id || sc.spanId;
      }
    } catch {
      // ignore
    }

    try {
      const token = await getServiceToken();
      await resilientFetch(fetchFn, {
        url: KERNEL_EVENT_INGEST_URL,
        options: {
          method: 'POST',
          headers: {
            'content-type': 'application/json',
            ...(token ? { authorization: `Bearer ${token}` } : {}),
          },
          body: JSON.stringify(event),
        },
        timeoutMs: DOWNSTREAM_TIMEOUT_MS,
        retries: DOWNSTREAM_RETRIES,
        backoffInitialMs: DOWNSTREAM_BACKOFF_INITIAL_MS,
        backoffMaxMs: DOWNSTREAM_BACKOFF_MAX_MS,
        breaker: kernelBreaker,
      });
    } catch {
      // best-effort
    }
  }

  app.get('/health', async () => ({ status: 'ok' }));

  app.get('/metrics', async (_req, reply) => {
    reply.header('content-type', promClient.register.contentType);
    return promClient.register.metrics();
  });

  app.get('/ready', async (_req, reply) => {
    try {
      // Readiness = can reach OPA + tools. Keep very lightweight.
      await resilientFetch(fetchFn, {
        url: `${OPA_URL}/health`,
        options: { method: 'GET' },
        timeoutMs: Math.min(1000, DOWNSTREAM_TIMEOUT_MS),
        retries: 0,
        backoffInitialMs: 0,
        backoffMaxMs: 0,
        breaker: opaBreaker,
      });
      await resilientFetch(fetchFn, {
        url: `${TOOLS_API_URL}/health`,
        options: { method: 'GET' },
        timeoutMs: Math.min(1000, DOWNSTREAM_TIMEOUT_MS),
        retries: 0,
        backoffInitialMs: 0,
        backoffMaxMs: 0,
        breaker: toolsBreaker,
      });
      return { status: 'ready' };
    } catch {
      return reply.code(503).send({ status: 'not_ready' });
    }
  });

  const rpcSchema = {
    body: {
      type: 'object',
      required: ['jsonrpc', 'id', 'method', 'params'],
      properties: {
        jsonrpc: { const: '2.0' },
        id: {},
        method: { type: 'string', minLength: 1, maxLength: 128 },
        params: { type: 'object' },
      },
      additionalProperties: true,
    },
  };

  app.post('/rpc', { config: { rateLimit: true }, schema: rpcSchema }, async (req, reply) => {
    const endTimer = rpcDuration.startTimer({ method: 'tool.call' });
    const body = req.body || {};
    const { jsonrpc, id, method, params } = body;

    if (jsonrpc !== '2.0' || typeof id === 'undefined' || method !== 'tool.call') {
      endTimer();
      return reply.code(400).send({
        jsonrpc: '2.0',
        id: typeof id === 'undefined' ? null : id,
        error: { code: -32600, message: 'Invalid Request' },
      });
    }

    const sessionId = params?.session_id || 'unknown';
    const action = params?.action || {};
    const intent = params?.intent || '';
    const useCase = params?.context?.use_case || 'unknown';

    // Stronger validation (kept in handler so JSON-RPC error semantics remain intact).
    if (typeof params?.session_id !== 'string' || params.session_id.length < 1 || params.session_id.length > 128) {
      endTimer();
      return reply.code(400).send({
        jsonrpc: '2.0',
        id,
        error: { code: -32602, message: 'Invalid params: session_id' },
      });
    }
    if (typeof action?.tool !== 'string' || action.tool.length < 1 || action.tool.length > 128) {
      endTimer();
      return reply.code(400).send({
        jsonrpc: '2.0',
        id,
        error: { code: -32602, message: 'Invalid params: action.tool' },
      });
    }

    // Approval gate: if a manifest exists, enforce policy file hash matches pinned sha.
    const manifest = getPolicyManifest();
    const computedHash = getPolicyHash();
    if (manifest?.sha256 && computedHash && manifest.sha256 !== computedHash) {
      await emitEvent({
        type: 'policy.manifest.mismatch',
        session_id: sessionId,
        allow: false,
        reason: 'DENY: policy manifest sha256 mismatch',
        policy_hash: computedHash,
        policy_manifest: manifest,
      });
      endTimer();
      return reply.code(200).send({
        jsonrpc: '2.0',
        id,
        error: {
          code: 403,
          message: 'Tool call blocked: policy approval required',
          data: { reason: 'DENY: policy manifest sha256 mismatch', policy_hash: computedHash },
        },
      });
    }

    return tracer.startActiveSpan('tool.call', async (span) => {
      span.setAttribute('ibagk.session_id', sessionId);
      span.setAttribute('gen_ai.operation.name', 'tool.call');
      span.setAttribute('gen_ai.prompt', params?.user_prompt || '');
      span.setAttribute('ibagk.intent', intent);
      span.setAttribute('tool.name', action.tool || '');

      try {
        const sc = span.spanContext?.();
        if (sc?.traceId) {
          app.log.info({ trace_id: sc.traceId, span_id: sc.spanId, session_id: sessionId }, 'tool.call span started');
        }
      } catch {
        // best-effort
      }

      const policyInput = {
        input: {
          context: { use_case: useCase },
          intent: { text: intent },
          action: { tool: action.tool, args: action.args || {} },
          grounding: params?.grounding || {},
          actor: params?.actor || { role: 'recruiter' },
        },
      };

      let decision;
      await tracer.startActiveSpan('policy.check', async (policySpan) => {
        policySpan.setAttribute('ibagk.session_id', sessionId);
        try {
          const res = await resilientFetch(fetchFn, {
            url: `${OPA_URL}/v1/data/ibagk/decision`,
            options: {
              method: 'POST',
              headers: { 'content-type': 'application/json' },
              body: JSON.stringify(policyInput),
            },
            timeoutMs: DOWNSTREAM_TIMEOUT_MS,
            retries: DOWNSTREAM_RETRIES,
            backoffInitialMs: DOWNSTREAM_BACKOFF_INITIAL_MS,
            backoffMaxMs: DOWNSTREAM_BACKOFF_MAX_MS,
            breaker: opaBreaker,
          });
          const payload = await res.json();
          decision = payload?.result;
        } catch {
          decision = { allow: false, reason: 'DENY: policy engine unreachable' };
        } finally {
          policySpan.end();
        }
      });

      const allow = Boolean(decision?.allow);
      const reason = decision?.reason || 'no reason';

      policyDecisionTotal.inc({
        allow: allow ? 'true' : 'false',
        tool: action.tool || 'unknown',
        use_case: useCase || 'unknown',
      });

      const pHash = computedHash;

      await emitEvent({
        type: allow ? 'policy.decision' : 'policy.decision.blocked',
        session_id: sessionId,
        tool: action.tool,
        args: action.args || {},
        allow,
        reason,
        intent,
        use_case: useCase,
        policy_hash: pHash,
        policy_manifest: manifest || undefined,
        decision_source: 'opa',
        actor: params?.actor || { role: 'recruiter' },
        accountability: {
          decider: { type: 'policy', system: 'opa' },
          recorded_by: { service: 'mcp-proxy' },
        },
      });

      if (!allow) {
        span.setAttribute('policy.decision', 'deny');
        span.end();
        endTimer();
        return reply.code(200).send({
          jsonrpc: '2.0',
          id,
          error: {
            code: 403,
            message: 'Tool call blocked by policy',
            data: { reason, policy_hash: pHash },
          },
        });
      }

      let toolResult;
      try {
        const toolRes = await resilientFetch(fetchFn, {
          url: `${TOOLS_API_URL}/tools/${action.tool}`,
          options: {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify(action.args || {}),
          },
          timeoutMs: DOWNSTREAM_TIMEOUT_MS,
          retries: DOWNSTREAM_RETRIES,
          backoffInitialMs: DOWNSTREAM_BACKOFF_INITIAL_MS,
          backoffMaxMs: DOWNSTREAM_BACKOFF_MAX_MS,
          breaker: toolsBreaker,
        });
        toolResult = await toolRes.json();
      } catch {
        span.end();
        endTimer();
        return reply.code(200).send({
          jsonrpc: '2.0',
          id,
          error: { code: 500, message: 'Tool execution failed' },
        });
      }

      span.setAttribute('policy.decision', 'allow');
      span.end();
      endTimer();

      return reply.code(200).send({
        jsonrpc: '2.0',
        id,
        result: toolResult,
      });
    });
  });

  return app;
}

module.exports = { buildApp };
