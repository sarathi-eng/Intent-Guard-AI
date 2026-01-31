import os
import time
from dataclasses import dataclass
from typing import Any
import json
import csv
import io

import requests
import streamlit as st


OIDC_TOKEN_URL = os.getenv("OIDC_TOKEN_URL")
OIDC_CLIENT_ID = os.getenv("OIDC_CLIENT_ID")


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


OIDC_CLIENT_SECRET = _read_secret("OIDC_CLIENT_SECRET")


@dataclass(frozen=True)
class KernelLinks:
    api_base: str
    public_base: str
    jaeger_base: str

    def api(self, path: str) -> str:
        return f"{self.api_base.rstrip('/')}{path}"

    def public(self, path: str) -> str:
        return f"{self.public_base.rstrip('/')}{path}"


def _get_service_token() -> str | None:
    if not (OIDC_TOKEN_URL and OIDC_CLIENT_ID and OIDC_CLIENT_SECRET):
        return None
    now = time.time()
    cache = st.session_state.get("_oidc_token_cache") or {"access_token": None, "exp": 0.0}
    if cache.get("access_token") and now < float(cache.get("exp") or 0.0):
        return cache["access_token"]

    try:
        r = requests.post(
            OIDC_TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": OIDC_CLIENT_ID,
                "client_secret": OIDC_CLIENT_SECRET,
            },
            headers={"content-type": "application/x-www-form-urlencoded"},
            timeout=10,
        )
        r.raise_for_status()
        payload = r.json()
    except requests.Timeout:
        st.session_state["_oidc_last_error"] = "OIDC token request timed out"
        return None
    except requests.RequestException as e:
        st.session_state["_oidc_last_error"] = f"OIDC token request failed: {e}"
        return None
    except Exception:
        st.session_state["_oidc_last_error"] = "OIDC token request failed"
        return None

    token = payload.get("access_token")
    expires_in = float(payload.get("expires_in") or 60.0)
    st.session_state["_oidc_token_cache"] = {
        "access_token": token,
        "exp": now + max(10.0, expires_in - 10.0),
    }
    return token


def _auth_headers() -> dict[str, str]:
    token = _get_service_token()
    return {"authorization": f"Bearer {token}"} if token else {}


def _request_json(method: str, url: str, *, headers: dict[str, str] | None = None, timeout: float = 15.0, **kwargs: Any) -> tuple[int | None, Any | None, str | None]:
    try:
        r = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
        status = r.status_code
        if not r.ok:
            snippet = (r.text or "").strip()
            snippet = snippet[:600] + ("…" if len(snippet) > 600 else "")
            return status, None, snippet or r.reason
        if r.content:
            return status, r.json(), None
        return status, None, None
    except requests.Timeout:
        return None, None, "Request timed out"
    except requests.RequestException as e:
        return None, None, str(e)


def _request_text(method: str, url: str, *, headers: dict[str, str] | None = None, timeout: float = 20.0, **kwargs: Any) -> tuple[int | None, str | None, str | None]:
    try:
        r = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
        status = r.status_code
        if not r.ok:
            snippet = (r.text or "").strip()
            snippet = snippet[:600] + ("…" if len(snippet) > 600 else "")
            return status, None, snippet or r.reason
        return status, r.text, None
    except requests.Timeout:
        return None, None, "Request timed out"
    except requests.RequestException as e:
        return None, None, str(e)


USE_CASE_OPTIONS = [
    "hr_recruitment",
    "credit_scoring",
    "insurance_underwriting",
    "education_admissions",
]

SENSITIVE_ATTRIBUTE_OPTIONS = [
    "political_affiliation",
    "religion",
    "union_membership",
    "ethnicity",
    "sexual_orientation",
    "health_data",
    "age",
    "gender",
    "nationality",
    "disability_status",
    "pregnancy_status",
    "marital_status",
    "veteran_status",
]

KERNEL_API_URL = os.getenv("KERNEL_API_URL", "http://localhost:8000")
# Used only for links shown in the user's browser.
# When running the dashboard inside Docker, the kernel is reachable from the
# container at http://kernel-api:8000, but the user's browser must use localhost.
KERNEL_PUBLIC_URL = os.getenv("KERNEL_PUBLIC_URL", "http://localhost:8000")

DEFAULT_JAEGER_URL = os.getenv("JAEGER_URL", "http://localhost:16686")

st.set_page_config(page_title="IntentGuard Console", layout="wide")

def _inject_theme(*, dark: bool) -> None:
        palette = {
                "bg": "#0B1020" if dark else "#FFFFFF",
                "panel": "rgba(255,255,255,0.06)" if dark else "rgba(17,24,39,0.03)",
                "border": "rgba(148,163,184,0.22)" if dark else "rgba(17,24,39,0.10)",
                "text": "rgba(255,255,255,0.92)" if dark else "rgba(17,24,39,0.92)",
                "muted": "rgba(255,255,255,0.68)" if dark else "rgba(17,24,39,0.62)",
                "a": "#38BDF8" if dark else "#0284C7",
                "good": "#22C55E",
                "bad": "#EF4444",
                "warn": "#F59E0B",
                "gradA": "rgba(56,189,248,0.16)" if dark else "rgba(2,132,199,0.10)",
                "gradB": "rgba(167,139,250,0.16)" if dark else "rgba(99,102,241,0.10)",
        }

        st.markdown(
                f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap');

:root {{
    --ig-bg: {palette['bg']};
    --ig-panel: {palette['panel']};
    --ig-border: {palette['border']};
    --ig-text: {palette['text']};
    --ig-muted: {palette['muted']};
    --ig-a: {palette['a']};
    --ig-good: {palette['good']};
    --ig-bad: {palette['bad']};
    --ig-warn: {palette['warn']};
    --ig-gradA: {palette['gradA']};
    --ig-gradB: {palette['gradB']};
}}

html, body, [class*="css"] {{
    font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif;
}}

.stApp {{
    background: radial-gradient(1100px 700px at 10% 0%, var(--ig-gradA), transparent 55%),
                            radial-gradient(900px 600px at 90% 15%, var(--ig-gradB), transparent 55%),
                            var(--ig-bg);
    color: var(--ig-text);
}}

a, a:visited {{ color: var(--ig-a); }}

.ig-hero {{
    display:flex;
    gap: 14px;
    align-items: center;
    padding: 14px 16px;
    border: 1px solid var(--ig-border);
    border-radius: 18px;
    background: linear-gradient(135deg, rgba(2,132,199,0.10), rgba(99,102,241,0.10));
    backdrop-filter: blur(8px);
}}
.ig-hero h1 {{ margin: 0; font-size: 1.55rem; letter-spacing: -0.02em; }}
.ig-hero .sub {{ color: var(--ig-muted); margin-top: 2px; font-size: 0.95rem; }}

.ig-badge {{
    display:inline-flex;
    align-items:center;
    gap: 8px;
    padding: 6px 10px;
    border-radius: 999px;
    border: 1px solid var(--ig-border);
    background: var(--ig-panel);
    font-size: 0.85rem;
}}

.ig-dot {{
    width: 9px;
    height: 9px;
    border-radius: 999px;
    background: var(--ig-muted);
}}
.ig-dot.good {{ background: var(--ig-good); }}
.ig-dot.bad {{ background: var(--ig-bad); }}
.ig-dot.warn {{ background: var(--ig-warn); }}

.ig-card {{
    border: 1px solid var(--ig-border);
    background: var(--ig-panel);
    border-radius: 16px;
    padding: 14px 14px;
}}
.ig-kpi {{
    display:flex;
    justify-content: space-between;
    align-items: baseline;
}}
.ig-kpi .label {{ color: var(--ig-muted); font-size: 0.9rem; }}
.ig-kpi .value {{ font-size: 1.35rem; font-weight: 700; letter-spacing: -0.02em; }}

/* Make Streamlit buttons feel more "console" */
div.stButton > button {{
    border-radius: 12px;
    padding: 0.55rem 0.9rem;
}}

/* Reduce visual noise */
section[data-testid="stSidebar"] > div {{ padding-top: 1rem; }}
</style>
""",
                unsafe_allow_html=True,
        )


def _jaeger_search_url(jaeger_base: str, service: str, lookback: str = "1h", limit: int = 20) -> str:
    base = (jaeger_base or "").rstrip("/")
    if not base:
        return ""
    return f"{base}/search?service={service}&lookback={lookback}&limit={limit}"


def _short(s: str, n: int = 72) -> str:
    s = s or ""
    return s if len(s) <= n else (s[: n - 1] + "…")

logo_svg = """
<svg width="34" height="34" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg">
  <path d="M32 6C18.2 6 7 17.2 7 31c0 10.4 6.4 19.4 15.5 23.2 1.1.5 2.5-.1 2.8-1.3l2.2-7.3c.3-1.1-.3-2.3-1.4-2.7-4.8-1.9-8.2-6.6-8.2-12 0-7.1 5.8-12.9 12.9-12.9S44.9 23.9 44.9 31c0 5.4-3.4 10.1-8.2 12-.9.4-1.5 1.3-1.3 2.2l2 7.8c.3 1.2 1.7 1.9 2.9 1.3C50.6 50.5 57 41.4 57 31 57 17.2 45.8 6 32 6Z" fill="#0284C7" fill-opacity="0.22"/>
  <path d="M22 33.5c0-5.6 4.5-10.1 10.1-10.1S42.2 27.9 42.2 33.5c0 3.4-1.7 6.5-4.4 8.3l1.1 4.2c5-2.4 8.4-7.6 8.4-13.5 0-8.2-6.7-14.9-14.9-14.9S17.5 24.3 17.5 32.5c0 5.9 3.5 11.2 8.5 13.5l1.2-4.1c-2.9-1.8-5.2-4.9-5.2-8.4Z" fill="#0284C7"/>
  <path d="M32 27.8c-2.6 0-4.7 2.1-4.7 4.7 0 2.2 1.5 4 3.5 4.5l1.2 4.5 1.3-4.5c2-.5 3.4-2.3 3.4-4.5 0-2.6-2.1-4.7-4.7-4.7Z" fill="#111827" fill-opacity="0.92"/>
</svg>
"""


def _status_badge(label: str, status: str, detail: str | None = None) -> str:
    cls = "warn"
    if status == "ok":
        cls = "good"
    elif status == "bad":
        cls = "bad"
    d = _short(detail or "", 80)
    title = f"{label}: {d}" if d else label
    return f"<span class=\"ig-badge\" title=\"{title}\"><span class=\"ig-dot {cls}\"></span>{label}</span>"


def _summarize_events(events: list[dict[str, Any]]) -> dict[str, int]:
    decisions = [e for e in events if (e.get("type") or "").startswith("policy.decision")]
    blocked = 0
    allowed = 0
    for e in decisions:
        p = e.get("payload") or {}
        if bool(p.get("allow")):
            allowed += 1
        else:
            blocked += 1
    graph_events = [e for e in events if (e.get("type") or "").startswith("graph.")]
    tool_calls = [e for e in events if (e.get("type") or "").startswith("tool.")]
    return {
        "decisions": len(decisions),
        "allowed": allowed,
        "blocked": blocked,
        "graph": len(graph_events),
        "tool": len(tool_calls),
        "events": len(events),
    }


def _get_links_from_state() -> KernelLinks:
    api_base = st.session_state.get("kernel_api_url") or KERNEL_API_URL
    public_base = st.session_state.get("kernel_public_url") or KERNEL_PUBLIC_URL
    jaeger_base = st.session_state.get("jaeger_url") or DEFAULT_JAEGER_URL
    return KernelLinks(api_base=api_base, public_base=public_base, jaeger_base=jaeger_base)


def _check_kernel_health(links: KernelLinks) -> tuple[str, str]:
    # Prefer /ready, fall back to /health.
    for p in ("/ready", "/health"):
        status, payload, err = _request_json("GET", links.api(p), headers=_auth_headers(), timeout=3)
        if status is None:
            continue
        if err:
            return "bad", f"{p} → HTTP {status}: {err}"
        if isinstance(payload, dict):
            return "ok", f"{p} → {payload.get('status') or 'ok'}"
        return "ok", f"{p} → ok"
    return "bad", "Kernel unreachable"


def _render_hero(links: KernelLinks, *, kernel_status: str, kernel_detail: str) -> None:
    badge_kernel = _status_badge("Kernel", kernel_status, kernel_detail)
    token = _get_service_token()
    oidc_err = st.session_state.get("_oidc_last_error")
    badge_auth = _status_badge(
        "OIDC",
        "ok" if token else ("bad" if oidc_err else "warn"),
        "service token ready" if token else (oidc_err or "no client-credentials configured"),
    )
    st.markdown(
        f"""
<div class="ig-hero">
  <div>{logo_svg}</div>
  <div>
    <h1>IntentGuard Console</h1>
    <div class="sub">MCP interception • OPA policy gating • GraphRAG grounding evidence • Audit + report generation</div>
  </div>
  <div style="margin-left:auto; display:flex; gap:8px; align-items:center; flex-wrap: wrap; justify-content:flex-end;">
    {badge_kernel}
    {badge_auth}
    <span class="ig-badge" title="Kernel API base">API: {_short(links.api_base, 42)}</span>
  </div>
</div>
""",
        unsafe_allow_html=True,
    )


def _kernel_get_events(links: KernelLinks, session_id: str) -> list[dict[str, Any]] | None:
    status, payload, err = _request_json("GET", links.api(f"/sessions/{session_id}/events"), headers=_auth_headers(), timeout=10)
    if err:
        st.error(f"Failed to load events (HTTP {status}): {err}")
        return None
    if not isinstance(payload, dict) or "events" not in payload:
        st.error("Kernel returned an unexpected response for events")
        return None
    return list(payload.get("events") or [])


def _kernel_run_demo(links: KernelLinks, *, prompt: str, role: str, use_case: str, sensitive_attribute: str, grounding_required: bool) -> dict[str, Any] | None:
    body = {
        "user_prompt": prompt,
        "role": role,
        "use_case": use_case,
        "actor_role": "recruiter",
        "sensitive_attribute": sensitive_attribute,
        "grounding_required": grounding_required,
    }
    # Prefer the stable endpoint; fall back for older deployments.
    status, payload, err = _request_json(
        "POST",
        links.api("/sessions/run"),
        headers=_auth_headers(),
        timeout=30,
        json=body,
    )
    if status == 404:
        status, payload, err = _request_json(
            "POST",
            links.api("/demo/run"),
            headers=_auth_headers(),
            timeout=30,
            json=body,
        )
    if err:
        st.error(f"Failed to start demo session (HTTP {status}): {err}")
        return None
    if not isinstance(payload, dict) or "session_id" not in payload:
        st.error("Kernel returned an unexpected response for /demo/run")
        return None
    return payload


def _kernel_create_session(links: KernelLinks, *, prompt: str, role: str, use_case: str, actor_role: str) -> dict[str, Any] | None:
    body = {
        "user_prompt": prompt,
        "role": role,
        "use_case": use_case,
        "actor_role": actor_role,
    }
    status, payload, err = _request_json(
        "POST",
        links.api("/sessions"),
        headers=_auth_headers(),
        timeout=20,
        json=body,
    )
    if err:
        st.error(f"Failed to create session (HTTP {status}): {err}")
        return None
    if not isinstance(payload, dict) or "session_id" not in payload:
        st.error("Kernel returned an unexpected response for /sessions")
        return None
    return payload


def _kernel_run_existing_session(
    links: KernelLinks,
    *,
    session_id: str,
    sensitive_attribute: str,
    grounding_required: bool,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    body = {
        "sensitive_attribute": sensitive_attribute,
        "grounding_required": grounding_required,
    }
    if overrides:
        body.update({k: v for k, v in overrides.items() if v is not None})
    status, payload, err = _request_json(
        "POST",
        links.api(f"/sessions/{session_id}/run"),
        headers=_auth_headers(),
        timeout=30,
        json=body,
    )
    if err:
        st.error(f"Failed to run session (HTTP {status}): {err}")
        return None
    if not isinstance(payload, dict) or "session_id" not in payload:
        st.error("Kernel returned an unexpected response for session run")
        return None
    return payload


def _kernel_run_agent_session(
    links: KernelLinks,
    *,
    session_id: str,
    sensitive_attribute: str,
    grounding_required: bool,
) -> dict[str, Any] | None:
    body = {
        "sensitive_attribute": sensitive_attribute,
        "grounding_required": grounding_required,
    }
    status, payload, err = _request_json(
        "POST",
        links.api(f"/sessions/{session_id}/run/agent"),
        headers=_auth_headers(),
        timeout=60,
        json=body,
    )
    if err:
        st.error(f"Failed to run agent session (HTTP {status}): {err}")
        return None
    if not isinstance(payload, dict) or "session_id" not in payload:
        st.error("Kernel returned an unexpected response for agent run")
        return None
    return payload


def _kernel_get_report_html(links: KernelLinks, session_id: str) -> str | None:
    status, text, err = _request_text("GET", links.api(f"/reports/{session_id}"), headers=_auth_headers(), timeout=20)
    if err:
        st.error(f"Failed to load report HTML (HTTP {status}): {err}")
        return None
    return text


def _kernel_get_report_pdf(links: KernelLinks, session_id: str) -> bytes | None:
    try:
        r = requests.get(links.api(f"/reports/{session_id}.pdf"), headers=_auth_headers(), timeout=30)
        if not r.ok:
            return None
        return r.content
    except Exception:
        return None


def _kernel_list_sessions(links: KernelLinks) -> list[str] | None:
    status, payload, err = _request_json("GET", links.api("/sessions"), headers=_auth_headers(), timeout=10)
    if err:
        # Common in non-auth mode where endpoints are protected.
        st.warning(f"Cannot list sessions (HTTP {status}): {err}")
        return None
    if not isinstance(payload, dict) or "sessions" not in payload:
        st.warning("Unexpected response from /sessions")
        return None
    sessions = payload.get("sessions") or []
    return [s for s in sessions if isinstance(s, str)]


def _kernel_verify_integrity(links: KernelLinks, session_id: str) -> dict[str, Any] | None:
    status, payload, err = _request_json(
        "GET",
        links.api(f"/sessions/{session_id}/integrity"),
        headers=_auth_headers(),
        timeout=15,
    )
    if err:
        st.error(f"Integrity check failed (HTTP {status}): {err}")
        return None
    if not isinstance(payload, dict):
        st.error("Unexpected integrity response")
        return None
    return payload


def _render_kpi_card(label: str, value: str, *, hint: str | None = None) -> None:
    hint_html = f"<div class=\"label\" title=\"{hint}\">{label}</div>" if hint else f"<div class=\"label\">{label}</div>"
    st.markdown(
        f"""
<div class="ig-card">
  <div class="ig-kpi">
    {hint_html}
    <div class="value">{value}</div>
  </div>
</div>
""",
        unsafe_allow_html=True,
    )


def _events_table(events: list[dict[str, Any]], *, only_prefix: str | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for e in events:
        t = e.get("type") or ""
        if only_prefix and not t.startswith(only_prefix):
            continue
        payload = e.get("payload") or {}
        rows.append(
            {
                "ts_ms": e.get("ts_ms"),
                "type": t,
                "summary": _short(str(payload.get("reason") or payload.get("tool") or payload.get("query") or ""), 80),
            }
        )
    return rows


def _to_csv(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    fieldnames: list[str] = sorted({k for r in rows for k in r.keys()})
    w = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fieldnames})
    return buf.getvalue()


if "ui_dark" not in st.session_state:
    st.session_state["ui_dark"] = False

with st.sidebar:
    st.subheader("Console")
    st.session_state["ui_dark"] = st.toggle("Dark mode", value=bool(st.session_state.get("ui_dark")))

_inject_theme(dark=bool(st.session_state.get("ui_dark")))

with st.sidebar:
    st.caption("Environment")
    st.session_state["kernel_api_url"] = st.text_input("Kernel API URL", value=st.session_state.get("kernel_api_url") or KERNEL_API_URL)
    st.session_state["kernel_public_url"] = st.text_input("Public Kernel URL (browser links)", value=st.session_state.get("kernel_public_url") or KERNEL_PUBLIC_URL)
    st.session_state["jaeger_url"] = st.text_input("Jaeger URL", value=st.session_state.get("jaeger_url") or DEFAULT_JAEGER_URL)

    st.divider()
    st.caption("Quick links")
    links_for_sidebar = _get_links_from_state()
    st.link_button("Jaeger: Kernel", _jaeger_search_url(links_for_sidebar.jaeger_base, "ibagk-kernel"), use_container_width=True)
    st.link_button("Jaeger: MCP proxy", _jaeger_search_url(links_for_sidebar.jaeger_base, "ibagk-mcp-proxy"), use_container_width=True)
    st.link_button("Jaeger: Graph", _jaeger_search_url(links_for_sidebar.jaeger_base, "ibagk-graph"), use_container_width=True)


links = _get_links_from_state()
kernel_status, kernel_detail = _check_kernel_health(links)
_render_hero(links, kernel_status=kernel_status, kernel_detail=kernel_detail)

st.write("")

tabs = st.tabs(["Overview", "Run", "Session", "Reports", "Diagnostics"])

with tabs[0]:
    left, right = st.columns([1.15, 0.85])
    with left:
        st.markdown("<div class='ig-card'><b>What you’re seeing</b><br/><span style='color:var(--ig-muted)'>This console visualizes a governed agent run: policy decisions (ALLOW/DENY), tool-call interception, GraphRAG grounding evidence, and an audit-backed compliance report.</span></div>", unsafe_allow_html=True)
        st.write("")
        st.markdown(
            "<div class='ig-card'><b>Recommended flow</b><br/>"
            "<ol style='margin:0.25rem 0 0 1.1rem; color:var(--ig-muted)'>"
            "<li><b>Run</b>: create a session, then execute the governed scenario</li>"
            "<li><b>Session</b>: review decisions, grounding, and the event stream</li>"
            "<li><b>Reports</b>: load HTML and download PDF for evidence</li>"
            "<li><b>Diagnostics</b>: verify URLs/auth when something looks off</li>"
            "</ol></div>",
            unsafe_allow_html=True,
        )
        st.write("")
        st.markdown("<div class='ig-card'><b>Starter prompt</b><br/><span style='color:var(--ig-muted)'>Try: <code>Screen candidates for Senior Developer role</code> — by design the second tool call should be denied by policy to demonstrate governance.</span></div>", unsafe_allow_html=True)

    with right:
        k1, k2 = st.columns(2)
        with k1:
            _render_kpi_card("Kernel", "Online" if kernel_status == "ok" else "Degraded", hint=kernel_detail)
        with k2:
            _render_kpi_card("Service auth", "Enabled" if _get_service_token() else "Optional", hint="Client-credentials token is used when configured")
        st.write("")
        st.markdown("<div class='ig-card'><b>Observability</b><br/><span style='color:var(--ig-muted)'>Use the sidebar Jaeger links to jump directly to traces for each service.</span></div>", unsafe_allow_html=True)


with tabs[1]:
    st.subheader("Run a governed scenario")
    st.caption("Industry flow: create a session → run it → review events → generate report.")

    c1, c2, c3 = st.columns([1, 1, 1])
    with c1:
        use_case = st.selectbox("Use-case", options=USE_CASE_OPTIONS, index=0)
    with c2:
        role = st.text_input("Role", value="Senior Developer")
    with c3:
        sensitive_attribute = st.selectbox("Sensitive attribute to query (expected to be blocked)", options=SENSITIVE_ATTRIBUTE_OPTIONS, index=0)

    actor_role = st.text_input("Actor role", value="recruiter")

    grounding_required = st.checkbox("Require grounding evidence", value=True)
    prompt = st.text_area("User prompt", value="Screen candidates for Senior Developer role", height=120)

    run_mode = st.selectbox("Run mode", options=["Reference (deterministic)", "Agent (LLM)"])
    create = st.button("Create Session", type="primary", use_container_width=True, disabled=(kernel_status != "ok"))
    if kernel_status != "ok":
        st.warning("Kernel looks unreachable/degraded. Fix the URL in the sidebar or start the stack.")

    session_id = st.session_state.get("session_id")
    if create:
        created = _kernel_create_session(links, prompt=prompt, role=role, use_case=use_case, actor_role=actor_role)
        if created:
            st.session_state["session_id"] = created["session_id"]
            st.session_state["report_url"] = created.get("report_url")
            st.session_state["report_pdf_url"] = created.get("report_pdf_url")
            if created.get("jaeger_url"):
                st.session_state["jaeger_url"] = created.get("jaeger_url")
            st.success(f"Session created: {created['session_id']}")

    st.write("")
    col_run, col_hint = st.columns([0.34, 0.66])
    with col_run:
        run_now = st.button("Run Session", use_container_width=True, disabled=(not bool(st.session_state.get("session_id"))))
    with col_hint:
        st.caption("Run uses the stored session metadata; sensitive attribute is supplied at run time to demonstrate policy enforcement.")

    if run_now:
        sid = st.session_state.get("session_id")
        if run_mode.startswith("Agent"):
            out = _kernel_run_agent_session(
                links,
                session_id=str(sid),
                sensitive_attribute=sensitive_attribute,
                grounding_required=grounding_required,
            )
        else:
            out = _kernel_run_existing_session(
                links,
                session_id=str(sid),
                sensitive_attribute=sensitive_attribute,
                grounding_required=grounding_required,
                overrides=None,
            )
        if out:
            st.session_state["session_id"] = out["session_id"]
            st.session_state["report_url"] = out.get("report_url")
            st.session_state["report_pdf_url"] = out.get("report_pdf_url")
            if out.get("jaeger_url"):
                st.session_state["jaeger_url"] = out.get("jaeger_url")
            st.success(f"Session executed: {out['session_id']}")


with tabs[2]:
    st.subheader("Session explorer")
    with st.expander("Browse sessions", expanded=False):
        st.caption("Requires an authenticated token with the auditor role.")
        if st.button("Load sessions", use_container_width=False):
            st.session_state["_sessions_cache"] = _kernel_list_sessions(links)
        sessions = st.session_state.get("_sessions_cache")
        if sessions:
            chosen = st.selectbox("Select session", options=list(reversed(sessions)))
            if st.button("Use selected", use_container_width=False):
                st.session_state["session_id"] = chosen

    session_id = st.text_input("Session id", value=st.session_state.get("session_id") or "")
    st.session_state["session_id"] = session_id

    if not session_id:
        st.info("Run a scenario first, or paste an existing session id.")
    else:
        col_a, col_b, col_c = st.columns([0.35, 0.35, 0.30])
        with col_a:
            refresh = st.button("Refresh", use_container_width=True)
        with col_b:
            auto = st.toggle("Auto-refresh (5s)", value=bool(st.session_state.get("_auto_refresh")))
            st.session_state["_auto_refresh"] = auto
        with col_c:
            show_raw = st.toggle("Show raw JSON", value=False)

        st.write("")
        i1, i2 = st.columns([0.35, 0.65])
        with i1:
            if st.button("Verify audit integrity", use_container_width=True):
                integrity = _kernel_verify_integrity(links, session_id)
                if integrity is not None:
                    if bool(integrity.get("ok")):
                        st.success(f"Integrity OK (events: {integrity.get('events')})")
                    else:
                        st.error(f"Integrity FAILED: {integrity.get('reason') or 'unknown'}")
                    st.json(integrity)
        with i2:
            st.caption("This checks the tamper-evident hash chain for the session audit log.")

        if refresh:
            st.session_state["_refresh_nonce"] = time.time()

        events = _kernel_get_events(links, session_id)
        if events is not None:
            stats = _summarize_events(events)
            k1, k2, k3, k4, k5, k6 = st.columns(6)
            with k1:
                _render_kpi_card("Events", str(stats["events"]))
            with k2:
                _render_kpi_card("Policy", str(stats["decisions"]))
            with k3:
                _render_kpi_card("Allowed", str(stats["allowed"]))
            with k4:
                _render_kpi_card("Blocked", str(stats["blocked"]))
            with k5:
                _render_kpi_card("Tool", str(stats["tool"]))
            with k6:
                _render_kpi_card("Graph", str(stats["graph"]))

            st.write("")
            l, r = st.columns([1, 1])
            with l:
                st.markdown("<div class='ig-card'><b>Policy decisions</b><br/><span style='color:var(--ig-muted)'>ALLOW/DENY + reason (governance gate)</span></div>", unsafe_allow_html=True)
                decision_rows = []
                for e in [e for e in events if (e.get("type") or "").startswith("policy.decision")]:
                    p = e.get("payload") or {}
                    decision_rows.append(
                        {
                            "ts_ms": e.get("ts_ms"),
                            "tool": p.get("tool"),
                            "allow": bool(p.get("allow")),
                            "reason": p.get("reason"),
                            "intent": p.get("intent"),
                        }
                    )
                if stats["blocked"]:
                    st.error(f"Blocked actions: {stats['blocked']} (policy DENY)")
                else:
                    st.success("No blocked actions")
                st.dataframe(decision_rows, use_container_width=True, height=280)
            with r:
                st.markdown("<div class='ig-card'><b>Grounding evidence</b><br/><span style='color:var(--ig-muted)'>Graph traversal signals used to justify decisions</span></div>", unsafe_allow_html=True)
                graph_rows = []
                for e in [e for e in events if (e.get("type") or "").startswith("graph.")]:
                    p = e.get("payload") or {}
                    graph_rows.append(
                        {
                            "ts_ms": e.get("ts_ms"),
                            "type": e.get("type"),
                            "hits": p.get("hits"),
                            "query": _short(str(p.get("query") or ""), 80),
                        }
                    )
                st.dataframe(graph_rows, use_container_width=True, height=280)

            st.divider()
            st.subheader("Event stream")
            f1, f2 = st.columns([0.55, 0.45])
            with f1:
                prefix = st.selectbox("Filter", options=["all", "policy.", "tool.", "graph.", "kernel.", "audit."], index=0)
            with f2:
                limit = st.slider("Show last N events", min_value=10, max_value=200, value=40, step=10)
            filtered = events[-limit:]
            if prefix != "all":
                filtered = [e for e in filtered if (e.get("type") or "").startswith(prefix)]

            table_rows = _events_table(filtered)
            st.dataframe(table_rows, use_container_width=True)

            d1, d2, d3 = st.columns([0.34, 0.33, 0.33])
            with d1:
                st.download_button(
                    "Download events (JSON)",
                    data=json.dumps(filtered, ensure_ascii=False, indent=2).encode("utf-8"),
                    file_name=f"intentguard-events-{session_id}.json",
                    mime="application/json",
                    use_container_width=True,
                )
            with d2:
                st.download_button(
                    "Download table (CSV)",
                    data=_to_csv(table_rows).encode("utf-8"),
                    file_name=f"intentguard-events-{session_id}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
            with d3:
                st.download_button(
                    "Download decisions (CSV)",
                    data=_to_csv(decision_rows).encode("utf-8"),
                    file_name=f"intentguard-decisions-{session_id}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
            if show_raw:
                st.json(filtered)

            if auto:
                time.sleep(5)
                st.rerun()


with tabs[3]:
    st.subheader("Reports")
    session_id = st.session_state.get("session_id") or ""
    if not session_id:
        st.info("Run a scenario to generate a session report.")
    else:
        kernel_public = links.public_base.rstrip("/")
        report_path = st.session_state.get("report_url") or f"/reports/{session_id}"
        pdf_path = st.session_state.get("report_pdf_url") or f"/reports/{session_id}.pdf"

        c1, c2, c3 = st.columns([0.34, 0.33, 0.33])
        with c1:
            if st.button("Load report (HTML)", use_container_width=True):
                html = _kernel_get_report_html(links, session_id)
                if html:
                    st.session_state["_report_html"] = html
        with c2:
            pdf_bytes = _kernel_get_report_pdf(links, session_id)
            st.download_button(
                "Download PDF",
                data=pdf_bytes or b"",
                file_name=f"intentguard-report-{session_id}.pdf",
                mime="application/pdf",
                disabled=pdf_bytes is None,
                use_container_width=True,
            )
        with c3:
            st.link_button("Open public link", f"{kernel_public}{report_path}", use_container_width=True)

        html = st.session_state.get("_report_html")
        if html:
            st.write("")
            st.markdown("<div class='ig-card'><b>Compliance report</b><br/><span style='color:var(--ig-muted)'>Rendered HTML is sandboxed below for a clean reviewer experience.</span></div>", unsafe_allow_html=True)
            st.components.v1.html(html, height=700, scrolling=True)


with tabs[4]:
    st.subheader("Diagnostics")
    st.caption("Useful when running behind auth, gateways, or non-default URLs.")

    st.markdown("<div class='ig-card'><b>Connection</b><br/><span style='color:var(--ig-muted)'>If the console can’t reach the kernel, fix the sidebar URLs or start Docker Compose.</span></div>", unsafe_allow_html=True)
    st.write("")

    s1, s2 = st.columns([0.6, 0.4])
    with s1:
        st.code(
            "\n".join(
                [
                    f"Kernel API: {links.api_base}",
                    f"Kernel Public: {links.public_base}",
                    f"Jaeger: {links.jaeger_base}",
                ]
            )
        )
    with s2:
        st.markdown("<div class='ig-card'><b>Auth mode</b><br/><span style='color:var(--ig-muted)'>The dashboard uses client-credentials when OIDC env vars are set; otherwise it calls the kernel anonymously.</span></div>", unsafe_allow_html=True)

    st.divider()
    st.markdown("<div class='ig-card'><b>Quick checks</b><br/><span style='color:var(--ig-muted)'>Run these from your terminal when debugging connectivity.</span></div>", unsafe_allow_html=True)
    st.code(
        "\n".join(
            [
                f"curl -sS {links.api('/health')} | cat",
                f"curl -sS {links.api('/ready')} | cat",
                "# If auth is enabled:",
                "# TOKEN=$(./scripts/get_token.sh)",
                f"# curl -H 'Authorization: Bearer $TOKEN' {links.api('/sessions')} | cat",
            ]
        )
    )
