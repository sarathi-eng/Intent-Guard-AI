from __future__ import annotations

import json
import sqlite3
import tempfile

from app.audit import AuditStore
from app.report import generate_report_html, generate_report_pdf_bytes


def test_audit_store_and_reports_generate() -> None:
    with tempfile.TemporaryDirectory() as td:
        db_path = f"{td}/audit.db"
        store = AuditStore(db_path)

        session_id = "sess_test"
        store.add(session_id, "kernel.session.start", {"type": "kernel.session.start", "session_id": session_id, "user_prompt": "Screen candidates", "intent": "Screen"})
        store.add(session_id, "kernel.plan", {"type": "kernel.plan", "session_id": session_id, "steps": ["step1", "step2"]})
        store.add(session_id, "policy.decision", {"type": "policy.decision", "session_id": session_id, "tool": "candidate_search", "args": {"role": "Senior Developer"}, "allow": True, "reason": "ok"})
        store.add(session_id, "policy.decision.blocked", {"type": "policy.decision.blocked", "session_id": session_id, "tool": "candidate_search", "args": {"attribute": "political_affiliation"}, "allow": False, "reason": "denied"})

        # PII handling: user_prompt is stored in the session PII table, and only a placeholder remains in events.
        pii = store.get_session_pii(session_id, tenant_id="default")
        assert pii
        assert pii.get("user_prompt") == "Screen candidates"

        events = store.list(session_id, tenant_id="default")
        first_payload = json.loads(events[0].payload_json)
        assert first_payload.get("user_prompt") == "<stored_separately>"

        html = generate_report_html(store, session_id)
        assert "IBAG-K Compliance Report" in html
        assert session_id in html
        assert "DENY" in html
        assert "Screen candidates" in html

        pdf = generate_report_pdf_bytes(store, session_id)
        # PDF header
        assert pdf[:4] == b"%PDF"

        # Tamper-evidence: integrity should pass, then fail after a DB modification.
        ok = store.verify_session_chain(session_id, tenant_id="default")
        assert ok.get("ok") is True

        with sqlite3.connect(db_path) as conn:
            conn.execute("UPDATE audit_events SET payload_json = ? WHERE id = ?", ("{\"tampered\":true}", 2))
            conn.commit()

        bad = store.verify_session_chain(session_id, tenant_id="default")
        assert bad.get("ok") is False
