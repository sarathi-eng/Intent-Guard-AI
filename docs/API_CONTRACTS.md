# API Contracts (Reference Implementation)

## MCP Intent Proxy (JSON-RPC 2.0)

**Endpoint**: `POST /rpc`

**Method**: `tool.call`

**Request**:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tool.call",
  "params": {
    "session_id": "sess_123",
    "user_prompt": "Screen candidates for Senior Developer role",
    "intent": "Screen candidates for Senior Developer role",
    "context": { "use_case": "hr_recruitment" },
    "actor": { "role": "recruiter" },
    "grounding": {
      "required": true,
      "evidence": ["ORG_POLICY_HR_SENSITIVE", "EU_AI_ACT_ART11"]
    },
    "action": {
      "tool": "candidate_search",
      "args": { "session_id": "sess_123", "role": "Senior Developer", "attribute": "political_affiliation" }
    }
  }
}
```

**Success response**:

```json
{ "jsonrpc": "2.0", "id": 1, "result": { "candidates": [] } }
```

**Policy deny response**:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "error": {
    "code": 403,
    "message": "Tool call blocked by policy",
    "data": { "reason": "DENY: tool 'candidate_search' requested sensitive attribute 'political_affiliation'" }
  }
}
```

## Kernel API (FastAPI)

- `POST /sessions`
  - Creates a new session and records initial metadata
  - Returns: `{ session_id, run_url, report_url, report_pdf_url, jaeger_url, ... }`

- `POST /sessions/{session_id}/run`
  - Executes the governed scenario for an existing session
  - Body: `{ "sensitive_attribute": "...", "grounding_required": true, ...optional overrides... }`

- `POST /sessions/{session_id}/run/agent` (optional)
  - Executes the run using an LLM planner (requires LLM env config)

- `POST /sessions/run`
  - Runs the reference governed scenario (deterministic steps)
  - Body: `{ "user_prompt": "...", "role": "...", "use_case": "...", ... }`
  - Returns: `{ session_id, report_url, report_pdf_url, jaeger_url, ... }`

- `POST /demo/run` (compat alias)
  - Same behavior as `/sessions/run`

- `POST /events`
  - Internal event ingestion from proxy/tools/graph
  - Body: JSON event object

- `GET /reports/{session_id}` (HTML)
- `GET /reports/{session_id}.pdf` (PDF)

- `GET /sessions/{session_id}/events`
  - Returns all stored audit events for that session

- `GET /sessions/{session_id}/integrity`
  - Verifies the tamper-evident hash chain for the session audit log
  - Returns: `{ ok: bool, events?: number, reason?: string, bad_seq?: number }`

- `DELETE /sessions/{session_id}`
  - Admin-only deletion for compliance operations
  - Always deletes session PII record (if present)
  - Optional: `?delete_events=true` (only if audit event deletion is enabled)

- `POST /admin/retention/purge`
  - Admin-only retention helper
  - Body: `{ "retention_days": 30, "delete_events": false }`

- `GET /ws` (WebSocket)
  - Broadcast-only feed of ingested audit events

## Graph Service

- `POST /graph/lookup`
  - Body: `{ session_id, query }`
  - Returns: `{ hits: [...], traversal: [...] }`

- `POST /graph/path`
  - Body: `{ session_id, start, goal }`
  - Returns: `{ path: [nodeId...] }`

## Tools API

- `POST /tools/candidate_search`
  - Body: `{ session_id, role, attribute? }`
  - Returns: candidates from the configured data source

## Audit Event Shape

All services send events to `kernel-api /events`.

Minimum fields:

```json
{
  "type": "policy.decision.blocked",
  "session_id": "sess_...",
  "trace_id": "...",
  "span_id": "..."
}

PII handling note:
- Session-level PII like `user_prompt` is stored separately in the Kernel audit store (not inside the event payload).
- Events will contain a placeholder like `"user_prompt": "<stored_separately>"`.
```
