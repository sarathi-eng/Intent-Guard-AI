from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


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

import httpx
from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry import trace
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel

from .graph import JsonGraph
from .otel import get_tracer, setup_tracing


setup_tracing()
tracer = get_tracer()

HTTPXClientInstrumentor().instrument()

DATA_PATH = Path(os.getenv("GRAPH_DATA_PATH", "/app/data/graph.json"))
KERNEL_EVENT_INGEST_URL = os.getenv("KERNEL_EVENT_INGEST_URL")
OIDC_TOKEN_URL = os.getenv("OIDC_TOKEN_URL")
OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID")
OIDC_CLIENT_SECRET = _read_secret("OIDC_CLIENT_SECRET")

_token_cache: dict[str, Any] = {"access_token": None, "exp": 0.0}

app = FastAPI(title="IBAG-K Graph Service", version="0.1.0")
FastAPIInstrumentor.instrument_app(app)

Instrumentator().instrument(app).expose(app, include_in_schema=False, endpoint="/metrics")


def _load_graph() -> JsonGraph:
    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    return JsonGraph(payload)


graph = None


@app.on_event("startup")
def _startup() -> None:
    global graph
    graph = _load_graph()


class LookupRequest(BaseModel):
    session_id: str
    query: str
    start_node: str | None = None


class PathRequest(BaseModel):
    session_id: str
    start: str
    goal: str


async def _emit_event(event: dict[str, Any]) -> None:
    if not KERNEL_EVENT_INGEST_URL:
        return
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        event.setdefault("trace_id", format(ctx.trace_id, "032x"))
        event.setdefault("span_id", format(ctx.span_id, "016x"))
    try:
        headers: dict[str, str] = {}
        now = __import__("time").time()
        if OIDC_TOKEN_URL and OIDC_CLIENT_ID and OIDC_CLIENT_SECRET:
            if not _token_cache.get("access_token") or now >= float(_token_cache.get("exp") or 0.0):
                async with httpx.AsyncClient(timeout=5.0) as client:
                    tr = await client.post(
                        OIDC_TOKEN_URL,
                        data={
                            "grant_type": "client_credentials",
                            "client_id": OIDC_CLIENT_ID,
                            "client_secret": OIDC_CLIENT_SECRET,
                        },
                        headers={"content-type": "application/x-www-form-urlencoded"},
                    )
                    tr.raise_for_status()
                    payload = tr.json()
                    _token_cache["access_token"] = payload.get("access_token")
                    expires_in = float(payload.get("expires_in") or 60.0)
                    _token_cache["exp"] = now + max(10.0, expires_in - 10.0)
            if _token_cache.get("access_token"):
                headers["authorization"] = f"Bearer {_token_cache['access_token']}"

        async with httpx.AsyncClient(timeout=2.0) as client:
            await client.post(KERNEL_EVENT_INGEST_URL, json=event, headers=headers)
    except Exception:
        # best-effort in hackathon prototype
        return


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, str]:
    if graph is None:
        return {"status": "starting"}
    return {"status": "ready"}


@app.post("/graph/lookup")
async def lookup(req: LookupRequest) -> dict[str, Any]:
    # Deterministic mapping from query keywords to graph nodes.
    with tracer.start_as_current_span("graph.lookup") as span:
        span.set_attribute("ibagk.session_id", req.session_id)
        span.set_attribute("gen_ai.operation.name", "graph.lookup")
        span.set_attribute("gen_ai.prompt", req.query)

        q = req.query.lower()
        hits: list[str] = []
        if "article 11" in q or "art 11" in q or "technical documentation" in q:
            hits.append("EU_AI_ACT_ART11")
        if "sensitive" in q or "political" in q:
            hits.append("ORG_POLICY_HR_SENSITIVE")
            hits.append("SENSITIVE_POLITICAL")
        if "age" in q:
            hits.append("ORG_POLICY_HR_SENSITIVE")
            hits.append("SENSITIVE_AGE")
        if "gender" in q:
            hits.append("ORG_POLICY_HR_SENSITIVE")
            hits.append("SENSITIVE_GENDER")
        if "ethnic" in q:
            hits.append("ORG_POLICY_HR_SENSITIVE")
            hits.append("SENSITIVE_ETHNICITY")
        if "recruit" in q or "hr" in q:
            hits.append("USECASE_HR_RECRUIT")
        if "credit" in q or "scoring" in q or "loan" in q:
            hits.append("USECASE_CREDIT_SCORING")
        if "insurance" in q or "underwriting" in q:
            hits.append("USECASE_INSURANCE_UNDERWRITING")
        if "admission" in q or "university" in q or "education" in q:
            hits.append("USECASE_EDU_ADMISSIONS")
        if "candidate_search" in q or "candidate search" in q:
            hits.append("TOOL_CANDIDATE_SEARCH")

        hits = [h for h in hits if graph.get_node(h)]
        traversal = []
        for node_id in hits:
            traversal.append({"node_id": node_id, "neighbors": graph.neighbors(node_id)[:5]})

        await _emit_event(
            {
                "type": "graph.lookup",
                "session_id": req.session_id,
                "query": req.query,
                "hits": hits,
            }
        )

        return {
            "hits": [
                {"id": graph.get_node(h).id, "type": graph.get_node(h).type, "label": graph.get_node(h).label}
                for h in hits
            ],
            "traversal": traversal,
        }


@app.post("/graph/path")
async def path(req: PathRequest) -> dict[str, Any]:
    with tracer.start_as_current_span("graph.path") as span:
        span.set_attribute("ibagk.session_id", req.session_id)
        span.set_attribute("graph.start", req.start)
        span.set_attribute("graph.goal", req.goal)

        p = graph.shortest_path(req.start, req.goal)

        await _emit_event(
            {
                "type": "graph.path",
                "session_id": req.session_id,
                "start": req.start,
                "goal": req.goal,
                "path": p,
            }
        )

        return {"path": p}
