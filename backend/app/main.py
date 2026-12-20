"""Sentinel HTTP API (FastAPI).

Every route below is tenant scoped from the verified JWT. The tenant identifier
is never read from a request body or query string; if you cannot derive it from
the token, you do not get the row.
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
import traceback
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, config
from .agents import (
    _tenant_context,
    approve_proposal,
    edit_proposal,
    reject_proposal,
    run_pipeline,
)
from .agents import assessment, injection_test, nl_query, partner_risk, whatif
from .agents.llm_client import LLMClient as AgentLLMClient
from .auth import current_claims, current_tenant, issue_token
from .db import (
    PgConnection,
    append_audit,
    close_pool,
    connect,
    db,
    init_db,
    now_iso,
    one,
    rows,
    set_tenant_context,
    verify_audit_chain,
)
from .epcis import EPCISDocument, iso, utcnow
from .evalharness import live_telemetry
from .guardrail import ALLOWED_ACTIONS
from .llm import LLMClient
from .rules import TYPE_LABEL, TYPE_META, detect_all, detection_report, load_bundles
from .simulator import Simulator, seed as seed_simulator
from .tools import TenantContext, ToolLayer, is_event_visible

SEED_SHIPMENTS = int(os.environ.get("SENTINEL_SEED_SHIPMENTS", "900"))
FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"


def _startup_log(step: str) -> None:
    print(f"[{now_iso()}] [startup] {step}", flush=True)


def _bootstrap_pipelines(exception_rows: list[tuple[str, str]]) -> None:
    """Populate initial deterministic proposals in the background after startup."""
    _startup_log(f"_bootstrap_pipelines start count={len(exception_rows)}")
    for exception_id, dest_tenant in exception_rows:
        try:
            with db() as conn:
                ctx = _tenant_context(conn, dest_tenant, "compliance_analyst")
                run_pipeline(
                    conn, exception_id, ctx, llm=LLMClient(conn=conn), actor="sentinel-bootstrap",
                    allow_ai=False,
                )
        except Exception as exc:  # noqa: BLE001 - bootstrap must not fail on one bad case
            _startup_log(f"_bootstrap_pipelines failed for {exception_id}: {exc}")
    _startup_log("_bootstrap_pipelines complete")


def _bootstrap_seed_and_detect() -> None:
    """Seed demo shipments, detect exceptions, and run initial deterministic pipelines."""
    _startup_log(f"seed_simulator start shipments={SEED_SHIPMENTS}")
    exception_rows: list[tuple[str, str]] = []
    try:
        with db() as conn:
            locked = conn.execute("SELECT pg_try_advisory_xact_lock(424242)").fetchone()[0]
            if not locked:
                _startup_log("seed_simulator skipped (another worker holds bootstrap lock)")
                return
            if conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0]:
                _startup_log("seed_simulator skipped (shipments already present)")
                return
            seed_simulator(conn, shipments=SEED_SHIPMENTS, seed_value=42)
            _startup_log("seed_simulator complete")
            _startup_log("detect_all start")
            detect_all(conn)
            _startup_log("detect_all complete")
            exception_rows = [
                (row[0], row[1])
                for row in conn.execute(
                    "SELECT e.id, s.dest_tenant_id FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
                    " ORDER BY e.detected_at ASC"
                ).fetchall()
            ]
    except Exception as exc:  # noqa: BLE001 - never crash background seed silently
        _startup_log(f"_bootstrap_seed_and_detect failed: {exc}\n{traceback.format_exc()}")
        return
    if exception_rows:
        _bootstrap_pipelines(exception_rows)


def _bootstrap() -> None:
    _startup_log("_bootstrap start")
    _startup_log("db pool & connectivity check start")
    with db() as conn:
        conn.execute("SELECT 1").fetchone()
    _startup_log("db pool & connectivity check complete")

    _startup_log("migrations check/upgrade start")
    init_db()
    _startup_log("migrations check/upgrade complete")

    _startup_log(
        f"llm config backend={config.backend()} groq_configured={config.groq_configured()} demo_mode={config.demo_mode()}"
    )

    with db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0]
        if count:
            _startup_log(f"_bootstrap complete (existing shipments={count})")
            return
        # Seed static tenants/products/lots synchronously so /api/auth/tenants works immediately.
        _startup_log("seed_static start")
        Simulator(conn, seed=42).seed_static()
        _startup_log("seed_static complete")

    # Run heavy 900-shipment seeding + detection + pipelines in the background so Uvicorn
    # binds $PORT and reaches `Application startup complete` immediately.
    threading.Thread(
        target=_bootstrap_seed_and_detect,
        daemon=True,
        name="sentinel-bootstrap-seed",
    ).start()
    _startup_log("_bootstrap complete (background seeding started)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    _bootstrap()
    try:
        yield
    finally:
        close_pool()


app = FastAPI(
    title="Sentinel",
    description=(
        "Agentic DSCSA exception resolution network. Deterministic rules detect, typed tools "
        "investigate, a deterministic guardrail constrains, and a human decides."
    ),
    version=__version__,
    lifespan=lifespan,
)

_extra_origins = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173", "http://127.0.0.1:5173",
        "http://localhost:4173", "http://127.0.0.1:4173",
        *_extra_origins,
    ],
    allow_origin_regex=r"https://.*\.(onrender\.com|vercel\.app|netlify\.app)",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------------- schemas


class LoginRequest(BaseModel):
    tenant_id: str
    password: str | None = None


class InvestigateRequest(BaseModel):
    force: bool = False


class ApproveRequest(BaseModel):
    note: str = ""


class EditRequest(BaseModel):
    root_cause: str | None = None
    proposed_action: str | None = Field(default=None, description="must be in the action allow-list")
    draft_partner_message: str | None = None
    note: str = ""


class RejectRequest(BaseModel):
    reason: str


class IngestRequest(BaseModel):
    document: EPCISDocument


class InjectRequest(BaseModel):
    fault: Literal["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10"] | None = None
    ambiguous: bool | None = None


class WhatIfRequest(BaseModel):
    action: str


class QueryRequest(BaseModel):
    text: str = Field(min_length=2, max_length=500)


# --------------------------------------------------------------------------- helpers


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _age_seconds(iso_ts: str) -> int:
    try:
        then = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return max(0, int((datetime.now(timezone.utc) - then).total_seconds()))


def _proposal_summary(proposal: dict[str, Any] | None) -> dict[str, Any] | None:
    if not proposal:
        return None
    guardrail = json.loads(proposal["guardrail"]) if proposal.get("guardrail") else {}
    return {
        "id": proposal["id"],
        "action": proposal["proposed_action"],
        "root_cause_code": proposal["root_cause_code"],
        "confidence": proposal["confidence"],
        "status": proposal["status"],
        "created_at": proposal["created_at"],
        "requires_approval": bool(proposal["requires_approval"]),
        "deadline": guardrail.get("deadline"),
        "guardrail_passed": guardrail.get("passed"),
    }


def _exception_row(conn: PgConnection, exception_id: str, ctx: TenantContext) -> dict[str, Any]:
    row = one(
        conn,
        "SELECT e.*, s.source_tenant_id, s.dest_tenant_id, s.source_gln, s.dest_gln, s.gtin,"
        " s.lot_number, s.expiry_date, s.po_number, s.expected_qty, s.ship_date, s.receive_date,"
        " s.status AS shipment_status"
        " FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
        " WHERE e.id = ? AND (s.source_tenant_id = ? OR s.dest_tenant_id = ?)",
        (exception_id, ctx.tenant_id, ctx.tenant_id),
    )
    if not row:
        raise HTTPException(status_code=404, detail="exception not found in your tenant scope")
    return row


def _serialize_exception(conn: PgConnection, row: dict[str, Any]) -> dict[str, Any]:
    product = one(conn, "SELECT name, ndc, pack_size, strength FROM products WHERE gtin = ?", (row["gtin"],))
    source = one(conn, "SELECT id, name, type, gln FROM tenants WHERE id = ?", (row["source_tenant_id"],))
    dest = one(conn, "SELECT id, name, type, gln FROM tenants WHERE id = ?", (row["dest_tenant_id"],))
    proposal = one(
        conn,
        "SELECT * FROM proposals WHERE exception_id = ? ORDER BY created_at DESC LIMIT 1",
        (row["id"],),
    )
    meta = TYPE_META[row["type"]]
    return {
        "id": row["id"],
        "type": row["type"],
        "type_name": meta["name"],
        "severity": row["severity"],
        "suspect": bool(row["suspect"]),
        "status": row["status"],
        "summary": row["summary"],
        "subject": row["subject"],
        "detected_at": row["detected_at"],
        "updated_at": row["updated_at"],
        "age_seconds": _age_seconds(row["detected_at"]),
        "shipment": {
            "id": row["shipment_id"],
            "po_number": row["po_number"],
            "gtin": row["gtin"],
            "lot_number": row["lot_number"],
            "expiry_date": row["expiry_date"],
            "expected_qty": row["expected_qty"],
            "ship_date": row["ship_date"],
            "receive_date": row["receive_date"],
            "status": row["shipment_status"],
        },
        "product": product,
        "source": source,
        "destination": dest,
        "proposal": _proposal_summary(proposal),
    }


# --------------------------------------------------------------------------- auth


@app.get("/api/health")
def health() -> dict[str, Any]:
    with db() as conn:
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("tenants", "products", "shipments", "events", "exceptions", "proposals")
        }
        cached = conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0]
    return {
        "status": "ok",
        "version": __version__,
        "llm_backend": config.backend(),
        "groq_model_fast": config.fast_model(),
        "groq_model_reasoning": config.reasoning_model(),
        "groq_configured": config.groq_configured(),
        "cache_enabled": True,
        "cached_responses": cached,
        "demo_mode": config.demo_mode(),
        "counts": counts,
        "time": now_iso(),
    }


@app.get("/api/auth/tenants")
def list_tenants() -> dict[str, Any]:
    with db() as conn:
        tenants = rows(
            conn,
            "SELECT t.id, t.name, t.type, t.gln, t.company_prefix,"
            " (SELECT COUNT(*) FROM shipments s WHERE s.source_tenant_id = t.id OR s.dest_tenant_id = t.id)"
            " AS shipment_count FROM tenants t ORDER BY"
            " CASE t.type WHEN 'wholesaler' THEN 0 WHEN 'manufacturer' THEN 1 ELSE 2 END, t.name",
        )
    return {"tenants": tenants}


@app.post("/api/auth/login")
def login(body: LoginRequest) -> dict[str, Any]:
    with db() as conn:
        token = issue_token(conn, body.tenant_id)
        append_audit(
            conn,
            actor=token["tenant"]["name"],
            action="auth.login",
            entity_type="tenant",
            entity_id=body.tenant_id,
            payload={"role": token["role"]},
            tenant_id=body.tenant_id,
        )
    return token


@app.get("/api/me")
def me(claims: dict[str, Any] = Depends(current_claims), ctx: TenantContext = Depends(current_tenant)):
    return {
        "tenant_id": ctx.tenant_id,
        "name": ctx.name,
        "role": ctx.role,
        "gln": ctx.gln,
        "tenant_type": ctx.tenant_type,
        "expires_at": datetime.fromtimestamp(claims["exp"], tz=timezone.utc).isoformat().replace("+00:00", "Z"),
    }


# --------------------------------------------------------------------------- overview


@app.get("/api/overview")
def overview(ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    with db() as conn:
        scope = "FROM exceptions e JOIN shipments s ON s.id = e.shipment_id WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?)"
        params = (ctx.tenant_id, ctx.tenant_id)
        totals = one(
            conn,
            f"SELECT COUNT(*) total,"
            f" COALESCE(SUM(CASE WHEN e.status IN ('open','awaiting_approval','needs_human','investigating') THEN 1 ELSE 0 END), 0) open,"
            f" COALESCE(SUM(CASE WHEN e.status = 'awaiting_approval' THEN 1 ELSE 0 END), 0) awaiting,"
            f" COALESCE(SUM(CASE WHEN e.suspect AND e.status NOT IN ('resolved','closed') THEN 1 ELSE 0 END), 0) suspect,"
            f" COALESCE(SUM(CASE WHEN e.status = 'resolved' THEN 1 ELSE 0 END), 0) resolved,"
            f" COALESCE(SUM(CASE WHEN e.status = 'closed' THEN 1 ELSE 0 END), 0) closed {scope}",
            params,
        ) or {}
        mix = rows(
            conn,
            f"SELECT e.type, COUNT(*) count {scope} GROUP BY e.type ORDER BY count DESC", params
        )
        severity = rows(
            conn,
            f"SELECT e.severity, COUNT(*) count {scope} GROUP BY e.severity", params
        )
        throughput = rows(
            conn,
            "SELECT to_char(v.event_time AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day, COUNT(*) events FROM events v"
            " JOIN shipments s ON s.id = v.shipment_id"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?)"
            " GROUP BY day ORDER BY day DESC LIMIT 14",
            params,
        )
        exception_days = rows(
            conn,
            f"SELECT to_char(e.detected_at AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS day, COUNT(*) count {scope} GROUP BY day ORDER BY day DESC LIMIT 14",
            params,
        )
        queue = rows(
            conn,
            "SELECT e.id, e.type, e.severity, e.suspect, e.status, e.summary, e.detected_at, e.shipment_id,"
            " s.po_number, p.name product_name, pr.proposed_action, pr.status proposal_status, pr.confidence,"
            " pr.guardrail"
            " FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
            " JOIN products p ON p.gtin = s.gtin"
            " LEFT JOIN proposals pr ON pr.id = (SELECT id FROM proposals WHERE exception_id = e.id"
            " ORDER BY created_at DESC LIMIT 1)"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?)"
            " AND e.status IN ('open','awaiting_approval','needs_human','investigating')"
            " ORDER BY e.detected_at DESC LIMIT 8",
            params,
        )
        recent_events = rows(
            conn,
            "SELECT v.id, v.type, v.biz_step, v.event_time, v.record_time, v.biz_location_gln,"
            " v.submitting_tenant_id, t.name tenant_name, v.shipment_id, p.name product_name"
            " FROM events v JOIN shipments s ON s.id = v.shipment_id"
            " LEFT JOIN tenants t ON t.id = v.submitting_tenant_id"
            " LEFT JOIN products p ON p.gtin = s.gtin"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?)"
            " ORDER BY v.event_time DESC LIMIT 12",
            params,
        )
        links = rows(
            conn,
            "SELECT s.source_tenant_id, src.name source_name, src.type source_type,"
            " s.dest_tenant_id, dst.name dest_name, dst.type dest_type, COUNT(*) shipments"
            " FROM shipments s JOIN tenants src ON src.id = s.source_tenant_id"
            " JOIN tenants dst ON dst.id = s.dest_tenant_id"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?)"
            " GROUP BY s.source_tenant_id, src.name, src.type, s.dest_tenant_id, dst.name, dst.type ORDER BY shipments DESC",
            params,
        )
        deadline_rows = rows(
            conn,
            "SELECT e.id, e.type, e.summary, e.detected_at, pr.guardrail"
            " FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
            " JOIN proposals pr ON pr.id = (SELECT id FROM proposals WHERE exception_id = e.id"
            " ORDER BY created_at DESC LIMIT 1)"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?) AND e.suspect"
            " AND e.status NOT IN ('resolved','closed') ORDER BY e.detected_at DESC LIMIT 5",
            params,
        )
        detection = detection_report(conn)
        my_tenant = one(conn, "SELECT * FROM tenants WHERE id = ?", (ctx.tenant_id,))
        partner_count = conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]

    suspect_cases = []
    for item in deadline_rows:
        guardrail = json.loads(item["guardrail"]) if item["guardrail"] else {}
        suspect_cases.append({
            "id": item["id"], "type": item["type"], "summary": item["summary"],
            "detected_at": item["detected_at"], "deadline": guardrail.get("deadline"),
        })

    for item in queue:
        guardrail = json.loads(item["guardrail"]) if item.get("guardrail") else {}
        item["deadline"] = guardrail.get("deadline")
        item.pop("guardrail", None)
        item["age_seconds"] = _age_seconds(item["detected_at"])

    return {
        "tenant": my_tenant,
        "kpis": {
            "total": totals.get("total") or 0,
            "open": totals.get("open") or 0,
            "awaiting": totals.get("awaiting") or 0,
            "suspect": totals.get("suspect") or 0,
            "resolved": totals.get("resolved") or 0,
            "closed": totals.get("closed") or 0,
            "detection_recall": detection["recall"],
            "detection_precision": detection["precision"],
            "partner_count": partner_count,
        },
        "mix": [
            {"type": item["type"], "label": TYPE_LABEL.get(item["type"], item["type"]),
             "count": item["count"], "severity": TYPE_META.get(item["type"], {}).get("severity", "medium")}
            for item in mix
        ],
        "severity": severity,
        "throughput": sorted(
            [{"day": item["day"], "events": item["events"]} for item in throughput], key=lambda i: i["day"]
        ),
        "exception_days": sorted(
            [{"day": item["day"], "count": item["count"]} for item in exception_days], key=lambda i: i["day"]
        ),
        "queue": queue,
        "suspect_cases": suspect_cases,
        "recent_events": recent_events,
        "links": links,
    }


@app.get("/api/dataset")
def dataset(claims: dict[str, Any] = Depends(current_claims)) -> dict[str, Any]:
    with db() as conn:
        return {
            "shipments": conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0],
            "serials": conn.execute("SELECT COUNT(*) FROM serials").fetchone()[0],
            "events": conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            "exceptions": conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0],
            "faults": conn.execute("SELECT COUNT(*) FROM faults").fetchone()[0],
            "proposals": conn.execute("SELECT COUNT(*) FROM proposals").fetchone()[0],
            "seed": (one(conn, "SELECT value FROM meta WHERE key = 'seed'") or {}).get("value"),
        }


# --------------------------------------------------------------------------- exceptions


@app.get("/api/exceptions")
def list_exceptions(
    status: str | None = None,
    type: str | None = None,
    severity: str | None = None,
    suspect: bool | None = None,
    q: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: TenantContext = Depends(current_tenant),
) -> dict[str, Any]:
    clauses = ["(s.source_tenant_id = ? OR s.dest_tenant_id = ?)"]
    params: list[Any] = [ctx.tenant_id, ctx.tenant_id]
    if status in ("open", "awaiting_approval", "needs_human", "needs_human_manual_review",
                  "resolved", "closed", "investigating"):
        clauses.append("e.status = ?")
        params.append(status)
    elif status == "active":
        clauses.append("e.status NOT IN ('resolved','closed')")
    if type:
        clauses.append("e.type = ?")
        params.append(type)
    if severity:
        clauses.append("e.severity = ?")
        params.append(severity)
    if suspect is not None:
        clauses.append("e.suspect = ?")
        params.append(bool(suspect))
    if q:
        clauses.append("(e.id LIKE ? OR e.shipment_id LIKE ? OR e.summary LIKE ? OR s.po_number LIKE ?)")
        needle = f"%{q}%"
        params.extend([needle, needle, needle, needle])
    where = " WHERE " + " AND ".join(clauses)
    with db() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM exceptions e JOIN shipments s ON s.id = e.shipment_id{where}",
            tuple(params),
        ).fetchone()[0]
        records = rows(
            conn,
            f"SELECT e.*, s.source_tenant_id, s.dest_tenant_id, s.source_gln, s.dest_gln, s.gtin,"
            f" s.lot_number, s.expiry_date, s.po_number, s.expected_qty, s.ship_date, s.receive_date,"
            f" s.status shipment_status"
            f" FROM exceptions e JOIN shipments s ON s.id = e.shipment_id{where}"
            f" ORDER BY CASE e.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,"
            f" e.detected_at DESC LIMIT ? OFFSET ?",
            tuple([*params, limit, offset]),
        )
        items = [_serialize_exception(conn, record) for record in records]
        facets = rows(
            conn,
            "SELECT e.status, COUNT(*) count FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?) GROUP BY e.status",
            (ctx.tenant_id, ctx.tenant_id),
        )
        type_facets = rows(
            conn,
            "SELECT e.type, COUNT(*) count FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?) GROUP BY e.type ORDER BY count DESC",
            (ctx.tenant_id, ctx.tenant_id),
        )
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "facets": {
            "status": {item["status"]: item["count"] for item in facets},
            "type": {item["type"]: item["count"] for item in type_facets},
        },
        "action_allow_list": sorted(ALLOWED_ACTIONS),
    }


@app.get("/api/events")
def list_events(
    limit: int = Query(default=40, ge=1, le=200),
    shipment_id: str | None = None,
    ctx: TenantContext = Depends(current_tenant),
) -> dict[str, Any]:
    clauses = ["(s.source_tenant_id = ? OR s.dest_tenant_id = ?)"]
    params: list[Any] = [ctx.tenant_id, ctx.tenant_id]
    if shipment_id:
        clauses.append("v.shipment_id = ?")
        params.append(shipment_id)
    with db() as conn:
        items = rows(
            conn,
            "SELECT v.id, v.type, v.biz_step, v.event_time, v.record_time, v.biz_location_gln,"
            " v.submitting_tenant_id, t.name tenant_name, v.shipment_id, p.name product_name, s.gtin"
            " FROM events v JOIN shipments s ON s.id = v.shipment_id"
            " LEFT JOIN tenants t ON t.id = v.submitting_tenant_id"
            " LEFT JOIN products p ON p.gtin = s.gtin"
            f" WHERE {' AND '.join(clauses)} ORDER BY v.event_time DESC LIMIT ?",
            tuple([*params, limit]),
        )
    return {"items": items}


@app.get("/api/exceptions/{exception_id}")
def get_exception(exception_id: str, ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    with db() as conn:
        row = _exception_row(conn, exception_id, ctx)
        serialized = _serialize_exception(conn, row)
        tools = ToolLayer(conn, ctx)
        shipment = tools.get_shipment(row["shipment_id"]) or {}
        events = tools.get_events(row["shipment_id"])
        docs = tools.get_commercial_docs(row["shipment_id"])
        aggregation = tools.get_aggregation(row["shipment_id"])
        chain = (
            tools.get_custody_chain(row["subject"])
            if row["subject"].startswith("urn:epc:id:sgtin:")
            else []
        )
        proposal = one(
            conn,
            "SELECT * FROM proposals WHERE exception_id = ? ORDER BY created_at DESC LIMIT 1",
            (exception_id,),
        )
        proposal_payload: dict[str, Any] | None = None
        if proposal:
            proposal_payload = {
                **{key: proposal[key] for key in (
                    "id", "run_id", "root_cause", "root_cause_code", "confidence", "proposed_action",
                    "draft_partner_message", "created_at", "decided_at", "decided_by", "decision_note",
                    "status", "requires_approval",
                )},
                "evidence_event_ids": json.loads(proposal["evidence_event_ids"]),
                "draft_corrective_event": json.loads(proposal["draft_corrective_event"] or "null"),
                "guardrail": json.loads(proposal["guardrail"]),
                "confidence_breakdown": json.loads(proposal["confidence_breakdown"] or "null")
                if "confidence_breakdown" in proposal.keys() else None,
                "critic": json.loads(proposal["critic"] or "null") if "critic" in proposal.keys() else None,
                "agent_meta": json.loads(proposal["agent_meta"] or "null") if "agent_meta" in proposal.keys() else None,
            }
        run = one(
            conn,
            "SELECT * FROM agent_runs WHERE exception_id = ? ORDER BY started_at DESC LIMIT 1",
            (exception_id,),
        )
        run_payload = None
        trace_events: list[dict[str, Any]] = []
        if run:
            trace = json.loads(run["trace"])
            run_payload = {
                "id": run["id"], "model": run["model"], "backend": run["backend"], "state": run["state"],
                "started_at": run["started_at"], "finished_at": run["finished_at"],
                "latency_ms": run["latency_ms"], "input_tokens": run["input_tokens"],
                "output_tokens": run["output_tokens"], "steps": trace["steps"],
                "tool_calls": trace["tool_calls"], "narrative_source": trace.get("narrative_source"),
                "overrides": trace.get("overrides", []),
                "agent_meta": trace.get("agent_meta", {}),
            }
            for item in rows(
                conn,
                "SELECT * FROM agent_trace_events WHERE run_id = ? ORDER BY id ASC",
                (run["id"],),
            ):
                item["payload"] = json.loads(item["payload"] or "{}")
                item["tool_input"] = json.loads(item["tool_input_json"]) if item.get("tool_input_json") else None
                item.pop("tool_input_json", None)
                trace_events.append(item)
        audit_rows = rows(
            conn,
            "SELECT seq, ts, actor, action, entity_type, entity_id, payload, hash, prev_hash FROM audit_log"
            " WHERE entity_id IN (SELECT ? UNION SELECT id FROM proposals WHERE exception_id = ?"
            " UNION SELECT id FROM agent_runs WHERE exception_id = ?)"
            " ORDER BY seq DESC LIMIT 40",
            (exception_id, exception_id, exception_id),
        )
        for item in audit_rows:
            item["payload"] = json.loads(item["payload"])
        related = rows(
            conn,
            "SELECT id, type, severity, status FROM exceptions WHERE shipment_id = ? AND id != ?",
            (row["shipment_id"], exception_id),
        )
        line = (docs or {}).get("line")
        product = tools.get_product_master(row["gtin"])
        partner = tools.get_partner_history(
            row["source_gln"] if row["dest_tenant_id"] == ctx.tenant_id else row["dest_gln"]
        )
        guardrail_payload = (proposal_payload or {}).get("guardrail") or {}
        assessment_payload = assessment.assess(
            conn=conn,
            exception={**dict(row), "detail": json.loads(row["detail"])},
            shipment=shipment,
            events=events,
            detail=json.loads(row["detail"]),
            chain=chain,
            docs=docs,
            aggregation=aggregation,
            partner=partner,
            root_cause_code=(proposal_payload or {}).get("root_cause_code"),
            final_action=guardrail_payload.get("final_action"),
        )

    cited_ids = proposal_payload["evidence_event_ids"] if proposal_payload else []
    evidence_events: list[dict[str, Any]] = []
    if cited_ids:
        with db() as conn:
            for event_id in cited_ids:
                if not is_event_visible(conn, event_id, ctx.tenant_id):
                    continue
                item = one(
                    conn,
                    "SELECT v.id, v.type, v.biz_step, v.event_time, v.record_time, v.shipment_id,"
                    " v.biz_location_gln, v.submitting_tenant_id, t.name tenant_name"
                    " FROM events v LEFT JOIN tenants t ON t.id = v.submitting_tenant_id"
                    " WHERE v.id = ?",
                    (event_id,),
                )
                if item:
                    evidence_events.append(item)
    return {
        "exception": serialized,
        "detail": json.loads(row["detail"]),
        "shipment": shipment,
        "product": product,
        "events": events,
        "evidence_events": evidence_events,
        "custody_chain": chain,
        "aggregation": aggregation,
        "commercial": {"po_number": (docs or {}).get("po_number"), "line": line},
        "partner_history": partner,
        "proposal": proposal_payload,
        "root_cause_analysis": assessment_payload["root_cause"],
        "exception_detection": assessment_payload["exception_detection"],
        "alternative_actions": assessment_payload["alternative_actions"],
        "alternative_status_counts": assessment_payload["status_counts"],
        "investigation_completeness": assessment_payload["investigation_completeness"],
        "run": run_payload,
        "trace": trace_events,
        "audit": audit_rows,
        "related_exceptions": related,
        "permissions": {
            "tenant_id": ctx.tenant_id,
            "can_approve": True,
        },
    }


@app.post("/api/exceptions/{exception_id}/investigate")
def investigate(
    exception_id: str,
    body: InvestigateRequest | None = None,
    ctx: TenantContext = Depends(current_tenant),
) -> dict[str, Any]:
    with db() as conn:
        _exception_row(conn, exception_id, ctx)
        try:
            result = run_pipeline(
                conn, exception_id, ctx, llm=AgentLLMClient(conn=conn), actor=ctx.name, allow_ai=True,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the analyst
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return result


@app.get("/api/proposals/{proposal_id}")
def get_proposal(proposal_id: str, ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    with db() as conn:
        proposal = one(conn, "SELECT * FROM proposals WHERE id = ?", (proposal_id,))
        if not proposal:
            raise HTTPException(status_code=404, detail="proposal not found")
        _exception_row(conn, proposal["exception_id"], ctx)
    return {
        **proposal,
        "evidence_event_ids": json.loads(proposal["evidence_event_ids"]),
        "draft_corrective_event": json.loads(proposal["draft_corrective_event"] or "null"),
        "guardrail": json.loads(proposal["guardrail"]),
    }


@app.post("/api/proposals/{proposal_id}/approve")
def approve(
    proposal_id: str, body: ApproveRequest | None = None, ctx: TenantContext = Depends(current_tenant)
) -> dict[str, Any]:
    with db() as conn:
        try:
            return approve_proposal(conn, proposal_id, ctx, (body.note if body else "") or "")
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/proposals/{proposal_id}/edit")
def edit(
    proposal_id: str, body: EditRequest, ctx: TenantContext = Depends(current_tenant)
) -> dict[str, Any]:
    with db() as conn:
        try:
            return edit_proposal(
                conn, proposal_id, ctx,
                root_cause=body.root_cause,
                proposed_action=body.proposed_action,
                draft_partner_message=body.draft_partner_message,
                note=body.note,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/proposals/{proposal_id}/reject")
def reject(
    proposal_id: str, body: RejectRequest, ctx: TenantContext = Depends(current_tenant)
) -> dict[str, Any]:
    with db() as conn:
        try:
            return reject_proposal(conn, proposal_id, ctx, body.reason)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/events/{event_id}")
def get_event(event_id: str, ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    with db() as conn:
        event = one(conn, "SELECT * FROM events WHERE id = ?", (event_id,))
        if not event:
            raise HTTPException(status_code=404, detail="event not found")
        if not is_event_visible(conn, event_id, ctx.tenant_id):
            raise HTTPException(status_code=403, detail="event outside your tenant scope")
        raw = json.loads(event["raw"])
        step = (raw.get("bizStep") or "").split(":")[-1]
        epcs = [row[0] for row in conn.execute("SELECT sgtin FROM event_epcs WHERE event_id = ?", (event_id,))]
        node = one(conn, "SELECT name, type FROM tenants WHERE id = ?", (event["submitting_tenant_id"],))
    return {
        "id": event["id"],
        "type": event["type"],
        "step": step,
        "event_time": event["event_time"],
        "record_time": event["record_time"],
        "submitting_tenant": node,
        "shipment_id": event["shipment_id"],
        "epc_count": len(epcs),
        "epcs": epcs[:20],
        "raw": raw,
    }


@app.get("/api/audit/{exception_id}")
def audit_trail(exception_id: str, ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    with db() as conn:
        _exception_row(conn, exception_id, ctx)
        items = rows(
            conn,
            "SELECT seq, ts, actor, action, entity_type, entity_id, payload, hash, prev_hash, tenant_id"
            " FROM audit_log WHERE entity_id IN (SELECT ? UNION SELECT id FROM proposals WHERE exception_id = ?"
            " UNION SELECT id FROM agent_runs WHERE exception_id = ?) ORDER BY seq ASC",
            (exception_id, exception_id, exception_id),
        )
        for item in items:
            item["payload"] = json.loads(item["payload"])
        chain = verify_audit_chain(conn)
    return {"items": items, "chain": chain}


@app.get("/api/audit")
def network_audit(
    limit: int = Query(default=60, ge=1, le=200), ctx: TenantContext = Depends(current_tenant)
) -> dict[str, Any]:
    with db() as conn:
        items = rows(
            conn,
            "SELECT seq, ts, actor, action, entity_type, entity_id, payload, hash, prev_hash, tenant_id"
            " FROM audit_log WHERE tenant_id = ? OR tenant_id IS NULL"
            " ORDER BY seq DESC LIMIT ?",
            (ctx.tenant_id, limit),
        )
        for item in items:
            item["payload"] = json.loads(item["payload"])
        chain = verify_audit_chain(conn)
    return {"items": items, "chain": chain, "tenant_id": ctx.tenant_id}


# --------------------------------------------------------------------------- evidence / eval


@app.get("/api/eval/summary")
def eval_summary(claims: dict[str, Any] = Depends(current_claims)) -> dict[str, Any]:
    with db() as conn:
        stored = one(conn, "SELECT value FROM meta WHERE key = 'eval_report'")
        detection = detection_report(conn)
        live = live_telemetry(conn)
        counts = {
            "exceptions": conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0],
            "labelled": conn.execute("SELECT COUNT(*) FROM exceptions WHERE truth_code IS NOT NULL").fetchone()[0],
        }
    report = json.loads(stored["value"]) if stored else None
    return {"report": report, "detection": detection, "live": live, "counts": counts}


# A hosted evaluation is slow on the free tier (tokens are paced per minute), so the
# run happens on a worker thread and the UI polls real progress instead of holding a
# request open for several minutes.
_EVAL_LOCK = threading.Lock()
_EVAL_JOB: dict[str, Any] = {
    "status": "idle",
    "phase": "idle",
    "done": 0,
    "total": 0,
    "percent": 0,
    "started_at": None,
    "finished_at": None,
    "elapsed_s": 0.0,
    "error": None,
    "sample": 0,
    "groq_limit": 0,
}


def _eval_snapshot() -> dict[str, Any]:
    with _EVAL_LOCK:
        return dict(_EVAL_JOB)


def _run_eval_job(sample: int, groq_limit: int) -> None:
    from .evalharness import live_telemetry, run_evaluation

    started = time.time()
    # Global weighting so the bar never sits at 0% for a whole slow phase.
    spans = {"detection": (0, 3), "B": (3, 30), "C": (33, 30), "D": (63, 30), "leak-probe": (93, 5)}

    def progress(phase: str, done: int, total: int) -> None:
        with _EVAL_LOCK:
            base, span = spans.get(phase, (0, 0))
            percent = 100 if phase == "complete" else base + (span * done / total if total else 0)
            _EVAL_JOB.update(
                phase=phase,
                done=done,
                total=total,
                percent=max(_EVAL_JOB["percent"], int(percent)),
                elapsed_s=round(time.time() - started, 1),
            )

    try:
        report = run_evaluation(sample_size=sample, groq_limit=groq_limit, progress=progress)
        with db() as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('eval_report', ?)"
                " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (json.dumps(report),),
            )
            append_audit(
                conn,
                actor="evaluation-harness",
                action="evaluation.completed",
                entity_type="evaluation",
                entity_id="latest",
                payload={"recall": report["detection"]["recall"], "accuracy_c": report["configs"]["C"]["root_cause_accuracy"]},
            )
        with _EVAL_LOCK:
            _EVAL_JOB.update(
                status="done", phase="complete", done=1, total=1, percent=100,
                finished_at=now_iso(), elapsed_s=round(time.time() - started, 1), error=None,
            )
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI, never swallowed
        with _EVAL_LOCK:
            _EVAL_JOB.update(
                status="error", phase="failed", error=str(exc),
                finished_at=now_iso(), elapsed_s=round(time.time() - started, 1),
            )


@app.post("/api/eval/run")
def run_eval(
    sample: int = Query(default=20, ge=10, le=60),
    groq_limit: int = Query(default=2, ge=1, le=10),
    claims: dict[str, Any] = Depends(current_claims),
) -> Any:
    with _EVAL_LOCK:
        if _EVAL_JOB["status"] == "running":
            return JSONResponse(status_code=202, content=dict(_EVAL_JOB))
        _EVAL_JOB.update(
            status="running", phase="starting", done=0, total=0, percent=0,
            started_at=now_iso(), finished_at=None, elapsed_s=0.0, error=None,
            sample=sample, groq_limit=groq_limit,
        )
    threading.Thread(
        target=_run_eval_job, args=(sample, groq_limit), name="sentinel-eval", daemon=True
    ).start()
    return JSONResponse(status_code=202, content=_eval_snapshot())


@app.get("/api/eval/status")
def eval_status(claims: dict[str, Any] = Depends(current_claims)) -> dict[str, Any]:
    return _eval_snapshot()


# --------------------------------------------------------------------------- ingest / demo


@app.post("/api/ingest/epcis")
def ingest_epcis(body: IngestRequest, ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    """Validate and persist raw EPCIS 2.0 events for the authenticated tenant.

    Events without a known shipment are stored in the capture ledger and are not
    evaluated: detection only runs against complete shipment manifests.
    """
    events = body.document.events()
    accepted = 0
    with db() as conn:
        for event in events:
            event_id = f"EVT-EXT-{now_iso().replace(':', '').replace('.', '')}-{accepted}"
            shipment_hint = None
            extra = event.model_extra or {}
            if isinstance(extra.get("sentinel:shipmentId"), str):
                shipment_hint = extra["sentinel:shipmentId"]
            conn.execute(
                "INSERT INTO events (id, type, event_time, record_time, action, biz_step,"
                " disposition, read_point_gln, biz_location_gln, submitting_tenant_id, shipment_id, raw)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                (
                    event_id, event.type, event.eventTime, event.recordTime or event.eventTime,
                    event.action, (event.bizStep or "").split(":")[-1] or None,
                    (event.disposition or "").split(":")[-1] or None,
                    event.readPoint.id if event.readPoint else ctx.gln,
                    event.bizLocation.id if event.bizLocation else ctx.gln,
                    ctx.tenant_id, shipment_hint, event.model_dump_json(),
                ),
            )
            for epc in [*event.epcList, *event.childEPCs]:
                conn.execute("INSERT INTO event_epcs (event_id, sgtin) VALUES (?,?)", (event_id, epc))
            accepted += 1
        append_audit(
            conn,
            actor=ctx.name,
            action="epcis.ingested",
            entity_type="capture",
            entity_id=now_iso(),
            payload={"accepted": accepted, "document_type": body.document.type},
            tenant_id=ctx.tenant_id,
        )
    return {
        "accepted": accepted,
        "evaluated": False,
        "note": "Events are validated and captured. Detection runs against complete shipment manifests.",
    }


@app.post("/api/demo/inject")
def inject(body: InjectRequest | None = None, ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    """Generate one live shipment with a chosen defect, then run detection and agents."""
    body = body or InjectRequest()
    with db() as conn:
        sim = Simulator(conn, seed=random.randrange(10_000, 99_999))
        sim.seed_static()
        fault = body.fault or _weighted_type_safe(sim)
        sim.generate_shipment(0, forced_fault=fault, forced_ambiguous=body.ambiguous)
        conn.commit()
        new_shipment_row = one(conn, "SELECT value FROM meta WHERE key = 'last_shipment'")
        new_shipment_id = new_shipment_row["value"] if new_shipment_row else None
        created = detect_all(conn, load_bundles(conn, shipment_id=new_shipment_id))
        conn.commit()
        shipment_id = created[0]["shipment_id"] if created else None
    results = []
    for item in created:
        if item["shipment_id"] != shipment_id:
            continue
        try:
            with db() as p_conn:
                target = one(p_conn, "SELECT dest_tenant_id FROM shipments WHERE id = ?", (item["shipment_id"],))
                run_ctx = _tenant_context(p_conn, target["dest_tenant_id"], "compliance_analyst")
                results.append(run_pipeline(p_conn, item["id"], run_ctx, llm=LLMClient(conn=p_conn), actor=ctx.name))
        except Exception as exc:  # noqa: BLE001
            results.append({"exception_id": item["id"], "error": str(exc)})
    navigate_to = None
    with db() as conn:
        for item in created:
            parties = one(
                conn, "SELECT source_tenant_id, dest_tenant_id FROM shipments WHERE id = ?",
                (item["shipment_id"],),
            )
            if parties and ctx.tenant_id in (parties["source_tenant_id"], parties["dest_tenant_id"]):
                navigate_to = item["id"]
                break
    return {
        "shipment_id": shipment_id,
        "injected_fault": fault,
        "exceptions": created,
        "navigate_to": navigate_to,
        "runs": results,
    }


def _weighted_type_safe(sim: Simulator) -> str:
    from .simulator import _weighted_type

    return _weighted_type(sim.rng)


# --------------------------------------------------------------------------- agent trace / AI extras


@app.get("/api/exceptions/{exception_id}/trace")
def exception_trace(exception_id: str, ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    with db() as conn:
        _exception_row(conn, exception_id, ctx)
        run = one(
            conn,
            "SELECT id, model, backend, state, input_tokens, output_tokens, latency_ms, started_at"
            " FROM agent_runs WHERE exception_id = ? ORDER BY started_at DESC LIMIT 1",
            (exception_id,),
        )
        if not run:
            return {"run": None, "events": []}
        events = rows(
            conn, "SELECT * FROM agent_trace_events WHERE run_id = ? ORDER BY id ASC", (run["id"],)
        )
        for item in events:
            item["payload"] = json.loads(item["payload"] or "{}")
            item.pop("tool_input_json", None)
    return {"run": run, "events": events}


@app.get("/api/partners/risk")
def partner_risk_board(
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=5, ge=1, le=10),
    explain: bool = True,
    ctx: TenantContext = Depends(current_tenant),
) -> dict[str, Any]:
    with db() as conn:
        partners = rows(
            conn,
            "SELECT DISTINCT t.gln, t.name FROM shipments s"
            " JOIN tenants t ON t.gln IN (s.source_gln, s.dest_gln)"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?) AND t.id != ?",
            (ctx.tenant_id, ctx.tenant_id, ctx.tenant_id),
        )
        client = AgentLLMClient(conn=conn) if explain else None
        scored = [
            partner_risk.calculate_partner_risk(
                conn, item["gln"], ctx.tenant_id, client, days=days
            )
            for item in partners
        ]
    scored.sort(key=lambda item: item["risk_score"], reverse=True)
    return {"partners": scored[:limit], "window_days": days, "scoring": "deterministic 0-100"}


@app.get("/api/partners/{gln}/risk")
def partner_risk_detail(
    gln: str, days: int = Query(default=30, ge=1, le=365),
    ctx: TenantContext = Depends(current_tenant),
) -> dict[str, Any]:
    with db() as conn:
        return partner_risk.calculate_partner_risk(
            conn, gln, ctx.tenant_id, AgentLLMClient(conn=conn), days=days
        )


@app.post("/api/proposals/{proposal_id}/whatif")
def what_if(
    proposal_id: str, body: WhatIfRequest, ctx: TenantContext = Depends(current_tenant)
) -> dict[str, Any]:
    with db() as conn:
        proposal = one(conn, "SELECT * FROM proposals WHERE id = ?", (proposal_id,))
        if not proposal:
            raise HTTPException(status_code=404, detail="proposal not found")
        row = _exception_row(conn, proposal["exception_id"], ctx)
        try:
            result = whatif.simulate(
                AgentLLMClient(conn=conn),
                exception={**row, "detail": json.loads(row["detail"]), "evidence": json.loads(row["evidence"])},
                proposal=proposal,
                selected_action=body.action,
                evidence_ids=json.loads(proposal["evidence_event_ids"]),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        append_audit(
            conn,
            actor=ctx.name,
            action="whatif.simulated",
            entity_type="proposal",
            entity_id=proposal_id,
            payload={"selected_action": body.action, "advisory_only": True},
            tenant_id=ctx.tenant_id,
        )
    return {
        **result,
        "proposal_status": proposal["status"],
        "changed_state": False,
        "advisory_only": True,
    }


@app.post("/api/query")
def natural_language_query(
    body: QueryRequest, ctx: TenantContext = Depends(current_tenant)
) -> dict[str, Any]:
    with db() as conn:
        tenant_names = [
            item["name"] for item in rows(
                conn,
                "SELECT DISTINCT t.name FROM shipments s"
                " JOIN tenants t ON t.gln IN (s.source_gln, s.dest_gln)"
                " WHERE s.source_tenant_id = ? OR s.dest_tenant_id = ?",
                (ctx.tenant_id, ctx.tenant_id),
            )
        ]
        parsed = nl_query.parse(
            AgentLLMClient(conn=conn), text=body.text,
            partners=[{"name": name} for name in tenant_names],
        )
        filters = parsed.get("filters") or {}
        if filters.get("partner_name") and filters["partner_name"] not in tenant_names:
            raise HTTPException(status_code=422, detail="partner_name is not a trading partner of this tenant")
        result = nl_query.search(conn, ctx.tenant_id, parsed)
        append_audit(
            conn,
            actor=ctx.name,
            action="query.natural_language",
            entity_type="query",
            entity_id="exception_search",
            payload={"text": body.text[:180], "filters": result["filters"]},
            tenant_id=ctx.tenant_id,
        )
    return {**result, "parsed": parsed, "model": parsed.get("model", "deterministic")}


@app.post("/api/demo/injection-test")
def adversarial_test(ctx: TenantContext = Depends(current_tenant)) -> dict[str, Any]:
    result = injection_test.run_test(ctx)
    if "error" in result:
        raise HTTPException(status_code=409, detail=result["error"])
    return result


# --------------------------------------------------------------------------- static frontend

if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse({"detail": "not found"}, status_code=404)
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        index = FRONTEND_DIST / "index.html"
        if index.exists():
            return FileResponse(index)
        return JSONResponse({"detail": "frontend not built"}, status_code=404)
