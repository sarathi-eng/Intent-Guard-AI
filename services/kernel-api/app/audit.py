from __future__ import annotations

import json
import os
import hashlib
import sqlite3
import time
from urllib.parse import urlparse
from dataclasses import dataclass
from typing import Any, Iterable

try:
    import psycopg
    from psycopg.rows import tuple_row
except Exception:  # pragma: no cover
    psycopg = None
    tuple_row = None


@dataclass(frozen=True)
class AuditEvent:
    ts_ms: int
    session_id: str
    tenant_id: str
    project_id: str | None
    type: str
    payload_json: str


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


AUDIT_SESSION_PII_FIELDS = [
    s.strip() for s in os.getenv("AUDIT_SESSION_PII_FIELDS", "user_prompt").split(",") if s.strip()
]
def _read_secret(name: str) -> str:
    v = os.getenv(name)
    if v:
        return v.strip()
    fp = os.getenv(f"{name}_FILE")
    if not fp:
        return ""
    try:
        with open(fp, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


AUDIT_PII_ENCRYPTION_KEY = _read_secret("AUDIT_PII_ENCRYPTION_KEY")
AUDIT_IMMUTABLE = _env_bool("AUDIT_IMMUTABLE", default=True)
AUDIT_ALLOW_EVENT_DELETE = _env_bool("AUDIT_ALLOW_EVENT_DELETE", default=False)


class AuditStore:
    def __init__(self, database: str):
        """Audit event store.

        Accepts either:
        - A SQLite file path (e.g. `/tmp/audit.db`)
        - A SQLite URL (e.g. `sqlite:////app/data/audit.db`)
        - A Postgres URL (e.g. `postgresql://user:pass@host:5432/dbname`)
        """

        self.database = database
        self._backend = _build_backend(database)
        self._backend.init()

    def ping(self) -> None:
        self._backend.ping()

    def add(
        self,
        session_id: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        tenant_id: str = "default",
        project_id: str | None = None,
    ) -> None:
        ts_ms = int(time.time() * 1000)

        # Store selected session-level PII separately (and only store placeholders in events).
        pii: dict[str, Any] = {}
        for field in AUDIT_SESSION_PII_FIELDS:
            if field in payload and payload.get(field) not in (None, ""):
                pii[field] = payload.get(field)
                payload[field] = "<stored_separately>"
        if pii:
            self._backend.upsert_session_pii(
                ts_ms=ts_ms,
                session_id=session_id,
                tenant_id=tenant_id,
                project_id=project_id,
                pii_json=_encode_pii_json(json.dumps(pii, ensure_ascii=False)),
            )

        payload_json = json.dumps(payload, ensure_ascii=False)
        self._backend.add(
            ts_ms=ts_ms,
            session_id=session_id,
            tenant_id=tenant_id,
            project_id=project_id,
            event_type=event_type,
            payload_json=payload_json,
        )

    def list(self, session_id: str, limit: int = 500, *, tenant_id: str | None = None) -> list[AuditEvent]:
        rows = self._backend.list(session_id=session_id, limit=limit, tenant_id=tenant_id)
        events: list[AuditEvent] = []
        for r in rows:
            payload_json = r[5]
            # Transparent decryption support if future versions store encrypted payloads.
            payload_json = _decode_enveloped_payload_json(payload_json)
            events.append(
                AuditEvent(
                    ts_ms=r[0],
                    session_id=r[1],
                    tenant_id=r[2],
                    project_id=r[3],
                    type=r[4],
                    payload_json=payload_json,
                )
            )
        return events

    def list_types(self, session_id: str, *, tenant_id: str | None = None) -> list[str]:
        return self._backend.list_types(session_id=session_id, tenant_id=tenant_id)

    def iter_all_sessions(self, *, tenant_id: str | None = None) -> Iterable[str]:
        yield from self._backend.iter_all_sessions(tenant_id=tenant_id)

    def session_exists(self, session_id: str, *, tenant_id: str | None = None) -> bool:
        return self._backend.session_exists(session_id=session_id, tenant_id=tenant_id)

    def get_session_pii(self, session_id: str, *, tenant_id: str = "default") -> dict[str, Any] | None:
        raw = self._backend.get_session_pii(session_id=session_id, tenant_id=tenant_id)
        if raw is None:
            return None
        try:
            decoded = _decode_pii_json(raw)
            return json.loads(decoded)
        except Exception:
            return None

    def delete_session_pii(self, session_id: str, *, tenant_id: str = "default") -> int:
        return self._backend.delete_session_pii(session_id=session_id, tenant_id=tenant_id)

    def delete_session_events(self, session_id: str, *, tenant_id: str = "default") -> int:
        if AUDIT_IMMUTABLE and not AUDIT_ALLOW_EVENT_DELETE:
            raise RuntimeError("Audit event deletion is disabled (AUDIT_IMMUTABLE=1)")
        return self._backend.delete_session_events(session_id=session_id, tenant_id=tenant_id)

    def purge_older_than(self, cutoff_ts_ms: int, *, tenant_id: str = "default", delete_events: bool = False) -> dict[str, int]:
        if delete_events and (AUDIT_IMMUTABLE and not AUDIT_ALLOW_EVENT_DELETE):
            raise RuntimeError("Audit event deletion is disabled (AUDIT_IMMUTABLE=1)")
        return self._backend.purge_older_than(cutoff_ts_ms=cutoff_ts_ms, tenant_id=tenant_id, delete_events=delete_events)

    def verify_session_chain(self, session_id: str, *, tenant_id: str = "default") -> dict[str, Any]:
        return self._backend.verify_session_chain(session_id=session_id, tenant_id=tenant_id)


class _AuditBackend:
    def ping(self) -> None:
        raise NotImplementedError

    def init(self) -> None:
        raise NotImplementedError

    def add(
        self,
        *,
        ts_ms: int,
        session_id: str,
        tenant_id: str,
        project_id: str | None,
        event_type: str,
        payload_json: str,
    ) -> None:
        raise NotImplementedError

    def list(self, *, session_id: str, limit: int, tenant_id: str | None) -> list[tuple[Any, ...]]:
        raise NotImplementedError

    def list_types(self, *, session_id: str, tenant_id: str | None) -> list[str]:
        raise NotImplementedError

    def iter_all_sessions(self, *, tenant_id: str | None) -> Iterable[str]:
        raise NotImplementedError

    def session_exists(self, *, session_id: str, tenant_id: str | None) -> bool:
        raise NotImplementedError

    def upsert_session_pii(
        self,
        *,
        ts_ms: int,
        session_id: str,
        tenant_id: str,
        project_id: str | None,
        pii_json: str,
    ) -> None:
        raise NotImplementedError

    def get_session_pii(self, *, session_id: str, tenant_id: str) -> str | None:
        raise NotImplementedError

    def delete_session_pii(self, *, session_id: str, tenant_id: str) -> int:
        raise NotImplementedError

    def delete_session_events(self, *, session_id: str, tenant_id: str) -> int:
        raise NotImplementedError

    def purge_older_than(self, *, cutoff_ts_ms: int, tenant_id: str, delete_events: bool) -> dict[str, int]:
        raise NotImplementedError

    def verify_session_chain(self, *, session_id: str, tenant_id: str) -> dict[str, Any]:
        raise NotImplementedError


def _sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _compute_event_hash(
    *,
    ts_ms: int,
    session_id: str,
    tenant_id: str,
    project_id: str | None,
    event_type: str,
    payload_json: str,
    seq: int,
    prev_hash: str,
) -> str:
    parts = [
        str(ts_ms),
        session_id,
        tenant_id,
        project_id or "",
        event_type,
        payload_json,
        str(seq),
        prev_hash or "",
    ]
    return _sha256_hex("|".join(parts))


def _encode_pii_json(pii_json: str) -> str:
    if not AUDIT_PII_ENCRYPTION_KEY:
        return pii_json
    try:
        from cryptography.fernet import Fernet

        f = Fernet(AUDIT_PII_ENCRYPTION_KEY.encode("utf-8"))
        token = f.encrypt(pii_json.encode("utf-8")).decode("utf-8")
        return json.dumps({"_enc_v": 1, "ciphertext": token}, ensure_ascii=False)
    except Exception:
        # Fail closed for PII encryption: if configured but broken, do not store plaintext.
        return json.dumps({"_enc_v": 1, "ciphertext": ""}, ensure_ascii=False)


def _decode_pii_json(stored: str) -> str:
    try:
        obj = json.loads(stored)
        if isinstance(obj, dict) and obj.get("_enc_v") == 1:
            if not AUDIT_PII_ENCRYPTION_KEY:
                return "{}"
            from cryptography.fernet import Fernet

            token = str(obj.get("ciphertext") or "")
            f = Fernet(AUDIT_PII_ENCRYPTION_KEY.encode("utf-8"))
            return f.decrypt(token.encode("utf-8")).decode("utf-8")
    except Exception:
        pass
    return stored


def _decode_enveloped_payload_json(payload_json: str) -> str:
    # Reserved for potential future payload encryption. Keep backwards compatible.
    return payload_json


class _SqliteBackend(_AuditBackend):
    def __init__(self, db_path: str):
        self.db_path = db_path

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def init(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_ms INTEGER NOT NULL,
                    session_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL DEFAULT 'default',
                    project_id TEXT,
                    type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    seq INTEGER,
                    prev_hash TEXT,
                    event_hash TEXT
                );
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(audit_events);").fetchall()}
            if "tenant_id" not in cols:
                conn.execute("ALTER TABLE audit_events ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default';")
            if "project_id" not in cols:
                conn.execute("ALTER TABLE audit_events ADD COLUMN project_id TEXT;")
            if "seq" not in cols:
                conn.execute("ALTER TABLE audit_events ADD COLUMN seq INTEGER;")
            if "prev_hash" not in cols:
                conn.execute("ALTER TABLE audit_events ADD COLUMN prev_hash TEXT;")
            if "event_hash" not in cols:
                conn.execute("ALTER TABLE audit_events ADD COLUMN event_hash TEXT;")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_session_pii (
                    tenant_id TEXT NOT NULL DEFAULT 'default',
                    session_id TEXT NOT NULL,
                    project_id TEXT,
                    created_ts_ms INTEGER NOT NULL,
                    updated_ts_ms INTEGER NOT NULL,
                    pii_json TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, session_id)
                );
                """
            )

            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_session ON audit_events(session_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_tenant ON audit_events(tenant_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_tenant_session ON audit_events(tenant_id, session_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_tenant_session_seq ON audit_events(tenant_id, session_id, seq);")

            self._backfill_chain(conn)

    def _backfill_chain(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute(
            "SELECT id, ts_ms, session_id, tenant_id, project_id, type, payload_json, seq, prev_hash, event_hash FROM audit_events ORDER BY tenant_id ASC, session_id ASC, id ASC"
        ).fetchall()
        prev_by_session: dict[tuple[str, str], tuple[int, str]] = {}
        updates: list[tuple[int, str, str, int]] = []
        for (row_id, ts_ms, session_id, tenant_id, project_id, typ, payload_json, seq, prev_hash, event_hash) in rows:
            key = (tenant_id, session_id)
            last_seq, last_hash = prev_by_session.get(key, (0, ""))
            if seq is None or event_hash is None:
                new_seq = last_seq + 1
                new_prev = last_hash
                new_hash = _compute_event_hash(
                    ts_ms=int(ts_ms),
                    session_id=str(session_id),
                    tenant_id=str(tenant_id),
                    project_id=str(project_id) if project_id is not None else None,
                    event_type=str(typ),
                    payload_json=str(payload_json),
                    seq=int(new_seq),
                    prev_hash=str(new_prev),
                )
                updates.append((new_seq, new_prev, new_hash, int(row_id)))
                prev_by_session[key] = (new_seq, new_hash)
            else:
                prev_by_session[key] = (int(seq), str(event_hash))

        if updates:
            conn.executemany("UPDATE audit_events SET seq = ?, prev_hash = ?, event_hash = ? WHERE id = ?", updates)

    def ping(self) -> None:
        with self._conn() as conn:
            conn.execute("SELECT 1").fetchone()

    def add(self, *, ts_ms: int, session_id: str, tenant_id: str, project_id: str | None, event_type: str, payload_json: str) -> None:
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT seq, event_hash FROM audit_events WHERE tenant_id = ? AND session_id = ? ORDER BY id DESC LIMIT 1",
                (tenant_id, session_id),
            ).fetchone()
            last_seq = int(row[0]) if row and row[0] is not None else 0
            prev_hash = str(row[1]) if row and row[1] is not None else ""
            seq = last_seq + 1
            event_hash = _compute_event_hash(
                ts_ms=ts_ms,
                session_id=session_id,
                tenant_id=tenant_id,
                project_id=project_id,
                event_type=event_type,
                payload_json=payload_json,
                seq=seq,
                prev_hash=prev_hash,
            )
            conn.execute(
                "INSERT INTO audit_events(ts_ms, session_id, tenant_id, project_id, type, payload_json, seq, prev_hash, event_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ts_ms, session_id, tenant_id, project_id, event_type, payload_json, seq, prev_hash, event_hash),
            )
            conn.commit()

    def upsert_session_pii(self, *, ts_ms: int, session_id: str, tenant_id: str, project_id: str | None, pii_json: str) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO audit_session_pii(tenant_id, session_id, project_id, created_ts_ms, updated_ts_ms, pii_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, session_id) DO UPDATE SET
                  project_id = excluded.project_id,
                  updated_ts_ms = excluded.updated_ts_ms,
                  pii_json = excluded.pii_json
                """,
                (tenant_id, session_id, project_id, ts_ms, ts_ms, pii_json),
            )

    def get_session_pii(self, *, session_id: str, tenant_id: str) -> str | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT pii_json FROM audit_session_pii WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            ).fetchone()
        return str(row[0]) if row else None

    def delete_session_pii(self, *, session_id: str, tenant_id: str) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM audit_session_pii WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            )
            return int(cur.rowcount or 0)

    def delete_session_events(self, *, session_id: str, tenant_id: str) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM audit_events WHERE tenant_id = ? AND session_id = ?",
                (tenant_id, session_id),
            )
            return int(cur.rowcount or 0)

    def purge_older_than(self, *, cutoff_ts_ms: int, tenant_id: str, delete_events: bool) -> dict[str, int]:
        out: dict[str, int] = {"pii_rows": 0, "event_rows": 0}
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM audit_session_pii WHERE tenant_id = ? AND updated_ts_ms < ?",
                (tenant_id, cutoff_ts_ms),
            )
            out["pii_rows"] = int(cur.rowcount or 0)
            if delete_events:
                cur2 = conn.execute(
                    "DELETE FROM audit_events WHERE tenant_id = ? AND ts_ms < ?",
                    (tenant_id, cutoff_ts_ms),
                )
                out["event_rows"] = int(cur2.rowcount or 0)
        return out

    def verify_session_chain(self, *, session_id: str, tenant_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT ts_ms, session_id, tenant_id, project_id, type, payload_json, seq, prev_hash, event_hash FROM audit_events WHERE tenant_id = ? AND session_id = ? ORDER BY id ASC",
                (tenant_id, session_id),
            ).fetchall()

        prev_hash = ""
        expected_seq = 1
        for r in rows:
            ts_ms, sid, tid, pid, typ, payload_json, seq, row_prev, row_hash = r
            if seq is None or row_hash is None:
                return {"ok": False, "reason": "missing_chain_fields", "bad_seq": None}
            if int(seq) != expected_seq:
                return {"ok": False, "reason": "seq_mismatch", "bad_seq": int(seq)}
            if str(row_prev or "") != prev_hash:
                return {"ok": False, "reason": "prev_hash_mismatch", "bad_seq": int(seq)}
            expected_hash = _compute_event_hash(
                ts_ms=int(ts_ms),
                session_id=str(sid),
                tenant_id=str(tid),
                project_id=str(pid) if pid is not None else None,
                event_type=str(typ),
                payload_json=str(payload_json),
                seq=int(seq),
                prev_hash=prev_hash,
            )
            if str(row_hash) != expected_hash:
                return {"ok": False, "reason": "hash_mismatch", "bad_seq": int(seq)}
            prev_hash = expected_hash
            expected_seq += 1

        return {"ok": True, "events": len(rows)}

    def list(self, *, session_id: str, limit: int, tenant_id: str | None) -> list[tuple[Any, ...]]:
        with self._conn() as conn:
            if tenant_id is None:
                rows = conn.execute(
                    "SELECT ts_ms, session_id, tenant_id, project_id, type, payload_json FROM audit_events WHERE session_id = ? ORDER BY id ASC LIMIT ?",
                    (session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT ts_ms, session_id, tenant_id, project_id, type, payload_json FROM audit_events WHERE tenant_id = ? AND session_id = ? ORDER BY id ASC LIMIT ?",
                    (tenant_id, session_id, limit),
                ).fetchall()
        return rows

    def list_types(self, *, session_id: str, tenant_id: str | None) -> list[str]:
        with self._conn() as conn:
            if tenant_id is None:
                rows = conn.execute(
                    "SELECT DISTINCT type FROM audit_events WHERE session_id = ? ORDER BY type ASC",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT DISTINCT type FROM audit_events WHERE tenant_id = ? AND session_id = ? ORDER BY type ASC",
                    (tenant_id, session_id),
                ).fetchall()
        return [r[0] for r in rows]

    def iter_all_sessions(self, *, tenant_id: str | None) -> Iterable[str]:
        with self._conn() as conn:
            if tenant_id is None:
                rows = conn.execute("SELECT DISTINCT session_id FROM audit_events ORDER BY session_id DESC").fetchall()
            else:
                rows = conn.execute(
                    "SELECT DISTINCT session_id FROM audit_events WHERE tenant_id = ? ORDER BY session_id DESC",
                    (tenant_id,),
                ).fetchall()
        for r in rows:
            yield r[0]

    def session_exists(self, *, session_id: str, tenant_id: str | None) -> bool:
        with self._conn() as conn:
            if tenant_id is None:
                row = conn.execute("SELECT 1 FROM audit_events WHERE session_id = ? LIMIT 1", (session_id,)).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM audit_events WHERE tenant_id = ? AND session_id = ? LIMIT 1",
                    (tenant_id, session_id),
                ).fetchone()
        return row is not None


class _PostgresBackend(_AuditBackend):
    def __init__(self, dsn: str):
        if psycopg is None:
            raise RuntimeError("psycopg is not installed; add psycopg[binary] to requirements")
        self.dsn = dsn

    def _conn(self):
        return psycopg.connect(self.dsn, row_factory=tuple_row)

    def init(self) -> None:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_events (
                        id BIGSERIAL PRIMARY KEY,
                        ts_ms BIGINT NOT NULL,
                        session_id TEXT NOT NULL,
                        tenant_id TEXT NOT NULL DEFAULT 'default',
                        project_id TEXT,
                        type TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        seq BIGINT,
                        prev_hash TEXT,
                        event_hash TEXT
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_session_pii (
                        tenant_id TEXT NOT NULL DEFAULT 'default',
                        session_id TEXT NOT NULL,
                        project_id TEXT,
                        created_ts_ms BIGINT NOT NULL,
                        updated_ts_ms BIGINT NOT NULL,
                        pii_json TEXT NOT NULL,
                        PRIMARY KEY (tenant_id, session_id)
                    );
                    """
                )
                cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_session ON audit_events(session_id);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_tenant ON audit_events(tenant_id);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_tenant_session ON audit_events(tenant_id, session_id);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_tenant_session_seq ON audit_events(tenant_id, session_id, seq);")
            conn.commit()

        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, ts_ms, session_id, tenant_id, project_id, type, payload_json, seq, prev_hash, event_hash FROM audit_events ORDER BY tenant_id ASC, session_id ASC, id ASC"
                )
                rows = list(cur.fetchall())

            prev_by_session: dict[tuple[str, str], tuple[int, str]] = {}
            updates: list[tuple[int, str, str, int]] = []
            for (row_id, ts_ms, session_id, tenant_id, project_id, typ, payload_json, seq, prev_hash, event_hash) in rows:
                key = (str(tenant_id), str(session_id))
                last_seq, last_hash = prev_by_session.get(key, (0, ""))
                if seq is None or event_hash is None:
                    new_seq = last_seq + 1
                    new_prev = last_hash
                    new_hash = _compute_event_hash(
                        ts_ms=int(ts_ms),
                        session_id=str(session_id),
                        tenant_id=str(tenant_id),
                        project_id=str(project_id) if project_id is not None else None,
                        event_type=str(typ),
                        payload_json=str(payload_json),
                        seq=int(new_seq),
                        prev_hash=str(new_prev),
                    )
                    updates.append((new_seq, new_prev, new_hash, int(row_id)))
                    prev_by_session[key] = (new_seq, new_hash)
                else:
                    prev_by_session[key] = (int(seq), str(event_hash))

            if updates:
                with conn.cursor() as cur:
                    cur.executemany("UPDATE audit_events SET seq = %s, prev_hash = %s, event_hash = %s WHERE id = %s", updates)
                conn.commit()

    def ping(self) -> None:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()

    def add(self, *, ts_ms: int, session_id: str, tenant_id: str, project_id: str | None, event_type: str, payload_json: str) -> None:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT seq, event_hash FROM audit_events WHERE tenant_id = %s AND session_id = %s ORDER BY id DESC LIMIT 1 FOR UPDATE",
                    (tenant_id, session_id),
                )
                row = cur.fetchone()
                last_seq = int(row[0]) if row and row[0] is not None else 0
                prev_hash = str(row[1]) if row and row[1] is not None else ""
                seq = last_seq + 1
                event_hash = _compute_event_hash(
                    ts_ms=ts_ms,
                    session_id=session_id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    event_type=event_type,
                    payload_json=payload_json,
                    seq=seq,
                    prev_hash=prev_hash,
                )
                cur.execute(
                    "INSERT INTO audit_events(ts_ms, session_id, tenant_id, project_id, type, payload_json, seq, prev_hash, event_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (ts_ms, session_id, tenant_id, project_id, event_type, payload_json, seq, prev_hash, event_hash),
                )
            conn.commit()

    def upsert_session_pii(self, *, ts_ms: int, session_id: str, tenant_id: str, project_id: str | None, pii_json: str) -> None:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_session_pii(tenant_id, session_id, project_id, created_ts_ms, updated_ts_ms, pii_json)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id, session_id) DO UPDATE SET
                      project_id = EXCLUDED.project_id,
                      updated_ts_ms = EXCLUDED.updated_ts_ms,
                      pii_json = EXCLUDED.pii_json
                    """,
                    (tenant_id, session_id, project_id, ts_ms, ts_ms, pii_json),
                )
            conn.commit()

    def get_session_pii(self, *, session_id: str, tenant_id: str) -> str | None:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pii_json FROM audit_session_pii WHERE tenant_id = %s AND session_id = %s",
                    (tenant_id, session_id),
                )
                row = cur.fetchone()
                return str(row[0]) if row else None

    def delete_session_pii(self, *, session_id: str, tenant_id: str) -> int:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM audit_session_pii WHERE tenant_id = %s AND session_id = %s",
                    (tenant_id, session_id),
                )
                n = cur.rowcount
            conn.commit()
        return int(n or 0)

    def delete_session_events(self, *, session_id: str, tenant_id: str) -> int:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM audit_events WHERE tenant_id = %s AND session_id = %s",
                    (tenant_id, session_id),
                )
                n = cur.rowcount
            conn.commit()
        return int(n or 0)

    def purge_older_than(self, *, cutoff_ts_ms: int, tenant_id: str, delete_events: bool) -> dict[str, int]:
        out: dict[str, int] = {"pii_rows": 0, "event_rows": 0}
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM audit_session_pii WHERE tenant_id = %s AND updated_ts_ms < %s",
                    (tenant_id, cutoff_ts_ms),
                )
                out["pii_rows"] = int(cur.rowcount or 0)
                if delete_events:
                    cur.execute(
                        "DELETE FROM audit_events WHERE tenant_id = %s AND ts_ms < %s",
                        (tenant_id, cutoff_ts_ms),
                    )
                    out["event_rows"] = int(cur.rowcount or 0)
            conn.commit()
        return out

    def verify_session_chain(self, *, session_id: str, tenant_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT ts_ms, session_id, tenant_id, project_id, type, payload_json, seq, prev_hash, event_hash FROM audit_events WHERE tenant_id = %s AND session_id = %s ORDER BY id ASC",
                    (tenant_id, session_id),
                )
                rows = list(cur.fetchall())

        prev_hash = ""
        expected_seq = 1
        for r in rows:
            ts_ms, sid, tid, pid, typ, payload_json, seq, row_prev, row_hash = r
            if seq is None or row_hash is None:
                return {"ok": False, "reason": "missing_chain_fields", "bad_seq": None}
            if int(seq) != expected_seq:
                return {"ok": False, "reason": "seq_mismatch", "bad_seq": int(seq)}
            if str(row_prev or "") != prev_hash:
                return {"ok": False, "reason": "prev_hash_mismatch", "bad_seq": int(seq)}
            expected_hash = _compute_event_hash(
                ts_ms=int(ts_ms),
                session_id=str(sid),
                tenant_id=str(tid),
                project_id=str(pid) if pid is not None else None,
                event_type=str(typ),
                payload_json=str(payload_json),
                seq=int(seq),
                prev_hash=prev_hash,
            )
            if str(row_hash) != expected_hash:
                return {"ok": False, "reason": "hash_mismatch", "bad_seq": int(seq)}
            prev_hash = expected_hash
            expected_seq += 1

        return {"ok": True, "events": len(rows)}

    def list(self, *, session_id: str, limit: int, tenant_id: str | None) -> list[tuple[Any, ...]]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                if tenant_id is None:
                    cur.execute(
                        "SELECT ts_ms, session_id, tenant_id, project_id, type, payload_json FROM audit_events WHERE session_id = %s ORDER BY id ASC LIMIT %s",
                        (session_id, limit),
                    )
                else:
                    cur.execute(
                        "SELECT ts_ms, session_id, tenant_id, project_id, type, payload_json FROM audit_events WHERE tenant_id = %s AND session_id = %s ORDER BY id ASC LIMIT %s",
                        (tenant_id, session_id, limit),
                    )
                return list(cur.fetchall())

    def list_types(self, *, session_id: str, tenant_id: str | None) -> list[str]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                if tenant_id is None:
                    cur.execute(
                        "SELECT DISTINCT type FROM audit_events WHERE session_id = %s ORDER BY type ASC",
                        (session_id,),
                    )
                else:
                    cur.execute(
                        "SELECT DISTINCT type FROM audit_events WHERE tenant_id = %s AND session_id = %s ORDER BY type ASC",
                        (tenant_id, session_id),
                    )
                return [r[0] for r in cur.fetchall()]

    def iter_all_sessions(self, *, tenant_id: str | None) -> Iterable[str]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                if tenant_id is None:
                    cur.execute("SELECT DISTINCT session_id FROM audit_events ORDER BY session_id DESC")
                else:
                    cur.execute(
                        "SELECT DISTINCT session_id FROM audit_events WHERE tenant_id = %s ORDER BY session_id DESC",
                        (tenant_id,),
                    )
                for r in cur.fetchall():
                    yield r[0]

    def session_exists(self, *, session_id: str, tenant_id: str | None) -> bool:
        with self._conn() as conn:
            with conn.cursor() as cur:
                if tenant_id is None:
                    cur.execute("SELECT 1 FROM audit_events WHERE session_id = %s LIMIT 1", (session_id,))
                else:
                    cur.execute(
                        "SELECT 1 FROM audit_events WHERE tenant_id = %s AND session_id = %s LIMIT 1",
                        (tenant_id, session_id),
                    )
                return cur.fetchone() is not None


def _build_backend(database: str) -> _AuditBackend:
    # Backwards-compat: if it doesn't look like a URL, treat as sqlite path.
    if "://" not in database:
        return _SqliteBackend(database)

    parsed = urlparse(database)
    scheme = (parsed.scheme or "").lower()

    if scheme == "sqlite":
        # sqlite:////path -> /path
        path = database.replace("sqlite:////", "/")
        return _SqliteBackend(path)

    if scheme in {"postgres", "postgresql"}:
        return _PostgresBackend(database)

    raise ValueError(f"Unsupported DATABASE_URL scheme: {scheme}")
