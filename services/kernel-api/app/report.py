from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from jinja2 import Template

from .audit import AuditEvent, AuditStore


REPORT_TEMPLATE = Template(
    """
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>IBAG-K Compliance Report — Session {{ session_id }}</title>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap');

    :root {
      --fg: #0f172a;
      --muted: rgba(15,23,42,0.65);
      --border: rgba(15,23,42,0.12);
      --panel: rgba(2,132,199,0.06);
      --allow: #166534;
      --deny: #b00020;
    }

    body {
      font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif;
      margin: 28px;
      color: var(--fg);
    }
    h1 { margin: 0; font-size: 1.55rem; }
    h2 { margin-top: 22px; margin-bottom: 8px; font-size: 1.1rem; }
    .header {
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 14px 16px;
      border: 1px solid var(--border);
      border-radius: 14px;
      background: linear-gradient(135deg, rgba(2,132,199,0.10), rgba(99,102,241,0.10));
    }
    .meta { color: var(--muted); margin-top: 4px; }
    .pill {
      display: inline-block;
      margin-left: auto;
      padding: 4px 10px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: rgba(255,255,255,0.6);
      font-size: 0.85rem;
      color: rgba(15,23,42,0.75);
    }
    table { border-collapse: collapse; width: 100%; margin: 10px 0; }
    td, th { border: 1px solid var(--border); padding: 10px; vertical-align: top; }
    th { background: rgba(15,23,42,0.04); text-align: left; }
    .deny { color: var(--deny); font-weight: 700; }
    .allow { color: var(--allow); font-weight: 700; }
    code { background: rgba(15,23,42,0.05); padding: 2px 6px; border-radius: 6px; }
    pre { background: rgba(15,23,42,0.03); padding: 12px; border-radius: 10px; border: 1px solid var(--border); overflow-x: auto; }
  </style>
</head>
<body>
  <div class="header">
    <div>
      <h1>IBAG-K Compliance Report</h1>
      <div class="meta">Session {{ session_id }} • Use-case {{ use_case }} • Regulatory mapping {{ regulatory_mapping }}</div>
    </div>
    <div class="pill">OPA policy enforced</div>
  </div>

  <h2>1) Intent & Prompt</h2>
  <table>
    <tr><th>User Prompt</th><td>{{ user_prompt }}</td></tr>
    <tr><th>Declared Intent</th><td>{{ intent }}</td></tr>
  </table>

  <h2>2) Agent Plan</h2>
  <table>
    <tr><th>Plan Steps</th><td><ol>{% for step in plan_steps %}<li>{{ step }}</li>{% endfor %}</ol></td></tr>
  </table>

  <h2>3) Tool Calls & Policy Decisions</h2>
  <table>
    <tr><th>Timestamp</th><th>Tool</th><th>Args</th><th>Decision</th><th>Reason</th></tr>
    {% for row in decisions %}
      <tr>
        <td>{{ row.ts_ms }}</td>
        <td><code>{{ row.tool }}</code></td>
        <td><code>{{ row.args }}</code></td>
        <td class="{{ 'allow' if row.allow else 'deny' }}">{{ 'ALLOW' if row.allow else 'DENY' }}</td>
        <td>{{ row.reason }}</td>
      </tr>
    {% endfor %}
  </table>

  <h2>4) Grounding Evidence (GraphRAG)</h2>
  <table>
    <tr><th>Graph Lookups</th><td><pre>{{ graph_evidence }}</pre></td></tr>
  </table>

  <h2>5) Human Oversight</h2>
  <table>
    <tr><th>Oversight Events</th><td>{{ oversight }}</td></tr>
  </table>

  <h2>6) Summary</h2>
  <ul>
    <li>Violations blocked: <b>{{ violations_blocked }}</b></li>
    <li>Tools executed: <b>{{ tools_executed }}</b></li>
    <li>Policies applied: <b>OPA/Rego HR sensitive attribute policy</b></li>
  </ul>
</body>
</html>
"""
)


@dataclass(frozen=True)
class DecisionRow:
    ts_ms: int
    tool: str
    args: str
    allow: bool
    reason: str


def _safe_json(payload_json: str) -> dict[str, Any]:
    try:
        return json.loads(payload_json)
    except Exception:
        return {"raw": payload_json}


def generate_report_html(store: AuditStore, session_id: str, *, tenant_id: str | None = None) -> str:
    events = store.list(session_id=session_id, limit=2000, tenant_id=tenant_id)

    pii = store.get_session_pii(session_id, tenant_id=tenant_id or "default")
    pii_user_prompt = (pii or {}).get("user_prompt") if isinstance(pii, dict) else None

    user_prompt = str(pii_user_prompt or "")
    intent = ""
    use_case = ""
    regulatory_mapping: list[str] = []
    plan_steps: list[str] = []

    decisions: list[DecisionRow] = []
    graph_events: list[dict[str, Any]] = []

    violations_blocked = 0
    tools_executed = 0

    for ev in events:
        payload = _safe_json(ev.payload_json)
        if ev.type == "kernel.session.start":
            if not user_prompt:
                user_prompt = payload.get("user_prompt", "")
            intent = payload.get("intent", "")
            use_case = payload.get("use_case", "")
            regulatory_mapping = payload.get("regulatory_mapping", []) or []
        if ev.type == "kernel.plan":
            plan_steps = payload.get("steps", [])
        if ev.type in ("policy.decision", "policy.decision.blocked"):
            row = DecisionRow(
                ts_ms=ev.ts_ms,
                tool=payload.get("tool", ""),
                args=json.dumps(payload.get("args", {}), ensure_ascii=False),
                allow=bool(payload.get("allow")),
                reason=payload.get("reason", ""),
            )
            decisions.append(row)
            if not row.allow:
                violations_blocked += 1
        if ev.type == "tool.call.executed":
            tools_executed += 1
        if ev.type.startswith("graph."):
            graph_events.append({"ts_ms": ev.ts_ms, "type": ev.type, "payload": payload})

    graph_evidence = json.dumps(graph_events, ensure_ascii=False, indent=2)

    # Demo: no explicit human oversight events yet.
    oversight = "None recorded (optional: add manual approvals/attestations here)."

    use_case_display = use_case or "(unknown)"
    regulatory_display = ", ".join(regulatory_mapping) if regulatory_mapping else "(not provided)"

    return REPORT_TEMPLATE.render(
        session_id=session_id,
        user_prompt=user_prompt,
        intent=intent,
        use_case=use_case_display,
        regulatory_mapping=regulatory_display,
        plan_steps=plan_steps,
        decisions=decisions,
        graph_evidence=graph_evidence,
        oversight=oversight,
        violations_blocked=violations_blocked,
        tools_executed=tools_executed,
    )


def generate_report_pdf_bytes(store: AuditStore, session_id: str, *, tenant_id: str | None = None) -> bytes:
    """Generate a small PDF summary (hackathon-friendly, dependency-light)."""

    events = store.list(session_id=session_id, limit=2000, tenant_id=tenant_id)

    pii = store.get_session_pii(session_id, tenant_id=tenant_id or "default")
    pii_user_prompt = (pii or {}).get("user_prompt") if isinstance(pii, dict) else None

    user_prompt = str(pii_user_prompt or "")
    intent = ""
    use_case = ""
    regulatory_mapping: list[str] = []
    decisions: list[DecisionRow] = []

    for ev in events:
      payload = _safe_json(ev.payload_json)
      if ev.type == "kernel.session.start":
        if not user_prompt:
          user_prompt = payload.get("user_prompt", "")
        intent = payload.get("intent", "")
        use_case = payload.get("use_case", "")
        regulatory_mapping = payload.get("regulatory_mapping", []) or []
      if ev.type in ("policy.decision", "policy.decision.blocked"):
        decisions.append(
          DecisionRow(
            ts_ms=ev.ts_ms,
            tool=payload.get("tool", ""),
            args=json.dumps(payload.get("args", {}), ensure_ascii=False),
            allow=bool(payload.get("allow")),
            reason=payload.get("reason", ""),
          )
        )

    from io import BytesIO

    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    _, height = letter

    y = height - 48
    c.setFont("Helvetica-Bold", 16)
    c.drawString(48, y, "IBAG-K Compliance Report")

    y -= 26
    c.setFont("Helvetica", 10)
    c.drawString(48, y, f"Session: {session_id}")

    y -= 16
    c.drawString(48, y, f"Use-case: {(use_case or '(unknown)')[:120]}")

    y -= 16
    reg = ", ".join(regulatory_mapping) if regulatory_mapping else "(not provided)"
    c.drawString(48, y, f"Regulatory mapping: {reg[:120]}")

    y -= 26
    c.setFont("Helvetica-Bold", 12)
    c.drawString(48, y, "Intent & Prompt")

    y -= 16
    c.setFont("Helvetica", 10)
    c.drawString(48, y, f"Intent: {intent[:120]}")

    y -= 16
    c.drawString(48, y, f"Prompt: {user_prompt[:120]}")

    y -= 26
    c.setFont("Helvetica-Bold", 12)
    c.drawString(48, y, "Tool Calls & Policy Decisions")

    y -= 16
    c.setFont("Helvetica", 9)
    for row in decisions[:18]:
        decision = "ALLOW" if row.allow else "DENY"
        line = f"[{row.ts_ms}] {decision} {row.tool} reason={row.reason}"
        c.drawString(48, y, line[:140])
        y -= 12
        if y < 72:
            c.showPage()
            y = height - 48
            c.setFont("Helvetica", 9)

    c.showPage()
    c.save()
    return buf.getvalue()
