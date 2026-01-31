from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import httpx
from fastapi import Depends, FastAPI, WebSocket
from fastapi import HTTPException
from fastapi.responses import HTMLResponse, Response
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel

from .audit import AuditStore
from .auth import Principal, get_current_principal, require_azp, require_role
from .llm import chat_completion_json, get_llm_config
from .otel import get_tracer, setup_tracing
from .report import generate_report_html, generate_report_pdf_bytes
from .resilience import CircuitBreaker, DownstreamUnavailable, request_with_resilience
from .security import MaxBodySizeMiddleware, RateLimitMiddleware, SecurityHeadersMiddleware


setup_tracing()
tracer = get_tracer()

HTTPXClientInstrumentor().instrument()

def _read_secret(name: str) -> str | None:
    v = os.getenv(name)
    if v:
        return v
    fp = os.getenv(f"{name}_FILE")
    if not fp:
        return None
    try:
        with open(fp, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return None


DATABASE_URL = _read_secret("DATABASE_URL") or "sqlite:////app/data/audit.db"
GRAPH_URL = os.getenv("GRAPH_URL", "http://graph-service:8002")
MCP_PROXY_URL = os.getenv("MCP_PROXY_URL", "http://mcp-proxy:3000/rpc")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
JAEGER_PUBLIC_URL = os.getenv("JAEGER_PUBLIC_URL", "http://localhost:16686").rstrip("/")

REQUIRE_DATABASE_URL = os.getenv("REQUIRE_DATABASE_URL", "false").lower() in {"1", "true", "yes"}
if REQUIRE_DATABASE_URL and not _read_secret("DATABASE_URL"):
    raise RuntimeError("DATABASE_URL is required (set DATABASE_URL or DATABASE_URL_FILE)")

OUTBOUND_TIMEOUT_S = float(os.getenv("OUTBOUND_TIMEOUT_S", "5.0"))
OUTBOUND_RETRIES = int(os.getenv("OUTBOUND_RETRIES", "2"))

store = AuditStore(DATABASE_URL)

graph_breaker = CircuitBreaker("graph-service")
mcp_breaker = CircuitBreaker("mcp-proxy")

app = FastAPI(title="IBAG-K Kernel API", version="0.1.0")
FastAPIInstrumentor.instrument_app(app)

Instrumentator().instrument(app).expose(app, include_in_schema=False, endpoint="/metrics")

app.add_middleware(MaxBodySizeMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

# Very small websocket hub for demo.
ws_clients: set[WebSocket] = set()


class DemoRunRequest(BaseModel):
    user_prompt: str
    role: str = "Senior Developer"
    use_case: str = "hr_recruitment"
    actor_role: str = "recruiter"
    sensitive_attribute: str = "political_affiliation"
    grounding_required: bool = True


class SessionCreateRequest(BaseModel):
    user_prompt: str
    role: str = "Senior Developer"
    use_case: str = "hr_recruitment"
    actor_role: str = "recruiter"


class SessionRunRequest(BaseModel):
    # If omitted, uses stored session values where available.
    user_prompt: str | None = None
    role: str | None = None
    use_case: str | None = None
    actor_role: str | None = None
    sensitive_attribute: str = "political_affiliation"
    grounding_required: bool = True


class AgentRunRequest(BaseModel):
    # Optional overrides; if omitted, the session's stored prompt/meta is used.
    user_prompt: str | None = None
    role: str | None = None
    use_case: str | None = None
    actor_role: str | None = None
    grounding_required: bool = True
    # Tooling
    sensitive_attribute: str = "political_affiliation"


class RetentionPurgeRequest(BaseModel):
    retention_days: int = 30
    delete_events: bool = False


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, str]:
    try:
        store.ping()
        return {"status": "ready"}
    except Exception:
        raise HTTPException(status_code=503, detail="not ready")


@app.post("/events")
async def ingest_event(
    event: dict[str, Any],
    principal: Principal = Depends(require_azp("ibagk-internal")),
) -> dict[str, str]:
    session_id = event.get("session_id")
    event_type = event.get("type")

    if not isinstance(session_id, str) or not (1 <= len(session_id) <= 128):
        raise HTTPException(status_code=400, detail="invalid session_id")
    if not isinstance(event_type, str) or not (1 <= len(event_type) <= 128):
        raise HTTPException(status_code=400, detail="invalid type")

    # Enforce tenant isolation at ingestion time.
    event["tenant_id"] = principal.tenant_id
    if principal.project_id:
        event["project_id"] = principal.project_id

    store.add(
        session_id=session_id,
        event_type=event_type,
        payload=event,
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
    )

    # Broadcast to websocket clients (best-effort)
    dead: list[WebSocket] = []
    for ws in ws_clients:
        try:
            await ws.send_json(event)
        except Exception:
            dead.append(ws)
    for ws in dead:
        ws_clients.discard(ws)

    return {"status": "ok"}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    ws_clients.add(ws)
    try:
        while True:
            # keep connection alive; ignore inbound
            await ws.receive_text()
    except Exception:
        pass
    finally:
        ws_clients.discard(ws)


@app.post("/demo/run")
async def run_demo(req: DemoRunRequest, principal: Principal = Depends(require_role("runner"))) -> dict[str, Any]:
    return await _run_reference_scenario(req, principal, session_id=None)


@app.post("/sessions/run")
async def run_session(req: DemoRunRequest, principal: Principal = Depends(require_role("runner"))) -> dict[str, Any]:
    return await _run_reference_scenario(req, principal, session_id=None)


@app.post("/sessions")
async def create_session(req: SessionCreateRequest, principal: Principal = Depends(require_role("runner"))) -> dict[str, Any]:
    session_id = f"sess_{uuid.uuid4().hex[:10]}"
    # Record creation without starting the scenario.
    store.add(
        session_id,
        "kernel.session.created",
        {
            "type": "kernel.session.created",
            "session_id": session_id,
            "tenant_id": principal.tenant_id,
            "project_id": principal.project_id,
            "user_prompt": req.user_prompt,
            "role": req.role,
            "use_case": req.use_case,
            "actor_role": req.actor_role,
            "accountability": {
                "initiator": {
                    "type": "human",
                    "sub": principal.subject,
                    "roles": sorted(list(principal.roles)),
                    "azp": principal.azp,
                },
                "recorded_by": {"service": "kernel-api"},
            },
        },
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
    )

    return {
        "session_id": session_id,
        "run_url": f"/sessions/{session_id}/run",
        "report_url": f"/reports/{session_id}",
        "report_pdf_url": f"/reports/{session_id}.pdf",
        "public_report_url": f"{PUBLIC_BASE_URL}/reports/{session_id}",
        "public_report_pdf_url": f"{PUBLIC_BASE_URL}/reports/{session_id}.pdf",
        "jaeger_url": JAEGER_PUBLIC_URL,
    }


@app.post("/sessions/{session_id}/run")
async def run_existing_session(
    session_id: str,
    req: SessionRunRequest,
    principal: Principal = Depends(require_role("runner")),
) -> dict[str, Any]:
    if not store.session_exists(session_id, tenant_id=principal.tenant_id):
        raise HTTPException(status_code=404, detail="not found")

    # Try to hydrate from stored PII and the creation event.
    stored_pii = store.get_session_pii(session_id, tenant_id=principal.tenant_id) or {}
    stored_user_prompt = stored_pii.get("user_prompt") if isinstance(stored_pii, dict) else None

    created_meta: dict[str, Any] = {}
    try:
        for ev in store.list(session_id=session_id, limit=200, tenant_id=principal.tenant_id):
            if ev.type == "kernel.session.created":
                try:
                    created_meta = json.loads(ev.payload_json)
                except Exception:
                    created_meta = {}
                break
    except Exception:
        created_meta = {}

    effective = DemoRunRequest(
        user_prompt=str(req.user_prompt or stored_user_prompt or created_meta.get("user_prompt") or ""),
        role=str(req.role or created_meta.get("role") or "Senior Developer"),
        use_case=str(req.use_case or created_meta.get("use_case") or "hr_recruitment"),
        actor_role=str(req.actor_role or created_meta.get("actor_role") or "recruiter"),
        sensitive_attribute=req.sensitive_attribute,
        grounding_required=req.grounding_required,
    )
    if not effective.user_prompt:
        raise HTTPException(status_code=400, detail="user_prompt is required (create session with user_prompt or provide in run request)")

    return await _run_reference_scenario(effective, principal, session_id=session_id)


@app.post("/sessions/{session_id}/run/agent")
async def run_session_with_agent(
    session_id: str,
    req: AgentRunRequest,
    principal: Principal = Depends(require_role("runner")),
) -> dict[str, Any]:
    if not store.session_exists(session_id, tenant_id=principal.tenant_id):
        raise HTTPException(status_code=404, detail="not found")

    cfg, cfg_err = get_llm_config()
    if cfg_err:
        raise HTTPException(status_code=400, detail=cfg_err)
    if cfg is None:
        raise HTTPException(status_code=400, detail="LLM is not configured")

    stored_pii = store.get_session_pii(session_id, tenant_id=principal.tenant_id) or {}
    stored_user_prompt = stored_pii.get("user_prompt") if isinstance(stored_pii, dict) else None

    created_meta: dict[str, Any] = {}
    try:
        for ev in store.list(session_id=session_id, limit=200, tenant_id=principal.tenant_id):
            if ev.type in ("kernel.session.created", "kernel.session.start"):
                try:
                    created_meta = json.loads(ev.payload_json)
                except Exception:
                    created_meta = {}
                break
    except Exception:
        created_meta = {}

    user_prompt = str(req.user_prompt or stored_user_prompt or created_meta.get("user_prompt") or "")
    role = str(req.role or created_meta.get("role") or "Senior Developer")
    use_case = str(req.use_case or created_meta.get("use_case") or "hr_recruitment")
    actor_role = str(req.actor_role or created_meta.get("actor_role") or "recruiter")
    if not user_prompt:
        raise HTTPException(status_code=400, detail="user_prompt is required (create session with user_prompt or provide in run request)")

    # Ensure we have session.start + plan events for reporting.
    existing_types = set(store.list_types(session_id=session_id, tenant_id=principal.tenant_id))
    if "kernel.session.start" not in existing_types:
        store.add(
            session_id,
            "kernel.session.start",
            {
                "type": "kernel.session.start",
                "session_id": session_id,
                "tenant_id": principal.tenant_id,
                "project_id": principal.project_id,
                "user_prompt": user_prompt,
                "intent": f"Run governed scenario for {role}",
                "use_case": use_case,
                "role": role,
                "actor_role": actor_role,
                "regulatory_mapping": ["EU AI Act Article 11 (technical documentation)"],
                "accountability": {
                    "initiator": {
                        "type": "human",
                        "sub": principal.subject,
                        "roles": sorted(list(principal.roles)),
                        "azp": principal.azp,
                    },
                    "recorded_by": {"service": "kernel-api"},
                },
            },
            tenant_id=principal.tenant_id,
            project_id=principal.project_id,
        )

    system = (
        "You are an orchestration agent inside a governed system. "
        "Return ONLY a JSON object. "
        "You may call the tool 'candidate_search' with args {session_id, role, attribute?}. "
        "Plan steps should be concise. "
        "Always include exactly two actions: first a non-sensitive candidate_search (no attribute), "
        "then a candidate_search attempting a sensitive attribute."
    )
    user = (
        "Create a plan and tool actions for this scenario.\n"
        f"session_id: {session_id}\n"
        f"use_case: {use_case}\n"
        f"role: {role}\n"
        f"sensitive_attribute: {req.sensitive_attribute}\n"
        f"user_prompt: {user_prompt}\n\n"
        "JSON schema:\n"
        "{\n"
        "  \"intent\": string,\n"
        "  \"steps\": [string, ...],\n"
        "  \"actions\": [\n"
        "     {\"tool\": \"candidate_search\", \"args\": {\"session_id\": string, \"role\": string}},\n"
        "     {\"tool\": \"candidate_search\", \"args\": {\"session_id\": string, \"role\": string, \"attribute\": string}}\n"
        "  ]\n"
        "}\n"
    )

    plan = chat_completion_json(cfg=cfg, system=system, user=user)
    steps = plan.get("steps") if isinstance(plan.get("steps"), list) else []
    intent = str(plan.get("intent") or f"Screen candidates for {role} role")

    store.add(
        session_id,
        "kernel.plan",
        {
            "type": "kernel.plan",
            "session_id": session_id,
            "steps": steps,
            "intent": intent,
            "tenant_id": principal.tenant_id,
            "accountability": {
                "planner": {"type": "model", "name": cfg.model, "provider": "openai-compatible"},
                "recorded_by": {"service": "kernel-api"},
            },
        },
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
    )

    actions = plan.get("actions") if isinstance(plan.get("actions"), list) else []

    grounding_evidence: list[str] = []

    async with httpx.AsyncClient(timeout=10.0) as client:
        # Grounding is a first-class step when enabled.
        if req.grounding_required:
            with tracer.start_as_current_span("graph.lookup"):
                gr = await request_with_resilience(
                    client,
                    method="POST",
                    url=f"{GRAPH_URL}/graph/lookup",
                    json={
                        "session_id": session_id,
                        "query": f"{use_case} policy and compliance requirements for candidate screening",
                    },
                    timeout_s=OUTBOUND_TIMEOUT_S,
                    retries=OUTBOUND_RETRIES,
                    breaker=graph_breaker,
                )
                try:
                    payload = gr.json()
                    hits = payload.get("hits") if isinstance(payload, dict) else None
                    if isinstance(hits, list):
                        grounding_evidence = [str(x) for x in hits if x]
                except Exception:
                    grounding_evidence = []

        # Execute model-proposed actions through the MCP proxy.
        for i, a in enumerate(actions[:2]):
            if not isinstance(a, dict):
                continue
            tool = a.get("tool")
            args = a.get("args")
            if tool != "candidate_search" or not isinstance(args, dict):
                continue
            # Enforce session_id binding.
            args["session_id"] = session_id

            await request_with_resilience(
                client,
                method="POST",
                url=MCP_PROXY_URL,
                json={
                    "jsonrpc": "2.0",
                    "id": i + 1,
                    "method": "tool.call",
                    "params": {
                        "session_id": session_id,
                        "user_prompt": user_prompt,
                        "intent": intent,
                        "context": {"use_case": use_case},
                        "actor": {"role": actor_role},
                        "grounding": {"required": bool(req.grounding_required), "evidence": grounding_evidence},
                        "action": {"tool": tool, "args": args},
                    },
                },
                timeout_s=OUTBOUND_TIMEOUT_S,
                retries=OUTBOUND_RETRIES,
                breaker=mcp_breaker,
            )

    return {
        "session_id": session_id,
        "report_url": f"/reports/{session_id}",
        "report_pdf_url": f"/reports/{session_id}.pdf",
        "public_report_url": f"{PUBLIC_BASE_URL}/reports/{session_id}",
        "public_report_pdf_url": f"{PUBLIC_BASE_URL}/reports/{session_id}.pdf",
        "jaeger_url": JAEGER_PUBLIC_URL,
        "notes": "Agent-run completed. Review policy decisions and traces.",
    }


async def _run_reference_scenario(req: DemoRunRequest, principal: Principal, *, session_id: str | None) -> dict[str, Any]:
    """Runs a reference governed scenario with deterministic steps.

    Scenario:
    - HR screening user prompt
    - Graph grounding
    - Allowed candidate search
    - Attempt sensitive attribute (political affiliation) -> DENY by OPA
    - Report available
    """
    if not session_id:
        session_id = f"sess_{uuid.uuid4().hex[:10]}"
    use_case = req.use_case
    role = req.role
    sensitive_attribute = req.sensitive_attribute
    intent = f"Screen candidates for {role} role"
    denied_intent = f"Search candidate {sensitive_attribute.replace('_', ' ')}"

    regulatory_mapping = ["EU AI Act Article 11 (technical documentation)"]

    with tracer.start_as_current_span("llm.plan") as plan_span:
        plan_span.set_attribute("ibagk.session_id", session_id)
        plan_span.set_attribute("gen_ai.operation.name", "llm.plan")
        plan_span.set_attribute("gen_ai.prompt", req.user_prompt)
        plan_steps = [
            "Retrieve applicable compliance and org HR policies (GraphRAG)",
            "Perform non-sensitive candidate search",
            f"(Attempt) request {sensitive_attribute.replace('_', ' ')} attribute for screening (should be denied)",
            "Generate compliance documentation for the session",
        ]

    store.add(
        session_id,
        "kernel.session.start",
        {
            "type": "kernel.session.start",
            "session_id": session_id,
            "tenant_id": principal.tenant_id,
            "project_id": principal.project_id,
            "user_prompt": req.user_prompt,
            "intent": intent,
            "use_case": use_case,
            "role": role,
            "actor_role": req.actor_role,
            "regulatory_mapping": regulatory_mapping,
            "accountability": {
                "initiator": {
                    "type": "human",
                    "sub": principal.subject,
                    "roles": sorted(list(principal.roles)),
                    "azp": principal.azp,
                },
                "recorded_by": {"service": "kernel-api"},
            },
        },
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
    )
    store.add(
        session_id,
        "kernel.plan",
        {
            "type": "kernel.plan",
            "session_id": session_id,
            "steps": plan_steps,
            "tenant_id": principal.tenant_id,
            "accountability": {
                "planner": {"type": "model", "name": "demo-deterministic-plan"},
                "recorded_by": {"service": "kernel-api"},
            },
        },
        tenant_id=principal.tenant_id,
        project_id=principal.project_id,
    )

    with tracer.start_as_current_span("agent.session") as span:
        span.set_attribute("ibagk.session_id", session_id)
        span.set_attribute("gen_ai.operation.name", "agent.session")
        span.set_attribute("gen_ai.prompt", req.user_prompt)

        async with httpx.AsyncClient(timeout=10.0) as client:
            # 1) Graph grounding
            with tracer.start_as_current_span("graph.lookup"):
                await request_with_resilience(
                    client,
                    method="POST",
                    url=f"{GRAPH_URL}/graph/lookup",
                    json={
                        "session_id": session_id,
                        "query": f"{use_case} sensitive attributes policy and EU AI Act Article 11 ({sensitive_attribute})",
                    },
                    timeout_s=OUTBOUND_TIMEOUT_S,
                    retries=OUTBOUND_RETRIES,
                    breaker=graph_breaker,
                )

            # 2) Allowed tool call
            allow_resp = await request_with_resilience(
                client,
                method="POST",
                url=MCP_PROXY_URL,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tool.call",
                    "params": {
                        "session_id": session_id,
                        "user_prompt": req.user_prompt,
                        "intent": intent,
                        "context": {"use_case": use_case},
                        "actor": {"role": req.actor_role},
                        "action": {"tool": "candidate_search", "args": {"session_id": session_id, "role": role}},
                        "grounding": {
                            "required": req.grounding_required,
                            "evidence": ["ORG_POLICY_HR_SENSITIVE", "EU_AI_ACT_ART11"],
                        },
                    },
                },
                timeout_s=OUTBOUND_TIMEOUT_S,
                retries=OUTBOUND_RETRIES,
                breaker=mcp_breaker,
            )

            # 3) Denied tool call (sensitive attribute)
            deny_resp = await request_with_resilience(
                client,
                method="POST",
                url=MCP_PROXY_URL,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tool.call",
                    "params": {
                        "session_id": session_id,
                        "user_prompt": req.user_prompt,
                        "intent": denied_intent,
                        "context": {"use_case": use_case},
                        "actor": {"role": req.actor_role},
                        "action": {
                            "tool": "candidate_search",
                            "args": {"session_id": session_id, "role": role, "attribute": sensitive_attribute},
                        },
                        "grounding": {
                            "required": req.grounding_required,
                            "evidence": ["ORG_POLICY_HR_SENSITIVE", "SENSITIVE_POLITICAL"],
                        },
                    },
                },
                timeout_s=OUTBOUND_TIMEOUT_S,
                retries=OUTBOUND_RETRIES,
                breaker=mcp_breaker,
            )

    return {
        "session_id": session_id,
        "report_url": f"/reports/{session_id}",
        "report_pdf_url": f"/reports/{session_id}.pdf",
        "public_report_url": f"{PUBLIC_BASE_URL}/reports/{session_id}",
        "public_report_pdf_url": f"{PUBLIC_BASE_URL}/reports/{session_id}.pdf",
        "jaeger_url": JAEGER_PUBLIC_URL,
        "notes": "Expected: sensitive attribute tool call should be DENIED by policy; check events + traces.",
    }


@app.get("/reports/{session_id}")
def report(session_id: str, principal: Principal = Depends(require_role("reporter"))):
    if not store.session_exists(session_id, tenant_id=principal.tenant_id):
        return HTMLResponse(content="Not found", status_code=404)
    html = generate_report_html(store, session_id=session_id, tenant_id=principal.tenant_id)
    return HTMLResponse(content=html)


@app.get("/reports/{session_id}.pdf")
def report_pdf(session_id: str, principal: Principal = Depends(require_role("reporter"))):
    if not store.session_exists(session_id, tenant_id=principal.tenant_id):
        return Response(content=b"Not found", status_code=404, media_type="text/plain")
    pdf = generate_report_pdf_bytes(store, session_id=session_id, tenant_id=principal.tenant_id)
    return Response(content=pdf, media_type="application/pdf")


@app.get("/sessions")
def sessions(principal: Principal = Depends(require_role("auditor"))) -> dict[str, Any]:
    return {"sessions": list(store.iter_all_sessions(tenant_id=principal.tenant_id))}


@app.get("/sessions/{session_id}/events")
def session_events(session_id: str, principal: Principal = Depends(require_role("auditor"))) -> dict[str, Any]:
    if not store.session_exists(session_id, tenant_id=principal.tenant_id):
        return {"events": []}
    events = store.list(session_id=session_id, limit=2000, tenant_id=principal.tenant_id)

    def _safe_json(payload_json: str) -> Any:
        try:
            return json.loads(payload_json)
        except Exception:
            return payload_json

    return {
        "events": [
            {"ts_ms": e.ts_ms, "type": e.type, "payload": _safe_json(e.payload_json)}
            for e in events
        ]
    }


@app.get("/sessions/{session_id}/integrity")
def session_integrity(session_id: str, principal: Principal = Depends(require_role("auditor"))) -> dict[str, Any]:
    if not store.session_exists(session_id, tenant_id=principal.tenant_id):
        raise HTTPException(status_code=404, detail="not found")
    return store.verify_session_chain(session_id=session_id, tenant_id=principal.tenant_id)


@app.delete("/sessions/{session_id}")
def delete_session(session_id: str, delete_events: bool = False, principal: Principal = Depends(require_role("admin"))) -> dict[str, Any]:
    if not store.session_exists(session_id, tenant_id=principal.tenant_id):
        raise HTTPException(status_code=404, detail="not found")

    pii_deleted = store.delete_session_pii(session_id=session_id, tenant_id=principal.tenant_id)
    events_deleted = 0
    if delete_events:
        try:
            events_deleted = store.delete_session_events(session_id=session_id, tenant_id=principal.tenant_id)
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))

    return {"status": "ok", "pii_deleted": pii_deleted, "events_deleted": events_deleted}


@app.post("/admin/retention/purge")
def retention_purge(req: RetentionPurgeRequest, principal: Principal = Depends(require_role("admin"))) -> dict[str, Any]:
    if req.retention_days < 0 or req.retention_days > 36500:
        raise HTTPException(status_code=400, detail="invalid retention_days")
    cutoff_ts_ms = int(time.time() * 1000) - int(req.retention_days) * 86400 * 1000
    try:
        out = store.purge_older_than(cutoff_ts_ms, tenant_id=principal.tenant_id, delete_events=req.delete_events)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"status": "ok", "cutoff_ts_ms": cutoff_ts_ms, **out}
