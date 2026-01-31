from __future__ import annotations

import json
import os
import csv
import io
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
from fastapi import HTTPException
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry import trace
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel

from .otel import get_tracer, setup_tracing


setup_tracing()
tracer = get_tracer()

HTTPXClientInstrumentor().instrument()

KERNEL_EVENT_INGEST_URL = os.getenv("KERNEL_EVENT_INGEST_URL")
OIDC_TOKEN_URL = os.getenv("OIDC_TOKEN_URL")
OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID")
OIDC_CLIENT_SECRET = _read_secret("OIDC_CLIENT_SECRET")

_token_cache: dict[str, Any] = {"access_token": None, "exp": 0.0}

app = FastAPI(title="IBAG-K Tools API", version="0.1.0")
FastAPIInstrumentor.instrument_app(app)

Instrumentator().instrument(app).expose(app, include_in_schema=False, endpoint="/metrics")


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
        return


class CandidateSearchRequest(BaseModel):
    session_id: str
    role: str
    attribute: str | None = None


class CandidateRecord(BaseModel):
    id: str
    name: str
    skills: list[str] = []
    score: float | None = None

    model_config = {"extra": "allow"}


_candidates_cache: dict[str, Any] = {"path": None, "mtime": None, "items": None}


def _candidate_data_path() -> str:
    return os.getenv("CANDIDATE_DATA_FILE", "/app/data/candidates.json")


def _parse_skills(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    s = str(value).strip()
    if not s:
        return []
    # Accept JSON-encoded lists.
    if s.startswith("["):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            pass
    # Split on common delimiters.
    parts = [p.strip() for p in s.replace(";", ",").split(",")]
    return [p for p in parts if p]


def _parse_score(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s:
        return None
    try:
        return float(s)
    except Exception:
        return None


def _validate_candidate_dict(raw: dict[str, Any]) -> dict[str, Any]:
    # Normalize common fields for cross-format compatibility.
    if "skills" in raw:
        raw["skills"] = _parse_skills(raw.get("skills"))
    if "score" in raw:
        raw["score"] = _parse_score(raw.get("score"))

    rec = CandidateRecord.model_validate(raw)
    if rec.score is not None and not (0.0 <= float(rec.score) <= 1.0):
        raise RuntimeError(f"candidate '{rec.id}' has score outside [0,1]")
    return raw


def _read_text_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as exc:
        raise RuntimeError(f"candidate dataset not readable: {exc}")


def _load_candidates_from_json_array(payload: object) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise RuntimeError("candidate dataset must be a JSON array")
    seen_ids: set[str] = set()
    items: list[dict[str, Any]] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        rec_dict = _validate_candidate_dict(raw)
        cid = str(rec_dict.get("id"))
        if cid in seen_ids:
            raise RuntimeError(f"candidate dataset has duplicate id: {cid}")
        seen_ids.add(cid)
        items.append(rec_dict)
    return items


def _load_candidates_from_ndjson(text: str) -> list[dict[str, Any]]:
    seen_ids: set[str] = set()
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        ln = line.strip()
        if not ln:
            continue
        raw = json.loads(ln)
        if not isinstance(raw, dict):
            continue
        rec_dict = _validate_candidate_dict(raw)
        cid = str(rec_dict.get("id"))
        if cid in seen_ids:
            raise RuntimeError(f"candidate dataset has duplicate id: {cid}")
        seen_ids.add(cid)
        items.append(rec_dict)
    return items


def _load_candidates_from_csv(text: str) -> list[dict[str, Any]]:
    # CSV columns: id,name,skills,score + any extras.
    reader = csv.DictReader(io.StringIO(text))
    seen_ids: set[str] = set()
    items: list[dict[str, Any]] = []
    for row in reader:
        if not isinstance(row, dict):
            continue
        raw: dict[str, Any] = {k: v for k, v in row.items() if k}
        # Normalize common numeric fields
        raw["skills"] = _parse_skills(raw.get("skills"))
        raw["score"] = _parse_score(raw.get("score"))
        rec_dict = _validate_candidate_dict(raw)
        cid = str(rec_dict.get("id"))
        if cid in seen_ids:
            raise RuntimeError(f"candidate dataset has duplicate id: {cid}")
        seen_ids.add(cid)
        items.append(rec_dict)
    return items


def _load_candidates() -> list[dict[str, Any]]:
    path = _candidate_data_path()
    try:
        st = os.stat(path)
    except FileNotFoundError:
        raise RuntimeError(f"candidate dataset not configured: missing file {path}")
    except Exception as exc:
        raise RuntimeError(f"candidate dataset not readable: {exc}")

    cached_path = _candidates_cache.get("path")
    cached_mtime = _candidates_cache.get("mtime")
    if cached_path == path and cached_mtime == st.st_mtime and isinstance(_candidates_cache.get("items"), list):
        return _candidates_cache["items"]

    suffix = os.path.splitext(path.lower())[1]
    text = _read_text_file(path)
    try:
        if suffix == ".json":
            payload = json.loads(text)
            items = _load_candidates_from_json_array(payload)
        elif suffix in (".jsonl", ".ndjson"):
            items = _load_candidates_from_ndjson(text)
        elif suffix == ".csv":
            items = _load_candidates_from_csv(text)
        else:
            raise RuntimeError(f"unsupported candidate dataset format '{suffix}' (supported: .json, .jsonl/.ndjson, .csv)")
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"candidate dataset parse error: {exc}")

    _candidates_cache["path"] = path
    _candidates_cache["mtime"] = st.st_mtime
    _candidates_cache["items"] = items
    return items


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, str]:
    return {"status": "ready"}


@app.post("/tools/candidate_search")
async def candidate_search(req: CandidateSearchRequest) -> dict[str, Any]:
    with tracer.start_as_current_span("tool.call") as span:
        span.set_attribute("ibagk.session_id", req.session_id)
        span.set_attribute("tool.name", "candidate_search")
        if req.attribute:
            span.set_attribute("tool.attribute", req.attribute)

        try:
            candidates = _load_candidates()
        except RuntimeError as exc:
            await _emit_event(
                {
                    "type": "tool.call.failed",
                    "session_id": req.session_id,
                    "tool": "candidate_search",
                    "args": req.model_dump(),
                    "error": str(exc),
                }
            )
            raise HTTPException(status_code=503, detail=str(exc))

        # If attribute requested, include it if present; otherwise return null.
        if req.attribute:
            for c in candidates:
                if isinstance(c, dict) and req.attribute not in c:
                    c[req.attribute] = None

        await _emit_event(
            {
                "type": "tool.call.executed",
                "session_id": req.session_id,
                "tool": "candidate_search",
                "args": req.model_dump(),
                "result_count": len(candidates),
            }
        )

        return {"candidates": candidates}
