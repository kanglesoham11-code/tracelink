"""Natural-language exception search.

Groq converts the question into a fixed filter schema. The backend then builds a
parameterised SQL query from those fields — the model never produces SQL, and
anything outside the schema is rejected. Without a model, a small deterministic
parser still handles the demo phrasings.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ..db import rows
from ..rules import TYPE_LABEL
from . import llm_client, schemas

SYSTEM = (
    "You convert an analyst's question into a strict exception-search filter. Allowed exception "
    "types are E1..E10 (E1=uncommissioned serial, E2=lot mismatch, E3=expiry mismatch, "
    "E4=aggregation mismatch, E5=duplicate serial, E6=missing/late shipping event, "
    "E7=missing receiving event, E8=decommissioned serial shipped, E9=wrong ship-to GLN, "
    "E10=quantity variance; use [\"E5\",\"E8\"] for general suspect queries, or [] for all types). "
    "For partner_name, use empty string \"\" unless a specific partner from known_partners is "
    "explicitly named in the question — never guess a partner and never output 'all', 'any', 'none', or 'N/A'. "
    "Only the JSON schema fields exist. Never invent filters, never write SQL, "
    "never mention other tenants. Return the required JSON only."
)

NAME_TO_TYPE = {meta.lower(): code for code, meta in TYPE_LABEL.items()}
STATUS_VALUES = {"any", "open", "awaiting_approval", "needs_human", "resolved", "closed"}


def deterministic(text: str, partners: list[dict[str, Any]]) -> dict[str, Any]:
    lowered = text.lower()
    types = sorted({code for code in NAME_TO_TYPE.values() if code.lower() in lowered})
    for name, code in NAME_TO_TYPE.items():
        if name in lowered and code not in types:
            types.append(code)
    if "duplicate" in lowered and "E5" not in types:
        types.append("E5")
    if ("missing receiving" in lowered or "no receiving" in lowered) and "E7" not in types:
        types.append("E7")
    if ("missing shipping" in lowered or "no shipping" in lowered) and "E6" not in types:
        types.append("E6")
    if "suspect" in lowered:
        for code in ("E5", "E8"):
            if code not in types:
                types.append(code)
    days = 7
    match = re.search(r"last\s+(\d{1,3})\s+days?", lowered)
    if match:
        days = max(1, min(365, int(match.group(1))))
    partner = ""
    for item in partners:
        if item["name"].lower() in lowered:
            partner = item["name"]
            break
    status = "any"
    for value in STATUS_VALUES - {"any"}:
        if value.replace("_", " ") in lowered:
            status = value
    return {
        "query_type": "exception_search",
        "filters": {
            "exception_types": types, "partner_name": partner,
            "date_range_days": days, "status": status,
        },
        "explanation": "Parsed locally from keywords (no model configured).",
    }


def _normalize_partner(partner_name: str, partners: list[dict[str, Any]]) -> str:
    cleaned = (partner_name or "").strip()
    if cleaned.lower() in ("", "any", "all", "none", "n/a", "na", "null", "unknown"):
        return ""
    by_lower = {item["name"].lower(): item["name"] for item in partners if item.get("name")}
    return by_lower.get(cleaned.lower(), cleaned)


def parse(
    client: llm_client.LLMClient | None,
    *,
    text: str,
    partners: list[dict[str, Any]],
) -> dict[str, Any]:
    fallback = deterministic(text, partners)
    if client is None or not client.available:
        return {**fallback, "model": "deterministic"}
    try:
        key_digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]
        result = client.complete_json(
            model=client.models()["fast"],
            messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps({
                    "question": text,
                    "known_partners": [item["name"] for item in partners],
                    "exception_types": {code: TYPE_LABEL[code] for code in TYPE_LABEL},
                })},
            ],
            schema_name="query_output",
            json_schema=schemas.json_schema(schemas.QueryOutput, "query_output")["schema"],
            max_tokens=350,
            cache_key=f"query:v2:{key_digest}",
        )
        validated = schemas.validate(schemas.QueryOutput, dict(result)).model_dump()
        validated["filters"]["partner_name"] = _normalize_partner(
            validated["filters"].get("partner_name", ""), partners
        )
        return {
            **validated,
            "model": result.meta.model,
        }
    except (llm_client.LLMError, schemas.SchemaRejected) as exc:
        return {**fallback, "model": "deterministic", "degraded": str(exc)}


def search(conn, tenant_id: str, parsed: dict[str, Any]) -> dict[str, Any]:
    filters = parsed.get("filters") or {}
    types = [code for code in filters.get("exception_types", []) if code in TYPE_LABEL]
    clauses = ["(s.source_tenant_id = ? OR s.dest_tenant_id = ?)"]
    params: list[Any] = [tenant_id, tenant_id]

    if types:
        clauses.append(f"e.type IN ({','.join('?' for _ in types)})")
        params.extend(types)
    partner_name = (filters.get("partner_name") or "").strip()
    if partner_name:
        clauses.append(
            "(s.source_gln IN (SELECT gln FROM tenants WHERE lower(name) = lower(?))"
            " OR s.dest_gln IN (SELECT gln FROM tenants WHERE lower(name) = lower(?)))"
        )
        params.extend([partner_name, partner_name])
    days = int(filters.get("date_range_days") or 30)
    clauses.append("e.detected_at >= NOW() - (?::int * INTERVAL '1 day')")
    params.append(max(1, min(365, days)))
    status = filters.get("status") or "any"
    if status != "any":
        clauses.append("e.status = ?")
        params.append(status)

    where = " WHERE " + " AND ".join(clauses)
    items = rows(
        conn,
        "SELECT e.id, e.type, e.severity, e.status, e.suspect, e.summary, e.detected_at,"
        " s.po_number, s.id shipment_id, src.name source_name, dst.name dest_name"
        " FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
        " JOIN tenants src ON src.id = s.source_tenant_id"
        " JOIN tenants dst ON dst.id = s.dest_tenant_id"
        f"{where} ORDER BY e.detected_at DESC LIMIT 50",
        tuple(params),
    )
    return {
        "items": items,
        "total": len(items),
        "filters": {
            "exception_types": types,
            "partner_name": partner_name,
            "date_range_days": days,
            "status": status,
        },
        "sql_generated_by_model": False,
    }
