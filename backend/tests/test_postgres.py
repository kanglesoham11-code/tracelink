"""PostgreSQL configuration, pooling, error handling, and migration tests."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import config
from app.db import (
    DatabaseConfigError,
    DatabaseConnectionError,
    PgRow,
    _translate_sql,
    close_pool,
    connect,
    db,
    init_db,
    reset_db,
    set_tenant_context,
    verify_audit_chain,
)
from app.migrate_sqlite import _coerce_value, migrate_sqlite_to_postgres


def _live_pg_available() -> bool:
    return bool(config.database_url())


def test_missing_database_url_raises_config_error(monkeypatch):
    close_pool()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(DatabaseConfigError):
        connect()


def test_invalid_database_url_raises_config_error(monkeypatch):
    close_pool()
    monkeypatch.setenv("DATABASE_URL", "mysql://user:pass@localhost:3306/db")
    with pytest.raises(DatabaseConfigError):
        connect()


def test_unreachable_postgres_raises_connection_error(monkeypatch):
    close_pool()
    monkeypatch.setenv("DATABASE_URL", "postgresql://sentinel:sentinel@127.0.0.1:59999/sentinel")
    try:
        with pytest.raises(DatabaseConnectionError):
            connect()
    finally:
        close_pool()


def test_translate_sql_preserves_quoted_question_marks():
    sql = "SELECT * FROM events WHERE id = ? AND note = 'why?' AND status = ?"
    assert _translate_sql(sql) == "SELECT * FROM events WHERE id = %s AND note = 'why?' AND status = %s"


def test_pg_row_supports_dict_and_positional_access_and_normalizes():
    ts = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
    row = PgRow(["id", "ts", "payload"], ["EXC-1", ts, {"b": 2, "a": 1}])
    assert row["id"] == "EXC-1"
    assert row[0] == "EXC-1"
    assert row["ts"] == "2026-12-18T12:00:00.000Z"
    assert row["payload"] == '{"a":1,"b":2}'


def test_migrate_sqlite_coercion_and_missing_file(tmp_path):
    assert _coerce_value("serials", "commissioned", 1) is True
    assert _coerce_value("serials", "commissioned", 0) is False
    assert _coerce_value("exceptions", "suspect", None) is None
    assert _coerce_value("events", "raw", '{"type":"ObjectEvent"}') == '{"type":"ObjectEvent"}'
    with pytest.raises(FileNotFoundError):
        migrate_sqlite_to_postgres(tmp_path / "missing.db")


def test_alembic_initial_migration_file_exists():
    mig = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0001_initial_schema.py"
    assert mig.is_file()
    text = mig.read_text(encoding="utf-8")
    for table in ("tenants", "products", "lots", "serials", "shipments", "events", "exceptions", "proposals", "audit_log"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in text


@pytest.mark.skipif(not _live_pg_available(), reason="DATABASE_URL not configured for live PostgreSQL tests")
def test_live_postgres_transactions_fk_and_rls():
    init_db()
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO tenants (id, name, gln, company_prefix, type) VALUES (?,?,?,?,?)",
            ("tn-a", "Tenant A", "urn:epc:id:sgln:111111.00001.0", "111111", "manufacturer"),
        )
        conn.execute(
            "INSERT INTO tenants (id, name, gln, company_prefix, type) VALUES (?,?,?,?,?)",
            ("tn-b", "Tenant B", "urn:epc:id:sgln:222222.00001.0", "222222", "pharmacy"),
        )
        conn.execute(
            "INSERT INTO products (gtin, ndc, name, pack_size, manufacturer_tenant_id) VALUES (?,?,?,?,?)",
            ("00311111000011", "11111-0001-01", "Test Drug", 10, "tn-a"),
        )
        conn.execute(
            "INSERT INTO shipments (id, source_tenant_id, dest_tenant_id, source_gln, dest_gln,"
            " gtin, lot_number, expiry_date, expected_qty, po_number, ship_date)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                "SHP-1", "tn-a", "tn-b", "urn:epc:id:sgln:111111.00001.0", "urn:epc:id:sgln:222222.00001.0",
                "00311111000011", "LOT-1", "2028-01-01", 10, "PO-1", "2026-12-01T00:00:00Z",
            ),
        )

        # Savepoint rollback test
        conn.execute("SAVEPOINT sp_rollback")
        conn.execute(
            "INSERT INTO tenants (id, name, gln, company_prefix, type) VALUES (?,?,?,?,?)",
            ("tn-rollback", "Rollback", "urn:epc:id:sgln:333333.00001.0", "333333", "pharmacy"),
        )
        conn.execute("ROLLBACK TO SAVEPOINT sp_rollback")
        assert conn.execute("SELECT COUNT(*) FROM tenants WHERE id = 'tn-rollback'").fetchone()[0] == 0

        # Foreign-key enforcement
        conn.execute("SAVEPOINT sp_fk")
        with pytest.raises(Exception):
            conn.execute(
                "INSERT INTO exceptions (id, type, severity, suspect, shipment_id, subject, detected_at, summary, detail, evidence, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("EXC-BAD", "E1", "high", False, "SHP-MISSING", "subj", "2026-12-01T00:00:00Z", "s", "{}", "[]", "2026-12-01T00:00:00Z"),
            )
        conn.execute("ROLLBACK TO SAVEPOINT sp_fk")

        # RLS tenant isolation check
        set_tenant_context(conn, "tn-a")
        assert conn.execute("SELECT COUNT(*) FROM shipments WHERE id = 'SHP-1'").fetchone()[0] == 1
        set_tenant_context(conn, "tn-other")
        assert conn.execute("SELECT COUNT(*) FROM shipments WHERE id = 'SHP-1'").fetchone()[0] == 0
        set_tenant_context(conn, "")
        assert verify_audit_chain(conn)["valid"] is True
    finally:
        conn.rollback()
        conn.close()
