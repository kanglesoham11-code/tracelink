"""Partner SLA risk score.

Deterministic metrics first, optional Groq sentence second. The score is built
only from shipments where the caller is a party and the partner's GLN appears,
so one tenant's history cannot be inferred from another's.

    volume       0–30   incidents in the window
    repeats      0–25   the most frequent exception type
    suspect      0–25   E5/E8 cases
    late data    0–10   E6 transmission defects
    resolution   0–10   mean time to a human decision
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from ..db import one, rows
from ..rules import TYPE_LABEL
from . import llm_client

SYSTEM = (
    "You are Sentinel's partner risk analyst. Given deterministic metrics for a trading partner, "
    "write two short sentences explaining the pattern. Do not invent numbers or claim facts not in "
    "the metrics. Return the required JSON only."
)


def _reference(conn) -> datetime:
    latest = one(conn, "SELECT MAX(detected_at) ts FROM exceptions")
    raw = (latest or {}).get("ts")
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _explain(client: llm_client.LLMClient | None, payload: dict[str, Any]) -> dict[str, Any]:
    fallback = {
        "ai_summary": (
            f"{payload['partner_name']} has {payload['metrics']['total_exceptions']} exceptions in the "
            f"window, most often {', '.join(payload['top_issue_types']) or 'none'}"
            + (" including suspect product." if payload["metrics"]["suspect_cases"] else ".")
        ),
        "model": "deterministic",
    }
    if client is None or not client.available:
        return fallback
    try:
        result = client.complete_json(
            model=client.models()["fast"],
            messages=[{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": json.dumps(payload, default=str)}],
            schema_name="partner_risk_summary",
            json_schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["summary"],
                "properties": {"summary": {"type": "string"}},
            },
            max_tokens=160,
            cache_key=f"risk:{hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:24]}",
        )
        return {"ai_summary": str(dict(result).get("summary", ""))[:400], "model": result.meta.model}
    except llm_client.LLMError:
        return fallback


def calculate_partner_risk(
    conn,
    gln: str,
    tenant_id: str,
    client: llm_client.LLMClient | None = None,
    *,
    days: int = 30,
) -> dict[str, Any]:
    partner = one(conn, "SELECT id, name, gln, type FROM tenants WHERE gln = ?", (gln,))
    since = (_reference(conn) - timedelta(days=days)).isoformat().replace("+00:00", "Z")
    scope = (
        "FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
        " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?)"
        " AND (s.source_gln = ? OR s.dest_gln = ?) AND e.detected_at >= ?"
    )
    params = (tenant_id, tenant_id, gln, gln, since)
    totals = one(
        conn,
        "SELECT COUNT(*) total,"
        " SUM(CASE WHEN e.suspect THEN 1 ELSE 0 END) suspect,"
        " SUM(CASE WHEN e.type = 'E6' THEN 1 ELSE 0 END) late,"
        f" SUM(CASE WHEN e.status = 'resolved' THEN 1 ELSE 0 END) resolved {scope}",
        params,
    ) or {}
    by_type = rows(conn, f"SELECT e.type, COUNT(*) count {scope} GROUP BY e.type ORDER BY count DESC", params)
    decision = one(
        conn,
        "SELECT AVG(EXTRACT(EPOCH FROM (e.updated_at - e.detected_at)) / 3600.0) hours"
        f" {scope} AND e.status IN ('resolved','closed')",
        params,
    ) or {}
    total = int(totals.get("total") or 0)
    suspect = int(totals.get("suspect") or 0)
    late = int(totals.get("late") or 0)
    repeat = int(by_type[0]["count"]) if by_type else 0
    resolution_hours = round(float(decision.get("hours") or 0), 1)

    score = min(30, total * 2) + min(25, repeat * 6) + min(25, suspect * 12) + min(10, late * 4)
    score += min(10, int(resolution_hours / 24 * 5))
    score = int(max(0, min(100, score)))
    level = "high" if score >= 60 else "medium" if score >= 30 else "low"
    top = [item["type"] for item in by_type[:3]]
    payload = {
        "partner_name": (partner or {}).get("name") or gln,
        "metrics": {
            "total_exceptions": total, "repeated_type_count": repeat,
            "suspect_cases": suspect, "late_data_cases": late,
            "avg_resolution_hours": resolution_hours, "window_days": days,
        },
        "top_issue_types": top,
    }
    explanation = _explain(client, payload)
    return {
        "partner_gln": gln,
        "partner_name": (partner or {}).get("name") or gln,
        "partner_type": (partner or {}).get("type"),
        "risk_score": score,
        "risk_level": level,
        "top_issue_types": top,
        "top_issue_labels": [TYPE_LABEL.get(code, code) for code in top],
        "metrics": {**payload["metrics"], "window_days": days},
        "ai_summary": explanation["ai_summary"],
        "summary_source": explanation["model"],
        "breakdown": {
            "volume": min(30, total * 2), "repeats": min(25, repeat * 6),
            "suspect": min(25, suspect * 12), "late_data": min(10, late * 4),
            "resolution": min(10, int(resolution_hours / 24 * 5)),
        },
        "scoring": "deterministic (0–100)",
    }
