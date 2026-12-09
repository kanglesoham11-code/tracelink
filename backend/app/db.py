"""SQLite persistence layer.

One file, WAL mode, no ORM. Sentinel's data is append-heavy EPCIS telemetry plus
a small amount of workflow state, so hand-written SQL keeps the custody queries
readable and the whole thing runnable with zero infrastructure.

The audit log is hash chained (``prev_hash`` -> ``hash``) so tampering with any
earlier row invalidates every later row.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

DB_PATH = Path(os.environ.get("SENTINEL_DB", Path(__file__).resolve().parent.parent / "sentinel.db"))
_init_lock = threading.Lock()

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tenants (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  gln TEXT NOT NULL,
  company_prefix TEXT NOT NULL,
  type TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
  gtin TEXT PRIMARY KEY,
  ndc TEXT NOT NULL,
  name TEXT NOT NULL,
  pack_size INTEGER NOT NULL,
  strength TEXT,
  manufacturer_tenant_id TEXT
);

CREATE TABLE IF NOT EXISTS lots (
  id TEXT PRIMARY KEY,
  gtin TEXT NOT NULL,
  lot_number TEXT NOT NULL,
  expiry_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS serials (
  sgtin TEXT PRIMARY KEY,
  gtin TEXT NOT NULL,
  lot_id TEXT,
  commissioned INTEGER NOT NULL DEFAULT 1,
  disposition TEXT NOT NULL DEFAULT 'active',
  owner_tenant_id TEXT,
  location_gln TEXT,
  decommissioned INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS shipments (
  id TEXT PRIMARY KEY,
  source_tenant_id TEXT NOT NULL,
  dest_tenant_id TEXT NOT NULL,
  source_gln TEXT NOT NULL,
  dest_gln TEXT NOT NULL,
  gtin TEXT NOT NULL,
  lot_number TEXT NOT NULL,
  expiry_date TEXT NOT NULL,
  expected_qty INTEGER NOT NULL,
  po_number TEXT NOT NULL,
  ship_date TEXT NOT NULL,
  receive_date TEXT,
  status TEXT NOT NULL DEFAULT 'in_transit',
  route TEXT NOT NULL DEFAULT 'primary'
);

CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  event_time TEXT NOT NULL,
  record_time TEXT NOT NULL,
  action TEXT,
  biz_step TEXT,
  disposition TEXT,
  read_point_gln TEXT,
  biz_location_gln TEXT,
  submitting_tenant_id TEXT NOT NULL,
  shipment_id TEXT,
  raw TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS event_epcs (
  event_id TEXT NOT NULL,
  sgtin TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS aggregations (
  event_id TEXT NOT NULL,
  parent_sscc TEXT NOT NULL,
  child_epc TEXT NOT NULL,
  action TEXT NOT NULL,
  shipment_id TEXT NOT NULL,
  stage TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transaction_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  shipment_id TEXT NOT NULL,
  gtin TEXT NOT NULL,
  lot_number TEXT NOT NULL,
  expiry_date TEXT NOT NULL,
  qty INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS faults (
  id TEXT PRIMARY KEY,
  shipment_id TEXT NOT NULL,
  exception_type TEXT NOT NULL,
  root_cause_code TEXT NOT NULL,
  ambiguous INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS exceptions (
  id TEXT PRIMARY KEY,
  type TEXT NOT NULL,
  severity TEXT NOT NULL,
  suspect INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'open',
  shipment_id TEXT NOT NULL,
  subject TEXT NOT NULL,
  detected_at TEXT NOT NULL,
  summary TEXT NOT NULL,
  detail TEXT NOT NULL,
  evidence TEXT NOT NULL,
  truth_code TEXT,
  truth_ambiguous INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  UNIQUE (type, shipment_id, subject)
);

CREATE TABLE IF NOT EXISTS agent_runs (
  id TEXT PRIMARY KEY,
  exception_id TEXT NOT NULL,
  model TEXT NOT NULL,
  backend TEXT NOT NULL,
  state TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  trace TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY,
  exception_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  root_cause TEXT NOT NULL,
  root_cause_code TEXT NOT NULL,
  confidence REAL NOT NULL,
  proposed_action TEXT NOT NULL,
  evidence_event_ids TEXT NOT NULL,
  draft_partner_message TEXT NOT NULL,
  draft_corrective_event TEXT,
  requires_approval INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'pending',
  guardrail TEXT NOT NULL,
  created_at TEXT NOT NULL,
  decided_at TEXT,
  decided_by TEXT,
  decision_note TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  actor TEXT NOT NULL,
  tenant_id TEXT,
  action TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_trace_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  exception_id TEXT NOT NULL,
  agent_name TEXT NOT NULL,
  step_type TEXT NOT NULL,
  input_summary TEXT NOT NULL DEFAULT '',
  output_summary TEXT NOT NULL DEFAULT '',
  payload TEXT NOT NULL DEFAULT '{}',
  tool_name TEXT,
  tool_input_json TEXT,
  tool_output_summary TEXT,
  model TEXT,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  latency_ms INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'ok',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_cache (
  cache_key TEXT PRIMARY KEY,
  model TEXT NOT NULL,
  response TEXT NOT NULL,
  meta TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_event_epcs_sgtin ON event_epcs(sgtin);
CREATE INDEX IF NOT EXISTS idx_events_shipment ON events(shipment_id);
CREATE INDEX IF NOT EXISTS idx_events_loc ON events(biz_location_gln, event_time);
CREATE INDEX IF NOT EXISTS idx_agg_shipment ON aggregations(shipment_id);
CREATE INDEX IF NOT EXISTS idx_exceptions_status ON exceptions(status, detected_at);
CREATE INDEX IF NOT EXISTS idx_exceptions_shipment ON exceptions(shipment_id);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_id);
CREATE INDEX IF NOT EXISTS idx_agent_runs_exc ON agent_runs(exception_id);
CREATE INDEX IF NOT EXISTS idx_trace_run ON agent_trace_events(run_id);
CREATE INDEX IF NOT EXISTS idx_trace_exception ON agent_trace_events(exception_id, id);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with _init_lock:
        with db() as conn:
            conn.executescript(SCHEMA)
            _migrate(conn)
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema', '2')")


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive migrations so an existing demo database keeps working."""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(proposals)")}
    for column, ddl in (
        ("confidence_breakdown", "TEXT"),
        ("critic", "TEXT"),
        ("agent_meta", "TEXT"),
    ):
        if column not in existing:
            conn.execute(f"ALTER TABLE proposals ADD COLUMN {column} {ddl}")


def reset_db(conn: sqlite3.Connection | None = None) -> None:
    if conn is not None:
        _truncate(conn)
        return
    with db() as conn:
        _truncate(conn)


def _truncate(conn: sqlite3.Connection) -> None:
    if True:
        tables = [
            "audit_log", "agent_trace_events", "llm_cache", "proposals", "agent_runs",
            "exceptions", "faults",
            "transaction_lines", "aggregations", "event_epcs", "events",
            "shipments", "serials", "lots", "products", "tenants", "meta",
        ]
        for table in tables:
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('audit_log','transaction_lines')")


def rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def record_trace(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    exception_id: str,
    agent_name: str,
    step_type: str,
    status: str = "ok",
    input_summary: str = "",
    output_summary: str = "",
    payload: dict[str, Any] | None = None,
    tool_name: str | None = None,
    tool_input: dict[str, Any] | None = None,
    tool_output_summary: str | None = None,
    model: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: int = 0,
) -> None:
    """Append one agent/tool step. The trace is append-only, like the audit log."""
    conn.execute(
        "INSERT INTO agent_trace_events (run_id, exception_id, agent_name, step_type,"
        " input_summary, output_summary, payload, tool_name, tool_input_json,"
        " tool_output_summary, model, input_tokens, output_tokens, latency_ms, status, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id, exception_id, agent_name, step_type,
            input_summary[:600], output_summary[:600],
            json.dumps(payload or {}, default=str)[:8000],
            tool_name,
            json.dumps(tool_input, default=str) if tool_input is not None else None,
            tool_output_summary,
            model, input_tokens, output_tokens, latency_ms, status, now_iso(),
        ),
    )


def append_audit(
    conn: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: str,
    payload: dict[str, Any] | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Append one tamper-evident audit record, chaining to the previous hash."""
    last = conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = last["hash"] if last else "GENESIS"
    ts = now_iso()
    body = json.dumps(payload or {}, sort_keys=True, separators=(",", ":"))
    digest = sha256(
        f"{prev_hash}|{ts}|{actor}|{action}|{entity_type}|{entity_id}|{body}".encode()
    ).hexdigest()
    conn.execute(
        "INSERT INTO audit_log (ts, actor, tenant_id, action, entity_type, entity_id, payload, prev_hash, hash)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (ts, actor, tenant_id, action, entity_type, entity_id, body, prev_hash, digest),
    )
    return {"ts": ts, "hash": digest, "prev_hash": prev_hash}


def verify_audit_chain(conn: sqlite3.Connection) -> dict[str, Any]:
    prev = "GENESIS"
    count = 0
    for row in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC"):
        body = row["payload"]
        expected = sha256(
            f"{prev}|{row['ts']}|{row['actor']}|{row['action']}|{row['entity_type']}|{row['entity_id']}|{body}".encode()
        ).hexdigest()
        if expected != row["hash"] or row["prev_hash"] != prev:
            return {"valid": False, "broken_at": row["seq"], "count": count}
        prev = row["hash"]
        count += 1
    return {"valid": True, "broken_at": None, "count": count}
