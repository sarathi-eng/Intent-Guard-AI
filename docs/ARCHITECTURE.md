# IBAG-K — Intent-Based Autonomous Governance Kernel (Reference Implementation)

## System Architecture (text diagram)

1) **Dashboard (Streamlit)**
- User enters prompt (e.g., “Screen candidates for Senior Developer role”)
- Renders plan, allowed/blocked tool calls, live audit events, and compliance report

2) **Kernel API (FastAPI)**
- Orchestrates the governed session
- Forces GraphRAG grounding prior to sensitive actions
- Calls MCP Intent Proxy via JSON-RPC
- Stores audit events in SQLite and generates Article-11-style report
- Exposes REST + WebSocket feed for the dashboard

3) **Graph Service (FastAPI)**
- Lightweight Knowledge Graph (JSON)
- Provides deterministic lookups and traversal paths
- Emits `graph.lookup` spans and returns traversal paths to be logged

4) **MCP Intent Proxy (Node.js)**
- Receives JSON-RPC tool calls from the agent/kernel
- Extracts intent + action
- Checks OPA (Rego) policy (ALLOW/DENY + reason)
- If ALLOW → forwards to Tools API
- If DENY → blocks tool call and returns structured error
- Emits spans: `agent.session`, `llm.plan`, `policy.check`, `tool.call`

5) **Policy Engine (OPA)**
- Policy-as-code in Rego for HR recruitment high-risk use-case
- Denies sensitive attribute screening (e.g., political affiliation)

6) **Tools API (FastAPI)**
- Tools API (candidate search)
- Emits `tool.call` spans

7) **Observability Stack (OpenTelemetry Collector + Jaeger)**
- Services export OTLP spans to collector
- Collector exports traces to Jaeger UI for live trace inspection

## Key Guarantees Demonstrated
- **Intent-based tool gating**: policy checks occur before any tool execution.
- **Grounding requirement**: graph traversal evidence is logged before reasoning/tool use.
- **Auditability**: OTEL traces + structured audit DB records enable post-hoc compliance.
- **Compliance documentation**: Article-11 style report generated from the audit DB.
