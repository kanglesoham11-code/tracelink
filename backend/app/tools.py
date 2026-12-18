"""Tenant-scoped tools. The only way an agent can read Sentinel's data.

Rules that hold regardless of what a model says:

* the caller's tenant comes from the authenticated session, never from text;
* manufacturer-private steps (commissioning, packing, decommissioning) are only
  visible to the tenant that submitted them;
* logistics steps are visible to the two parties of the shipment;
* every read is logged for the audit trail.

The agents have no SQL access and no network access. This module is the whole
boundary.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .custody import container_tree, custody_chain
from .db import append_audit

PRIVATE_STEPS = {"commissioning", "packing", "unpacking", "decommissioning"}


def is_event_visible(conn: PgConnection, event_id: str, tenant_id: str) -> bool:
    """Canonical visibility rule for one EPCIS event, used by tools and the guardrail."""
    row = conn.execute(
        "SELECT v.submitting_tenant_id, v.biz_step, v.shipment_id, s.source_tenant_id, s.dest_tenant_id"
        " FROM events v LEFT JOIN shipments s ON s.id = v.shipment_id WHERE v.id = ?",
        (event_id,),
    ).fetchone()
    if not row:
        return False
    submitting, biz_step, shipment_id, source, dest = row[0], row[1], row[2], row[3], row[4]
    if shipment_id is None:
        # Serial-level history (commissioning) belongs to the tenant that wrote it.
        return submitting == tenant_id
    if biz_step in PRIVATE_STEPS and submitting != tenant_id:
        return False
    return tenant_id in (source, dest)


@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    name: str
    role: str
    gln: str
    tenant_type: str


@dataclass
class ToolCall:
    tool: str
    arguments: dict[str, Any]
    result_summary: str
    event_ids: list[str] = field(default_factory=list)
    denied: bool = False


class ToolLayer:
    """Typed, tenant-scoped data access for one agent run."""

    def __init__(self, conn: PgConnection, ctx: TenantContext) -> None:
        self.conn = conn
        self.ctx = ctx
        self.calls: list[ToolCall] = []
        self._event_cache: dict[str, list[dict[str, Any]]] = {}

    # ------------------------------------------------------------------ internals
    def _log(self, call: ToolCall) -> None:
        self.calls.append(call)
        append_audit(
            self.conn,
            actor=f"agent-tool:{self.ctx.tenant_id}",
            action="tool.call",
            entity_type="tool",
            entity_id=call.tool,
            payload={
                "arguments": call.arguments,
                "denied": call.denied,
                "event_ids": call.event_ids[:40],
            },
            tenant_id=self.ctx.tenant_id,
        )

    def _shipment(self, shipment_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM shipments WHERE id = ?", (shipment_id,)).fetchone()
        if not row:
            return None
        shipment = dict(row)
        if self.ctx.tenant_id not in (shipment["source_tenant_id"], shipment["dest_tenant_id"]):
            return None
        return shipment

    def _visible_events(self, shipment_id: str) -> list[dict[str, Any]]:
        if shipment_id in self._event_cache:
            return self._event_cache[shipment_id]
        shipment = self._shipment(shipment_id)
        if shipment is None:
            return []
        events: list[dict[str, Any]] = []
        for row in self.conn.execute(
            "SELECT * FROM events WHERE shipment_id = ? ORDER BY event_time ASC", (shipment_id,)
        ):
            event = dict(row)
            raw = json.loads(event["raw"])
            step = (raw.get("bizStep") or "").split(":")[-1]
            if step in PRIVATE_STEPS and event["submitting_tenant_id"] != self.ctx.tenant_id:
                continue
            events.append({**event, "step": step})
        self._event_cache[shipment_id] = events
        return events

    # ------------------------------------------------------------------ read tools
    def get_exception(self, exception_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM exceptions WHERE id = ?", (exception_id,)).fetchone()
        if not row:
            self._log(ToolCall("get_exception", {"exception_id": exception_id}, "not found", denied=True))
            return None
        exception = dict(row)
        if self._shipment(exception["shipment_id"]) is None:
            self._log(ToolCall("get_exception", {"exception_id": exception_id}, "denied", denied=True))
            return None
        result = {
            **exception,
            "detail": json.loads(exception["detail"]),
            "evidence": json.loads(exception["evidence"]),
        }
        allowed = {event["id"] for event in self._visible_events(exception["shipment_id"])}
        result["detail_evidence"] = [eid for eid in result["evidence"] if eid in allowed]
        self._log(
            ToolCall("get_exception", {"exception_id": exception_id}, f"returned {exception['type']}",
                     result["detail_evidence"])
        )
        return result

    def get_shipment(self, shipment_id: str) -> dict[str, Any] | None:
        shipment = self._shipment(shipment_id)
        if shipment is None:
            self._log(ToolCall("get_shipment", {"shipment_id": shipment_id}, "denied", denied=True))
            return None
        product = self.conn.execute("SELECT * FROM products WHERE gtin = ?", (shipment["gtin"],)).fetchone()
        source = self.conn.execute("SELECT name, gln, type FROM tenants WHERE id = ?", (shipment["source_tenant_id"],)).fetchone()
        dest = self.conn.execute("SELECT name, gln, type FROM tenants WHERE id = ?", (shipment["dest_tenant_id"],)).fetchone()
        result = {
            **shipment,
            "product": dict(product) if product else None,
            "source": dict(source) if source else None,
            "destination": dict(dest) if dest else None,
        }
        self._log(ToolCall("get_shipment", {"shipment_id": shipment_id}, "returned shipment"))
        return result

    def get_events(self, shipment_id: str) -> list[dict[str, Any]]:
        events = self._visible_events(shipment_id)
        self._log(
            ToolCall("get_events", {"shipment_id": shipment_id}, f"returned {len(events)} events",
                     [event["id"] for event in events])
        )
        return [
            {
                "id": event["id"],
                "type": event["type"],
                "step": event["step"],
                "event_time": event["event_time"],
                "record_time": event["record_time"],
                "tenant_id": event["submitting_tenant_id"],
                "location": event["biz_location_gln"],
                "disposition": event["disposition"],
            }
            for event in events
        ]

    def get_custody_chain(self, sgtin: str) -> list[dict[str, Any]]:
        chain = custody_chain(self.conn, sgtin)
        allowed = [
            hop for hop in chain
            if is_event_visible(self.conn, hop["event_id"], self.ctx.tenant_id)
        ]
        self._log(
            ToolCall("get_custody_chain", {"sgtin": sgtin}, f"returned {len(allowed)} hops",
                     [hop["event_id"] for hop in allowed])
        )
        return allowed

    def get_aggregation(self, shipment_id: str) -> list[dict[str, Any]]:
        if self._shipment(shipment_id) is None:
            self._log(ToolCall("get_aggregation", {"shipment_id": shipment_id}, "denied", denied=True))
            return []
        tree = container_tree(self.conn, shipment_id)
        self._log(ToolCall("get_aggregation", {"shipment_id": shipment_id}, f"returned {len(tree)} cases"))
        return tree

    def get_events_for_sgtin(self, sgtin: str) -> list[dict[str, Any]]:
        """Every visible event that touches one serial, in time order."""
        events: list[dict[str, Any]] = []
        for row in self.conn.execute(
            "SELECT v.* FROM events v JOIN event_epcs e ON e.event_id = v.id"
            " WHERE e.sgtin = ? ORDER BY v.event_time ASC",
            (sgtin,),
        ):
            event = dict(row)
            if not is_event_visible(self.conn, event["id"], self.ctx.tenant_id):
                continue
            events.append({
                "id": event["id"], "type": event["type"],
                "step": (event["biz_step"] or "").split(":")[-1],
                "event_time": event["event_time"], "record_time": event["record_time"],
                "shipment_id": event["shipment_id"],
                "location": event["biz_location_gln"],
            })
        self._log(
            ToolCall("get_events_for_sgtin", {"sgtin": sgtin}, f"returned {len(events)} events",
                     [event["id"] for event in events])
        )
        return events

    def get_related_exceptions(self, shipment_id: str) -> list[dict[str, Any]]:
        if self._shipment(shipment_id) is None:
            self._log(ToolCall("get_related_exceptions", {"shipment_id": shipment_id}, "denied", denied=True))
            return []
        items = [
            dict(row) for row in self.conn.execute(
                "SELECT id, type, severity, status, summary FROM exceptions WHERE shipment_id = ?",
                (shipment_id,),
            )
        ]
        self._log(
            ToolCall("get_related_exceptions", {"shipment_id": shipment_id},
                     f"returned {len(items)} related exceptions")
        )
        return items

    def get_product_master(self, gtin: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM products WHERE gtin = ?", (gtin,)).fetchone()
        self._log(ToolCall("get_product_master", {"gtin": gtin}, "returned" if row else "not found"))
        return dict(row) if row else None

    def get_commercial_docs(self, shipment_id: str) -> dict[str, Any] | None:
        if self._shipment(shipment_id) is None:
            self._log(ToolCall("get_commercial_docs", {"shipment_id": shipment_id}, "denied", denied=True))
            return None
        line = self.conn.execute(
            "SELECT * FROM transaction_lines WHERE shipment_id = ?", (shipment_id,)
        ).fetchone()
        shipment = self._shipment(shipment_id)
        self._log(ToolCall("get_commercial_docs", {"shipment_id": shipment_id}, "returned ASN line"))
        return {
            "po_number": shipment["po_number"] if shipment else None,
            "line": dict(line) if line else None,
        }

    def get_partner_history(self, gln: str) -> dict[str, Any]:
        partners = {
            row["gln"]: dict(row)
            for row in self.conn.execute("SELECT id, name, gln, type FROM tenants")
        }
        if gln not in partners:
            self._log(ToolCall("get_partner_history", {"gln": gln}, "not found", denied=True))
            return {"partner": None, "exceptions": 0, "by_type": {}}
        # Only the caller's own shipment history is exposed, per §4.3.
        rows = self.conn.execute(
            "SELECT e.type, COUNT(*) c FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
            " WHERE (s.source_tenant_id = ? OR s.dest_tenant_id = ?)"
            " AND (s.source_gln = ? OR s.dest_gln = ?)"
            " GROUP BY e.type ORDER BY c DESC",
            (self.ctx.tenant_id, self.ctx.tenant_id, gln, gln),
        ).fetchall()
        by_type = {row["type"]: row["c"] for row in rows}
        total = sum(by_type.values())
        self._log(ToolCall("get_partner_history", {"gln": gln}, f"{total} prior exceptions"))
        return {"partner": partners[gln], "exceptions": total, "by_type": by_type}

    def draft_corrective_event(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Build a draft EPCIS correction. Never persisted; approval is a separate act."""
        draft = {
            "@context": ["https://ref.gs1.org/standards/epcis/2.0.0/epcis-context.jsonld"],
            "type": spec.get("type", "ObjectEvent"),
            "eventTime": spec.get("eventTime"),
            "recordTime": spec.get("recordTime"),
            "eventTimeZoneOffset": "+00:00",
            "bizStep": spec.get("bizStep", "urn:epcglobal:cbv:bizstep:receiving"),
            "disposition": spec.get("disposition", "urn:epcglobal:cbv:disp:in_progress"),
            "action": spec.get("action", "OBSERVE"),
            "epcList": spec.get("epcList", []),
            "readPoint": {"id": spec.get("readPoint")},
            "bizLocation": {"id": spec.get("bizLocation")},
            "sentinel:draft": True,
            "sentinel:note": spec.get("note", "Corrective event draft generated by Sentinel; not committed."),
        }
        self._log(ToolCall("draft_corrective_event", {"shipment_id": spec.get("shipmentId")}, "draft only"))
        return draft

    # ------------------------------------------------------------------ ledger
    def manifest(self) -> list[dict[str, Any]]:
        return [
            {
                "tool": call.tool,
                "arguments": call.arguments,
                "result": call.result_summary,
                "event_ids": call.event_ids,
                "denied": call.denied,
            }
            for call in self.calls
        ]

    def visible_event_ids(self, shipment_id: str) -> set[str]:
        return {event["id"] for event in self._visible_events(shipment_id)}
