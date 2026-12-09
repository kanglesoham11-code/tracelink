"""Custody chain assembly for a serialized unit.

Events are the edges of the custody graph; the chain is a time-ordered projection
of one SGTIN's EPCIS history. Tenant visibility is applied at the tool boundary,
not here, so this module stays a pure read model.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

STEP_ORDER = [
    "commissioning",
    "packing",
    "unpacking",
    "shipping",
    "receiving",
    "decommissioning",
]


def _step_of(event: dict[str, Any]) -> str:
    raw = json.loads(event["raw"])
    biz_step = (raw.get("bizStep") or "").split(":")[-1]
    return biz_step


def custody_chain(conn: sqlite3.Connection, sgtin: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT v.* FROM events v JOIN event_epcs e ON e.event_id = v.id"
        " WHERE e.sgtin = ? ORDER BY v.event_time ASC, v.id ASC",
        (sgtin,),
    ).fetchall()
    chain: list[dict[str, Any]] = []
    for row in rows:
        event = dict(row)
        raw = json.loads(event["raw"])
        step = _step_of(event)
        chain.append({
            "event_id": event["id"],
            "type": event["type"],
            "biz_step": step,
            "event_time": event["event_time"],
            "record_time": event["record_time"],
            "tenant_id": event["submitting_tenant_id"],
            "location": event["biz_location_gln"],
            "disposition": (raw.get("disposition") or "").split(":")[-1] or None,
            "action": raw.get("action"),
            "parent_id": raw.get("parentID"),
            "destination": (raw.get("destinationList") or [{}])[0].get("id") if raw.get("destinationList") else None,
        })
    return chain


def container_tree(conn: sqlite3.Connection, shipment_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT parent_sscc, child_epc, stage FROM aggregations WHERE shipment_id = ?"
        " ORDER BY parent_sscc, child_epc",
        (shipment_id,),
    ).fetchall()
    cases: dict[str, dict[str, Any]] = {}
    for row in rows:
        case = cases.setdefault(
            row["parent_sscc"],
            {"sscc": row["parent_sscc"], "packing": [], "receiving": []},
        )
        case[row["stage"]].append(row["child_epc"])
    return list(cases.values())


def serial_events(conn: sqlite3.Connection, sgtin: str) -> list[dict[str, Any]]:
    return custody_chain(conn, sgtin)
