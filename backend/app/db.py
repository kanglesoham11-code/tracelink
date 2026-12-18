"""PostgreSQL persistence layer (Psycopg 3 + connection pooling + Alembic).

Replaces the original SQLite layer while preserving Sentinel's explicit SQL
interface (``db()``, ``connect()``, ``rows()``, ``one()``, ``append_audit()``,
``record_trace()``, ``verify_audit_chain()``).

The audit log remains hash chained (``prev_hash`` -> ``hash``) so tampering
with any earlier row invalidates every later row.
"""

from __future__ import annotations

import atexit
import json
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
from psycopg.rows import tuple_row
from psycopg_pool import ConnectionPool

from . import config

_pool_lock = threading.Lock()
_init_lock = threading.Lock()
_pool: ConnectionPool | None = None
_pool_url: str | None = None

_BACKEND_DIR = Path(__file__).resolve().parent.parent


class DatabaseError(RuntimeError):
    """Base error for PostgreSQL configuration or connectivity failures."""


class DatabaseConfigError(DatabaseError):
    """Raised when DATABASE_URL is missing or malformed."""


class DatabaseConnectionError(DatabaseError):
    """Raised when PostgreSQL cannot be reached or a pool checkout fails."""


class PgRow(dict):
    """Dict-like row that also supports positional indexing (``row[0]``)."""

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        normalized = [_normalize_value(v) for v in values]
        super().__init__(zip(columns, normalized))
        self._values = tuple(normalized)

    def __getitem__(self, key: str | int) -> Any:  # type: ignore[override]
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _normalize_value(value: Any) -> Any:
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    return value


def _translate_sql(sql: str) -> str:
    """Convert ``?`` bind placeholders outside single-quoted literals to ``%s``."""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class PgCursor:
    """Cursor wrapper returning ``PgRow`` instances."""

    def __init__(self, raw_cursor: psycopg.Cursor[Any]) -> None:
        self._cur = raw_cursor
        self._columns = [desc.name for desc in (raw_cursor.description or ())]

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def fetchone(self) -> PgRow | None:
        row = self._cur.fetchone()
        if row is None:
            return None
        return PgRow(self._columns, row)

    def fetchall(self) -> list[PgRow]:
        return [PgRow(self._columns, row) for row in self._cur.fetchall()]

    def __iter__(self) -> Iterator[PgRow]:
        for row in self._cur:
            yield PgRow(self._columns, row)


class PgConnection:
    """Connection wrapper providing ``conn.execute(sql, params)`` semantics."""

    def __init__(self, raw_conn: psycopg.Connection[Any], *, on_close: Any = None) -> None:
        self._conn = raw_conn
        self._on_close = on_close

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> PgCursor:
        pg_sql = _translate_sql(sql)
        cur = self._conn.cursor(row_factory=tuple_row)
        cur.execute(pg_sql, tuple(params) if params is not None else None)
        return PgCursor(cur)

    def executemany(self, sql: str, seq_of_params: Sequence[Sequence[Any]]) -> None:
        pg_sql = _translate_sql(sql)
        with self._conn.cursor() as cur:
            cur.executemany(pg_sql, seq_of_params)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        if self._on_close is not None:
            cb, self._on_close = self._on_close, None
            cb()
        else:
            self._conn.close()

    def __enter__(self) -> PgConnection:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if exc_type is not None:
                self.rollback()
        finally:
            self.close()


def _validated_database_url() -> str:
    url = config.database_url()
    if not url:
        raise DatabaseConfigError(
            "DATABASE_URL is not configured. Set DATABASE_URL=postgresql://user:password@host:5432/dbname"
        )
    parsed = urlparse(url)
    if parsed.scheme not in ("postgresql", "postgres") or not parsed.hostname or not parsed.path.strip("/"):
        raise DatabaseConfigError(
            "DATABASE_URL must be a valid PostgreSQL URL (postgresql://user:password@host:5432/dbname)"
        )
    return url


def _get_pool() -> ConnectionPool:
    global _pool, _pool_url
    url = _validated_database_url()
    with _pool_lock:
        if _pool is not None and _pool_url == url:
            return _pool
        if _pool is not None:
            _pool.close()
            _pool = None
        try:
            pool = ConnectionPool(
                conninfo=url,
                min_size=config.db_pool_min(),
                max_size=config.db_pool_max(),
                timeout=15.0,
                open=True,
                kwargs={"autocommit": False, "connect_timeout": 10},
            )
            pool.wait(timeout=15.0)
        except psycopg.Error as exc:
            raise DatabaseConnectionError(f"Unable to connect to PostgreSQL: {exc}") from exc
        except Exception as exc:  # noqa: BLE001
            raise DatabaseConnectionError(f"Unable to initialize PostgreSQL pool: {exc}") from exc
        _pool = pool
        _pool_url = url
        return _pool


def close_pool() -> None:
    """Close the active connection pool (used on shutdown or test reconfiguration)."""
    global _pool, _pool_url
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None
            _pool_url = None


atexit.register(close_pool)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def connect() -> PgConnection:
    """Check out a pooled PostgreSQL connection. Caller must close it."""
    pool = _get_pool()
    try:
        ctx = pool.connection(timeout=15.0)
        raw_conn = ctx.__enter__()
    except DatabaseError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DatabaseConnectionError(f"PostgreSQL connection checkout failed: {exc}") from exc

    def _release() -> None:
        ctx.__exit__(None, None, None)

    return PgConnection(raw_conn, on_close=_release)


@contextmanager
def db() -> Iterator[PgConnection]:
    """Transaction-scoped pooled PostgreSQL connection."""
    pool = _get_pool()
    try:
        with pool.connection(timeout=15.0) as raw_conn:
            conn = PgConnection(raw_conn)
            try:
                yield conn
                raw_conn.commit()
            except Exception:
                raw_conn.rollback()
                raise
    except DatabaseError:
        raise
    except psycopg.Error as exc:
        raise DatabaseConnectionError(f"PostgreSQL operation failed: {exc}") from exc


def set_tenant_context(conn: PgConnection, tenant_id: str | None) -> None:
    """Set transaction-local PostgreSQL RLS tenant context."""
    conn.execute("SELECT set_config('app.current_tenant_id', ?, true)", (tenant_id or "",))


def init_db() -> None:
    """Ensure Alembic migrations are at head. Fails loudly if migration fails."""
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    _validated_database_url()
    with _init_lock:
        alembic_cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
        head_rev = ScriptDirectory.from_config(alembic_cfg).get_current_head()
        try:
            with db() as conn:
                row = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
                if row and row[0] == head_rev:
                    return
        except DatabaseConnectionError:
            # alembic_version table may not exist yet; proceed to upgrade.
            pass
        command.upgrade(alembic_cfg, "head")


def reset_db(conn: PgConnection | None = None) -> None:
    if conn is not None:
        _truncate(conn)
        return
    with db() as pooled:
        _truncate(pooled)


def _truncate(conn: PgConnection) -> None:
    conn.execute(
        "TRUNCATE TABLE "
        "audit_log, agent_trace_events, llm_cache, proposals, agent_runs, "
        "exceptions, faults, transaction_lines, aggregations, event_epcs, events, "
        "shipments, serials, lots, products, tenants, meta "
        "RESTART IDENTITY CASCADE"
    )


def rows(conn: PgConnection, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def one(conn: PgConnection, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def record_trace(
    conn: PgConnection,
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
    conn: PgConnection,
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


def verify_audit_chain(conn: PgConnection) -> dict[str, Any]:
    prev = "GENESIS"
    count = 0
    for row in conn.execute("SELECT * FROM audit_log ORDER BY seq ASC"):
        raw_payload = row["payload"]
        if isinstance(raw_payload, (dict, list)):
            body = json.dumps(raw_payload, sort_keys=True, separators=(",", ":"))
        else:
            body = raw_payload
        expected = sha256(
            f"{prev}|{row['ts']}|{row['actor']}|{row['action']}|{row['entity_type']}|{row['entity_id']}|{body}".encode()
        ).hexdigest()
        if expected != row["hash"] or row["prev_hash"] != prev:
            return {"valid": False, "broken_at": row["seq"], "count": count}
        prev = row["hash"]
        count += 1
    return {"valid": True, "broken_at": None, "count": count}
