"""Deterministic detection: rules E1–E10, no model, no network.

Detection has to be exhaustive and cheap, so it is plain Python over indexed
rows. Each rule answers one question about one shipment. Anything the rules
cannot decide is left to the agents; nothing here guesses.

Idempotency: exceptions are unique on (type, shipment_id, subject), so replaying
ingestion or re-running detection never duplicates an alert.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from .db import append_audit, now_iso, rows

TYPE_META: dict[str, dict[str, Any]] = {
    "E1": {"name": "Serial not commissioned", "severity": "high", "suspect": False},
    "E2": {"name": "Lot mismatch", "severity": "medium", "suspect": False},
    "E3": {"name": "Expiry mismatch", "severity": "low", "suspect": False},
    "E4": {"name": "Aggregation mismatch", "severity": "medium", "suspect": False},
    "E5": {"name": "Duplicate serial", "severity": "critical", "suspect": True},
    "E6": {"name": "Product without data", "severity": "medium", "suspect": False},
    "E7": {"name": "Data without product", "severity": "high", "suspect": False},
    "E8": {"name": "Decommissioned serial shipped", "severity": "critical", "suspect": True},
    "E9": {"name": "Wrong ship-to GLN", "severity": "medium", "suspect": False},
    "E10": {"name": "Quantity variance", "severity": "medium", "suspect": False},
}

TYPE_LABEL = {code: meta["name"] for code, meta in TYPE_META.items()}


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


class ShipmentBundle:
    """All rows needed to evaluate one shipment, loaded in bulk by load_bundles."""

    __slots__ = (
        "shipment", "events", "aggregations", "txn", "serials",
        "packing_children", "receiving_children",
    )

    def __init__(self, shipment: dict[str, Any], serials: dict[str, dict[str, Any]]) -> None:
        self.shipment = shipment
        self.events: list[dict[str, Any]] = []
        self.aggregations: list[dict[str, Any]] = []
        self.txn: dict[str, Any] | None = None
        self.serials = serials
        self.packing_children: dict[str, set[str]] = defaultdict(set)
        self.receiving_children: dict[str, set[str]] = defaultdict(set)

    def by_step(self, *steps: str) -> list[dict[str, Any]]:
        return [event for event in self.events if event["biz_step"] in steps]

    @property
    def shipping(self) -> list[dict[str, Any]]:
        return [
            event for event in self.by_step("shipping") if event["type"] == "ObjectEvent"
        ]

    @property
    def receiving(self) -> list[dict[str, Any]]:
        return [
            event for event in self.by_step("receiving") if event["type"] == "ObjectEvent"
        ]

    def evidence(self, *lead: dict[str, Any] | None) -> list[str]:
        ordered: list[str] = []
        for event in lead:
            if event and event["id"] not in ordered:
                ordered.append(event["id"])
        for event in self.events:
            if event["id"] not in ordered:
                ordered.append(event["id"])
        return ordered[:24]


def load_bundles(conn: PgConnection, shipment_id: str | None = None) -> dict[str, ShipmentBundle]:
    serials = {
        row["sgtin"]: row
        for row in rows(
            conn,
            "SELECT DISTINCT s.* FROM serials s JOIN event_epcs e ON e.sgtin = s.sgtin",
        )
    }
    if shipment_id:
        shipment_rows = rows(conn, "SELECT * FROM shipments WHERE id = ?", (shipment_id,))
        event_rows = rows(conn, "SELECT * FROM events WHERE shipment_id = ? ORDER BY event_time ASC", (shipment_id,))
        agg_rows = rows(conn, "SELECT * FROM aggregations WHERE shipment_id = ?", (shipment_id,))
        line_rows = rows(conn, "SELECT * FROM transaction_lines WHERE shipment_id = ?", (shipment_id,))
    else:
        shipment_rows = rows(conn, "SELECT * FROM shipments")
        event_rows = rows(conn, "SELECT * FROM events ORDER BY event_time ASC")
        agg_rows = rows(conn, "SELECT * FROM aggregations")
        line_rows = rows(conn, "SELECT * FROM transaction_lines")

    bundles = {
        shipment["id"]: ShipmentBundle(shipment, serials)
        for shipment in shipment_rows
    }
    for event in event_rows:
        bundle = bundles.get(event["shipment_id"])
        if bundle is not None:
            bundle.events.append(event)
    for agg in agg_rows:
        bundle = bundles.get(agg["shipment_id"])
        if bundle is None:
            continue
        bundle.aggregations.append(agg)
        if agg["stage"] == "packing":
            bundle.packing_children[agg["parent_sscc"]].add(agg["child_epc"])
        else:
            bundle.receiving_children[agg["parent_sscc"]].add(agg["child_epc"])
    for line in line_rows:
        bundle = bundles.get(line["shipment_id"])
        if bundle is not None:
            bundle.txn = line
    return bundles


def epc_index(conn: PgConnection) -> dict[str, list[str]]:
    index: dict[str, list[str]] = defaultdict(list)
    for event_id, sgtin in conn.execute("SELECT event_id, sgtin FROM event_epcs"):
        index[event_id].append(sgtin)
    return index


def detect_all(
    conn: PgConnection, bundles: dict[str, ShipmentBundle] | None = None
) -> list[dict]:
    """Run every rule over every shipment; persist new exceptions only."""
    bundles = bundles or load_bundles(conn)
    epcs = epc_index(conn)

    shipped_index: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for bundle in bundles.values():
        for event in bundle.shipping:
            for sgtin in epcs.get(event["id"], []):
                shipped_index[sgtin].append((bundle.shipment["id"], event["event_time"]))

    created: list[dict] = []
    now = datetime.now(timezone.utc)

    for shipment_id, bundle in bundles.items():
        shipment = bundle.shipment
        shipping_event = bundle.shipping[0] if bundle.shipping else None
        receiving_event = bundle.receiving[0] if bundle.receiving else None
        ship_units = epcs.get(shipping_event["id"], []) if shipping_event else []
        recv_units = epcs.get(receiving_event["id"], []) if receiving_event else []
        txn = bundle.txn
        findings: list[dict[str, Any]] = []

        # E1 — serial not commissioned
        for sgtin in recv_units or ship_units:
            serial = bundle.serials.get(sgtin)
            if serial and not serial["commissioned"]:
                findings.append({
                    "type": "E1",
                    "subject": sgtin,
                    "summary": (
                        f"Serial {sgtin.split(':')[-1]} was received with no commissioning "
                        "event on record."
                    ),
                    "evidence": bundle.evidence(shipping_event, receiving_event),
                    "detail": {"sgtin": sgtin, "missing_step": "commissioning"},
                })
                break

        # E2 — lot mismatch between transaction information and the physical event
        if txn and txn["lot_number"] != shipment["lot_number"]:
            findings.append({
                "type": "E2",
                "subject": shipment["gtin"],
                "summary": (
                    f"ASN lot {txn['lot_number']} disagrees with EPCIS lot "
                    f"{shipment['lot_number']}."
                ),
                "evidence": bundle.evidence(shipping_event, receiving_event),
                "detail": {"epcis_lot": shipment["lot_number"], "asn_lot": txn["lot_number"]},
            })

        # E3 — expiry mismatch
        if txn and txn["expiry_date"] != shipment["expiry_date"]:
            findings.append({
                "type": "E3",
                "subject": shipment["gtin"],
                "summary": (
                    f"ASN expiry {txn['expiry_date']} disagrees with EPCIS expiry "
                    f"{shipment['expiry_date']}."
                ),
                "evidence": bundle.evidence(shipping_event, receiving_event),
                "detail": {"epcis_expiry": shipment["expiry_date"], "asn_expiry": txn["expiry_date"]},
            })

        # E4 — aggregation mismatch (packed children vs received children)
        mismatched_cases = [
            case
            for case in bundle.packing_children
            if bundle.packing_children[case] != bundle.receiving_children.get(case, set())
        ]
        if mismatched_cases and receiving_event:
            case = sorted(mismatched_cases)[0]
            packed = bundle.packing_children[case]
            received = bundle.receiving_children.get(case, set())
            findings.append({
                "type": "E4",
                "subject": case,
                "summary": (
                    f"Case {case.split(':')[-1]} has {len(received)} children on receipt but "
                    f"{len(packed)} at packing."
                ),
                "evidence": bundle.evidence(receiving_event),
                "detail": {
                    "case": case,
                    "packed": sorted(packed),
                    "received": sorted(received),
                    "missing_on_receipt": sorted(packed - received),
                },
            })

        # E5 — duplicate serial: same SGTIN shipped on more than one shipment
        duplicates = [
            sgtin
            for sgtin in ship_units
            if len(shipped_index.get(sgtin, [])) > 1
            and shipping_event
            and max(entry[1] for entry in shipped_index[sgtin]) == shipping_event["event_time"]
        ]
        if duplicates:
            sgtin = sorted(duplicates)[0]
            findings.append({
                "type": "E5",
                "subject": sgtin,
                "summary": (
                    f"Serial {sgtin.split(':')[-1]} is active on more than one shipment in the "
                    "network."
                ),
                "evidence": bundle.evidence(shipping_event, receiving_event),
                "detail": {"sgtin": sgtin, "shipments": [entry[0] for entry in shipped_index[sgtin]]},
            })

        # E6 — product without data (missing or late shipping data)
        if receiving_event:
            if shipping_event is None:
                findings.append({
                    "type": "E6",
                    "subject": shipment["id"],
                    "summary": "Receiving was recorded with no shipping event from the upstream partner.",
                    "evidence": bundle.evidence(receiving_event),
                    "detail": {"shipping_event": None, "receiving_event": receiving_event["id"]},
                })
            elif _parse(shipping_event["record_time"]) > _parse(receiving_event["event_time"]):
                late_seconds = int(
                    (
                        _parse(shipping_event["record_time"]) - _parse(receiving_event["event_time"])
                    ).total_seconds()
                )
                findings.append({
                    "type": "E6",
                    "subject": shipment["id"],
                    "summary": "Shipping data arrived after the receipt was already recorded.",
                    "evidence": bundle.evidence(shipping_event, receiving_event),
                    "detail": {"late_by_seconds": late_seconds},
                })

        # E7 — data without product
        if shipping_event and receiving_event is None:
            age_hours = (now - _parse(shipping_event["event_time"])).total_seconds() / 3600
            if age_hours > 48:
                findings.append({
                    "type": "E7",
                    "subject": shipment["id"],
                    "summary": f"Shipped {age_hours / 24:.1f} days ago with no receiving event.",
                    "evidence": bundle.evidence(shipping_event),
                    "detail": {"age_hours": round(age_hours, 1), "shipped_units": len(ship_units)},
                })

        # E8 — decommissioned serial shipped
        inactive = [
            sgtin for sgtin in ship_units if bundle.serials.get(sgtin, {}).get("decommissioned")
        ]
        if inactive:
            findings.append({
                "type": "E8",
                "subject": inactive[0],
                "summary": (
                    f"Serial {inactive[0].split(':')[-1]} was decommissioned before it was shipped."
                ),
                "evidence": bundle.evidence(shipping_event, receiving_event),
                "detail": {"sgtin": inactive[0]},
            })

        # E9 — wrong ship-to GLN
        if shipping_event:
            raw = json.loads(shipping_event["raw"])
            destinations = raw.get("destinationList") or []
            actual = destinations[0]["id"] if destinations else None
            if actual and actual != shipment["dest_gln"]:
                findings.append({
                    "type": "E9",
                    "subject": shipment["id"],
                    "summary": (
                        f"Shipping event routes to {actual} but the receiving partner is "
                        f"{shipment['dest_gln']}."
                    ),
                    "evidence": bundle.evidence(shipping_event, receiving_event),
                    "detail": {
                        "destination_on_event": actual,
                        "expected_destination": shipment["dest_gln"],
                    },
                })

        # E10 — quantity variance between shipping event and commercial documents
        if shipping_event and txn and len(ship_units) != txn["qty"]:
            findings.append({
                "type": "E10",
                "subject": shipment["id"],
                "summary": (
                    f"Shipping event carries {len(ship_units)} units against an ASN quantity of "
                    f"{txn['qty']}."
                ),
                "evidence": bundle.evidence(shipping_event),
                "detail": {"shipped_qty": len(ship_units), "asn_qty": txn["qty"]},
            })

        truth_by_type = {
            row["exception_type"]: {
                "code": row["root_cause_code"],
                "ambiguous": bool(row["ambiguous"]),
            }
            for row in conn.execute(
                "SELECT exception_type, root_cause_code, ambiguous FROM faults WHERE shipment_id = ?",
                (shipment_id,),
            ).fetchall()
        }

        for finding in findings:
            meta = TYPE_META[finding["type"]]
            truth = truth_by_type.get(finding["type"])
            existing = conn.execute(
                "SELECT id FROM exceptions WHERE type = ? AND shipment_id = ? AND subject = ?",
                (finding["type"], shipment_id, finding["subject"]),
            ).fetchone()
            if existing:
                continue
            exc_id = f"EXC-{conn.execute('SELECT COUNT(*) + 1 FROM exceptions').fetchone()[0]:05d}"
            conn.execute(
                "INSERT INTO exceptions (id, type, severity, suspect, status, shipment_id, subject,"
                " detected_at, summary, detail, evidence, truth_code, truth_ambiguous, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    exc_id, finding["type"], meta["severity"], bool(meta["suspect"]), "open",
                    shipment_id, finding["subject"], now_iso(), finding["summary"],
                    json.dumps(finding["detail"]), json.dumps(finding["evidence"]),
                    truth["code"] if truth else None,
                    bool(truth["ambiguous"]) if truth else False,
                    now_iso(),
                ),
            )
            append_audit(
                conn,
                actor="rules-engine",
                action="exception.detected",
                entity_type="exception",
                entity_id=exc_id,
                payload={"type": finding["type"], "shipment_id": shipment_id},
            )
            created.append({"id": exc_id, "type": finding["type"], "shipment_id": shipment_id})

    return created


def detection_report(conn: PgConnection) -> dict[str, Any]:
    """Precision / recall against injected labels at (shipment, type) granularity."""
    faults = rows(conn, "SELECT shipment_id, exception_type FROM faults")
    detected = rows(conn, "SELECT shipment_id, type FROM exceptions")
    fault_set = {(f["shipment_id"], f["exception_type"]) for f in faults}
    detected_set = {(d["shipment_id"], d["type"]) for d in detected}
    true_positive = len(fault_set & detected_set)
    false_positive = len(detected_set - fault_set)
    false_negative = len(fault_set - detected_set)
    per_type: dict[str, dict[str, float]] = {}
    for code in TYPE_META:
        injected = sum(1 for f in faults if f["exception_type"] == code)
        found = sum(1 for pair in fault_set & detected_set if pair[1] == code)
        extra = sum(1 for pair in detected_set - fault_set if pair[1] == code)
        per_type[code] = {
            "injected": injected,
            "detected": found,
            "false_positives": extra,
            "recall": round(found / injected, 4) if injected else 1.0,
            "precision": round(found / (found + extra), 4) if found + extra else 1.0,
        }
    return {
        "injected": len(fault_set),
        "detected": len(detected_set),
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "recall": round(true_positive / len(fault_set), 4) if fault_set else 1.0,
        "precision": round(true_positive / len(detected_set), 4) if detected_set else 1.0,
        "per_type": per_type,
    }
