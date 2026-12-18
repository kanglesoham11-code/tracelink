"""Standalone SQLite-to-PostgreSQL data migration utility for Sentinel.

Reads the source SQLite database in read-only mode (never modifying or
deleting it), transfers all records to PostgreSQL in dependency order,
resets identity sequences, and validates row counts and audit-chain integrity.

Usage:
    python -m app.migrate_sqlite --sqlite-path backend/sentinel.db
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .db import PgConnection, connect, init_db, verify_audit_chain

TABLE_ORDER = [
    "tenants",
    "products",
    "lots",
    "serials",
    "shipments",
    "events",
    "event_epcs",
    "aggregations",
    "transaction_lines",
    "faults",
    "exceptions",
    "agent_runs",
    "proposals",
    "audit_log",
    "meta",
    "agent_trace_events",
    "llm_cache",
]

BOOLEAN_COLUMNS = {
    "serials": {"commissioned", "decommissioned"},
    "faults": {"ambiguous"},
    "exceptions": {"suspect", "truth_ambiguous"},
    "proposals": {"requires_approval"},
}

JSON_COLUMNS = {
    "events": {"raw"},
    "exceptions": {"detail", "evidence"},
    "agent_runs": {"trace"},
    "proposals": {
        "evidence_event_ids",
        "draft_corrective_event",
        "guardrail",
        "confidence_breakdown",
        "critic",
        "agent_meta",
    },
    "audit_log": {"payload"},
    "agent_trace_events": {"payload", "tool_input_json"},
    "llm_cache": {"response", "meta"},
}

IDENTITY_SEQUENCES = [
    ("transaction_lines", "id"),
    ("audit_log", "seq"),
    ("agent_trace_events", "id"),
]


def _coerce_value(table: str, col: str, value: Any) -> Any:
    if value is None:
        return None
    if col in BOOLEAN_COLUMNS.get(table, set()):
        return bool(value)
    if col in JSON_COLUMNS.get(table, set()) and isinstance(value, str):
        try:
            json.loads(value)
            return value
        except json.JSONDecodeError:
            return json.dumps(value)
    return value


def _insert_sql(table: str, columns: list[str]) -> str:
    cols = ", ".join(columns)
    placeholders = ", ".join("?" for _ in columns)
    return f"INSERT INTO {table} ({cols}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"


def migrate_sqlite_to_postgres(
    sqlite_path: Path,
    pg_conn: PgConnection | None = None,
) -> dict[str, Any]:
    """Copy all data from a read-only SQLite file into PostgreSQL and validate."""
    resolved = sqlite_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"SQLite database not found: {resolved}")

    src = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    owns_conn = pg_conn is None
    dst = pg_conn or connect()

    table_stats: dict[str, dict[str, int]] = {}
    errors: list[str] = []

    try:
        src_tables = {
            row[0]
            for row in src.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

        for table in TABLE_ORDER:
            if table not in src_tables:
                table_stats[table] = {"source": 0, "inserted": 0, "destination": 0, "failed": 0}
                continue

            src_rows = src.execute(f"SELECT * FROM {table}").fetchall()
            src_count = len(src_rows)
            inserted = 0
            failed = 0

            if src_rows:
                columns = list(src_rows[0].keys())
                sql = _insert_sql(table, columns)
                for row in src_rows:
                    values = tuple(_coerce_value(table, col, row[col]) for col in columns)
                    try:
                        cur = dst.execute(sql, values)
                        inserted += max(0, cur.rowcount)
                    except Exception as exc:  # noqa: BLE001
                        failed += 1
                        errors.append(f"{table}: {exc}")

            dst_count = dst.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            table_stats[table] = {
                "source": src_count,
                "inserted": inserted,
                "destination": int(dst_count),
                "failed": failed,
            }

        for table, pk_col in IDENTITY_SEQUENCES:
            dst.execute(
                f"SELECT setval(pg_get_serial_sequence('{table}', '{pk_col}'),"
                f" COALESCE((SELECT MAX({pk_col}) FROM {table}), 1), true)"
            )

        if owns_conn:
            dst.commit()

        audit_check = verify_audit_chain(dst)
        mismatches = [
            table
            for table, stat in table_stats.items()
            if stat["destination"] < stat["source"]
        ]
        return {
            "sqlite_path": str(resolved),
            "tables": table_stats,
            "mismatches": mismatches,
            "audit_chain": audit_check,
            "errors": errors,
            "valid": not mismatches and not errors and audit_check.get("valid", False),
        }
    finally:
        src.close()
        if owns_conn:
            dst.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate Sentinel data from SQLite to PostgreSQL.")
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "sentinel.db",
        help="Path to the source SQLite database (read-only).",
    )
    args = parser.parse_args(argv)

    init_db()
    report = migrate_sqlite_to_postgres(args.sqlite_path)
    print(json.dumps(report, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
