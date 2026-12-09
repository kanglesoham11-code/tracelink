"""Deterministic root-cause and alternative-action assessment.

No model runs in this file. The planner proposes one action; this module then
evaluates every candidate action on its own against the evidence the caller's
tenant can actually see. It also keeps the confirmed exception separate from
the root cause, which is often only probable or unknown.

Statuses follow the product contract:

    RECOMMENDED               evidence and policy both support the action
    CONDITIONALLY_RECOMMENDED right action only when a stated condition holds
    NOT_RECOMMENDED           evidence or policy argues against it
    INSUFFICIENT_EVIDENCE     cannot be judged from the visible records
    BLOCKED_BY_POLICY         would replace a mandatory suspect escalation
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

CONFIRMED = "CONFIRMED"
PROBABLE = "PROBABLE"
POSSIBLE = "POSSIBLE"
UNKNOWN = "UNKNOWN"

ACTION_LABELS = {
    "REQUEST_COMMISSIONING_DATA": "Request commissioning data",
    "REQUEST_CORRECTED_LOT_DATA": "Request corrected lot data",
    "REQUEST_CORRECTED_EXPIRY_DATA": "Request corrected expiry data",
    "REQUEST_CORRECTED_AGGREGATION": "Request corrected aggregation",
    "REQUEST_MISSING_SHIPPING_DATA": "Request missing shipping data",
    "WAIT_FOR_TRANSMISSION": "Wait for delayed data",
    "INVESTIGATE_CARRIER": "Investigate carrier and route",
    "ESCALATE_SUSPECT": "Escalate suspect product",
    "QUARANTINE_PRODUCT": "Hold the affected product",
    "REQUEST_ROUTING_CORRECTION": "Request routing correction",
    "RECONCILE_COMMERCIAL_DOCS": "Reconcile commercial documents",
}

MANDATORY_ACTION = {"E5": "ESCALATE_SUSPECT", "E8": "ESCALATE_SUSPECT"}

# Actions that would replace, not support, mandatory suspect escalation.
REPLACING_ACTIONS = {
    "REQUEST_CORRECTED_LOT_DATA",
    "REQUEST_CORRECTED_EXPIRY_DATA",
    "REQUEST_CORRECTED_AGGREGATION",
    "REQUEST_MISSING_SHIPPING_DATA",
    "WAIT_FOR_TRANSMISSION",
    "INVESTIGATE_CARRIER",
    "REQUEST_ROUTING_CORRECTION",
    "RECONCILE_COMMERCIAL_DOCS",
}

TRANSMISSION_WINDOW_HOURS = 24
TRANSIT_WINDOW_DAYS = 5


def _pick(events: list[dict[str, Any]], *, step: str | None = None,
          type: str | None = None) -> dict[str, Any] | None:
    for event in events:
        if step and event.get("step") != step:
            continue
        if type and event.get("type") != type:
            continue
        return event
    return None


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _hours_since(value: str | None) -> float | None:
    moment = _parse(value)
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - moment).total_seconds() / 3600


def _serial_shipments(conn: sqlite3.Connection, sgtin: str) -> list[str]:
    """Verified shipment relationships for one serial. A similar id is not enough."""
    rows = conn.execute(
        "SELECT DISTINCT v.shipment_id FROM events v JOIN event_epcs e ON e.event_id = v.id"
        " WHERE e.sgtin = ? AND v.shipment_id IS NOT NULL ORDER BY v.event_time",
        (sgtin,),
    ).fetchall()
    return [row[0] for row in rows if row[0]]


def _alt(
    action: str,
    status: str,
    reasoning: str,
    *,
    evidence: list[str] | None = None,
    benefits: list[str] | None = None,
    operational_risks: list[str] | None = None,
    compliance_risks: list[str] | None = None,
    preconditions: list[str] | None = None,
    missing_information: list[str] | None = None,
    what_would_change: str = "",
    mandatory: bool = False,
) -> dict[str, Any]:
    return {
        "action": action,
        "label": ACTION_LABELS.get(action, action.replace("_", " ").title()),
        "status": status,
        "reasoning": reasoning,
        "supporting_evidence_ids": list(dict.fromkeys(evidence or []))[:8],
        "benefits": benefits or [],
        "operational_risks": operational_risks or [],
        "compliance_risks": compliance_risks or [],
        "preconditions": preconditions or [],
        "missing_information": missing_information or [],
        "what_would_change": what_would_change,
        "mandatory": mandatory,
    }


# --------------------------------------------------------------------------- root cause


def _hypothesis(
    code: str, statement: str, classification: str, likelihood: float,
    evidence: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "statement": statement,
        "classification": classification,
        "likelihood": round(likelihood, 2),
        "supporting_evidence_ids": list(dict.fromkeys(evidence or []))[:8],
    }


def root_cause_analysis(
    *,
    conn: sqlite3.Connection,
    exception: dict[str, Any],
    shipment: dict[str, Any],
    events: list[dict[str, Any]],
    detail: dict[str, Any],
    chain: list[dict[str, Any]],
    docs: dict[str, Any] | None,
    aggregation: list[dict[str, Any]],
    root_cause_code: str | None,
) -> dict[str, Any]:
    exc_type = exception["type"]
    shipping = _pick(events, step="shipping", type="ObjectEvent")
    receiving = _pick(events, step="receiving", type="ObjectEvent")
    decommission = _pick(events, step="decommissioning")
    line = (docs or {}).get("line") or {}
    shipping_id = shipping["id"] if shipping else None
    receiving_id = receiving["id"] if receiving else None
    base_evidence = [item for item in (shipping_id, receiving_id) if item]
    missing: list[str] = []
    contradictory: list[str] = []
    hypotheses: list[dict[str, Any]] = []
    primary: dict[str, Any]
    completeness = 0.4

    if exc_type == "E1":
        commissioned = [hop for hop in chain if hop.get("biz_step") == "commissioning"]
        if commissioned:
            primary = _hypothesis(
                "SERIAL_ASSOCIATION_ERROR",
                "A commissioning record exists, so the serial may be linked to the wrong unit "
                "rather than never commissioned.",
                POSSIBLE, 0.45, [hop["event_id"] for hop in commissioned][:4],
            )
        else:
            missing.append("Commissioning record for the affected serial")
            primary = _hypothesis(
                "COMMISSIONING_UPLOAD_MISSING",
                "The manufacturer's commissioning upload is absent from the visible record.",
                PROBABLE, 0.66, base_evidence,
            )
        hypotheses.append(_hypothesis(
            "DELAYED_COMMISSIONING_TRANSMISSION",
            "The commissioning file was sent but has not arrived yet.",
            POSSIBLE, 0.34, base_evidence,
        ))
        completeness = 0.55

    elif exc_type == "E2":
        missing.append("Authoritative manufacturer lot master for the affected units")
        contradictory.append(
            f"ASN lot {detail.get('asn_lot')} and EPCIS lot {detail.get('epcis_lot')} disagree; "
            "neither record is authoritative without the manufacturer lot master."
        )
        primary = _hypothesis(
            "ASN_LOT_ENTRY_ERROR",
            "The commercial lot field disagrees with the physical and EPCIS record, so an ASN "
            "entry error is the probable cause.",
            PROBABLE, 0.62, base_evidence,
        )
        hypotheses.append(_hypothesis(
            "PRODUCT_ASSOCIATION_ERROR",
            "The units may have been associated with the wrong product lot at packing.",
            POSSIBLE, 0.30, base_evidence,
        ))
        completeness = 0.6

    elif exc_type == "E3":
        missing.append("Authoritative lot expiry from the manufacturer")
        contradictory.append(
            f"ASN expiry {detail.get('asn_expiry')} and EPCIS expiry "
            f"{detail.get('epcis_expiry')} disagree."
        )
        primary = _hypothesis(
            "EXPIRY_MASTER_SYNC_ERROR",
            "The expiry fields differ, which points to a master-data or ASN synchronization error.",
            PROBABLE, 0.6, base_evidence,
        )
        hypotheses.append(_hypothesis(
            "EXPIRY_ENTRY_ERROR",
            "The ASN expiry was keyed incorrectly for this lot.",
            POSSIBLE, 0.34, base_evidence,
        ))
        completeness = 0.62

    elif exc_type == "E4":
        mismatched = [case for case in aggregation
                      if set(case.get("packing") or []) != set(case.get("receiving") or [])]
        if mismatched:
            contradictory.append(
                f"Case {mismatched[0]['sscc'].split(':')[-1]} has different children at packing "
                "and receipt."
            )
        primary = _hypothesis(
            "UNRECORDED_REPACK_OR_PARTIAL_RECEIPT",
            "The packed and received child sets differ, so an unrecorded repack or partial case "
            "receipt is the probable cause.",
            PROBABLE, 0.58, base_evidence,
        )
        hypotheses.append(_hypothesis(
            "RECEIVING_SCAN_OMISSION",
            "The receiving site may have scanned only part of the case.",
            POSSIBLE, 0.3, base_evidence,
        ))
        missing.append("Repack or unpack event at the receiving site")
        completeness = 0.55

    elif exc_type == "E5":
        shipments = list(detail.get("shipments") or [])
        verified = _serial_shipments(conn, exception["subject"])
        unverified = [sid for sid in shipments if sid not in verified]
        commissioned = [hop for hop in chain if hop.get("biz_step") == "commissioning"]
        if unverified:
            contradictory.append(
                "These shipment references are not verified for the same serial and must not be "
                f"cited as evidence: {', '.join(unverified[:4])}."
            )
        if len(commissioned) >= 2:
            primary = _hypothesis(
                "SERIAL_REUSE_BUG",
                "More than one commissioning record exists for the same serial, which points to "
                "serial reuse in the manufacturer's line system. Counterfeit activity is not proven.",
                PROBABLE, 0.55, [hop["event_id"] for hop in commissioned][:4],
            )
            completeness = 0.7
        else:
            primary = _hypothesis(
                "UNVERIFIED_PROVENANCE",
                "The duplicate serial activity is confirmed, but the visible record cannot explain "
                "why the serial was reused. Counterfeit activity is not proven.",
                UNKNOWN, 0.25, base_evidence,
            )
            missing.append("Second commissioning record or manufacturer serialization history")
            completeness = 0.4
        hypotheses.append(_hypothesis(
            "DUPLICATE_EVENT_INGESTION",
            "The same outbound event may have been ingested twice for two shipment records.",
            POSSIBLE, 0.3, base_evidence,
        ))
        hypotheses.append(_hypothesis(
            "UNAUTHORIZED_SERIAL_REUSE",
            "An unauthorized actor may have reused the serial. No evidence in the visible record "
            "confirms this.",
            POSSIBLE, 0.22, base_evidence,
        ))

    elif exc_type == "E6":
        late_seconds = detail.get("late_by_seconds")
        if late_seconds:
            primary = _hypothesis(
                "DELAYED_TRANSMISSION",
                f"The shipping event was recorded {round(late_seconds / 60)} minutes after receipt, "
                "which proves a transmission-order defect.",
                CONFIRMED, 0.9, base_evidence,
            )
            hypotheses.append(_hypothesis(
                "PARTNER_SYSTEM_RETRY",
                "The sender's EPCIS gateway retried the event after an outage.",
                POSSIBLE, 0.4, base_evidence,
            ))
            completeness = 0.85
        else:
            missing.append("Shipping event from the upstream partner")
            primary = _hypothesis(
                "MISSING_SHIPPING_UPLOAD",
                "No shipping event is visible for a recorded receipt, so the upstream upload is "
                "missing.",
                PROBABLE, 0.7, [receiving_id] if receiving_id else [],
            )
            hypotheses.append(_hypothesis(
                "INCORRECT_SHIPMENT_ASSOCIATION",
                "The shipping event exists but was linked to a different shipment record.",
                POSSIBLE, 0.25, [receiving_id] if receiving_id else [],
            ))
            completeness = 0.5

    elif exc_type == "E7":
        age_days = float(detail.get("age_hours") or 0) / 24
        missing.append("Receiving event and carrier proof of delivery")
        contradictory.append("The shipment has left the sender but no receiving record exists.")
        if age_days < TRANSIT_WINDOW_DAYS:
            primary = _hypothesis(
                "SPLIT_OR_DELAYED_DELIVERY",
                f"Only {age_days:.1f} days have passed, so a split or delayed delivery is plausible.",
                POSSIBLE, 0.45, [shipping_id] if shipping_id else [],
            )
            completeness = 0.45
        else:
            primary = _hypothesis(
                "LOSS_OR_DIVERSION_IN_TRANSIT",
                f"{age_days:.1f} days have passed without a receiving record, so loss in transit is "
                "possible. Diversion is not confirmed.",
                POSSIBLE, 0.5, [shipping_id] if shipping_id else [],
            )
            completeness = 0.4
        hypotheses.append(_hypothesis(
            "MISSING_RECEIVING_EVENT",
            "The product arrived but the receiving site did not record it.",
            POSSIBLE, 0.35, [shipping_id] if shipping_id else [],
        ))

    elif exc_type == "E8":
        location = decommission.get("location") if decommission else None
        if decommission and location != shipment.get("source_gln"):
            primary = _hypothesis(
                "UNAUTHORIZED_REUSE_OR_DIVERSION",
                f"The serial was decommissioned at {location} and shipped from "
                f"{shipment.get('source_gln')}, which is a diversion signal. It is not proven.",
                POSSIBLE, 0.5, [decommission["event_id"]],
            )
            completeness = 0.5
        else:
            primary = _hypothesis(
                "INVENTORY_SYNCHRONIZATION_ERROR",
                "The serial was decommissioned at the same site that shipped it, which points to an "
                "inventory-system error.",
                PROBABLE, 0.6, [decommission["event_id"]] if decommission else base_evidence,
            )
            completeness = 0.6
        hypotheses.append(_hypothesis(
            "INCORRECT_DISPOSITION",
            "The disposition was set in error and never corrected before dispatch.",
            POSSIBLE, 0.3, base_evidence,
        ))
        missing.append("Decommissioning reason code and current disposition record")

    elif exc_type == "E9":
        missing.append("Purchase-order destination and partner master record")
        contradictory.append(
            f"Shipping event destination {detail.get('destination_on_event')} differs from the "
            f"receiving partner GLN {detail.get('expected_destination')}."
        )
        primary = _hypothesis(
            "ROUTING_DATA_ERROR",
            "The ship-to GLN on the event does not match the trading relationship, which points to a "
            "routing data error at the sender.",
            PROBABLE, 0.65, [shipping_id] if shipping_id else [],
        )
        hypotheses.append(_hypothesis(
            "LEGITIMATE_DESTINATION_CHANGE",
            "The destination changed after the purchase order was raised.",
            POSSIBLE, 0.3, [shipping_id] if shipping_id else [],
        ))
        completeness = 0.65

    else:  # E10
        if not line:
            missing.append("ASN line and invoice quantities")
            primary = _hypothesis(
                "COMMERCIAL_RECORD_MISSING",
                "The serialized count cannot be reconciled because no commercial line is visible.",
                UNKNOWN, 0.2, [shipping_id] if shipping_id else [],
            )
            completeness = 0.3
        else:
            primary = _hypothesis(
                "SHORT_SHIPMENT" if (detail.get("shipped_qty") or 0) < (detail.get("asn_qty") or 0)
                else "OVER_SHIPMENT",
                "The serialized shipping count disagrees with the ASN quantity, so a short or over "
                "shipment is the probable cause.",
                PROBABLE, 0.6, [shipping_id] if shipping_id else [],
            )
            hypotheses.append(_hypothesis(
                "PARTIAL_DELIVERY",
                "Part of the consignment may still be in transit.",
                POSSIBLE, 0.3, [shipping_id] if shipping_id else [],
            ))
            missing.append("Receiving count and invoice quantity")
            completeness = 0.55

    if root_cause_code and primary["code"] != root_cause_code:
        primary["baseline_code"] = root_cause_code

    confidence = {
        CONFIRMED: 0.9,
        PROBABLE: 0.62,
        POSSIBLE: 0.34,
        UNKNOWN: 0.18,
    }[primary["classification"]]

    return {
        "exception_detection": {
            "classification": CONFIRMED,
            "rule": exc_type,
            "summary": exception["summary"],
            "evidence_event_ids": base_evidence[:8],
        },
        "root_cause": {
            "classification": primary["classification"],
            "code": primary["code"],
            "statement": primary["statement"],
            "confidence": confidence,
            "supporting_evidence_ids": primary["supporting_evidence_ids"],
            "contradictory_evidence": contradictory,
            "missing_evidence": missing,
            "alternatives": hypotheses,
        },
        "investigation_completeness": round(completeness, 2),
        "missing_evidence": missing,
        "contradictory_evidence": contradictory,
    }


# --------------------------------------------------------------------------- alternatives


def alternative_actions(
    *,
    conn: sqlite3.Connection,
    exception: dict[str, Any],
    shipment: dict[str, Any],
    events: list[dict[str, Any]],
    detail: dict[str, Any],
    chain: list[dict[str, Any]],
    docs: dict[str, Any] | None,
    aggregation: list[dict[str, Any]],
    partner: dict[str, Any],
    final_action: str | None,
) -> list[dict[str, Any]]:
    exc_type = exception["type"]
    shipping = _pick(events, step="shipping", type="ObjectEvent")
    receiving = _pick(events, step="receiving", type="ObjectEvent")
    line = (docs or {}).get("line") or {}
    shipping_ev = [shipping["id"]] if shipping else []
    receiving_ev = [receiving["id"]] if receiving else []
    both_ev = shipping_ev + receiving_ev
    suspect = bool(exception.get("suspect")) or exc_type in MANDATORY_ACTION
    items: list[dict[str, Any]] = []

    def add(action: str, status: str, reasoning: str, **kwargs: Any) -> None:
        items.append(_alt(action, status, reasoning, **kwargs))

    if exc_type == "E1":
        add("REQUEST_COMMISSIONING_DATA", "RECOMMENDED",
            "No commissioning record is visible, so the sender must supply it before legitimacy "
            "can be assessed.", evidence=both_ev,
            benefits=["Closes the provenance gap", "Keeps the units traceable"],
            operational_risks=["Product stays on hold until the record arrives"],
            compliance_risks=["Releasing before verification is a DSCSA violation"],
            preconditions=["Serial is in the shipment record"],
            missing_information=["Commissioning event from the manufacturer"],
            what_would_change="A valid commissioning record for the serial would remove the exception.")
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Hold the units while the commissioning record is missing.",
            evidence=both_ev,
            benefits=["Prevents distribution of unverified product"],
            operational_risks=["Adds handling cost and delays the shipment"],
            preconditions=["Physical units are still under your control"],
            what_would_change="A verified commissioning record allows release.")
        add("WAIT_FOR_TRANSMISSION", "CONDITIONALLY_RECOMMENDED"
            if (_hours_since(shipping.get("record_time") if shipping else None) or 999) < 72
            else "NOT_RECOMMENDED",
            "Waiting is only reasonable while the normal transmission window is still open.",
            evidence=both_ev,
            benefits=["Avoids an unnecessary partner chase"],
            operational_risks=["Extends the hold with no new evidence"],
            preconditions=["Less than 72 hours have passed since the event"],
            what_would_change="The window closing makes a direct request mandatory.")
        add("ESCALATE_SUSPECT", "NOT_RECOMMENDED",
            "Nothing in the record suggests a suspect product; this is a data gap.",
            evidence=both_ev,
            compliance_risks=["Unnecessary escalation consumes regulatory attention"])

    elif exc_type == "E2":
        add("REQUEST_CORRECTED_LOT_DATA", "RECOMMENDED",
            "The ASN lot disagrees with the EPCIS lot, so a corrected commercial record is required.",
            evidence=both_ev,
            benefits=["Reconciles the commercial and physical records"],
            operational_risks=["Product remains on hold until the correction"],
            preconditions=["The EPCIS lot matches the physical label"],
            missing_information=["Authoritative manufacturer lot master"],
            what_would_change="A corrected ASN removes the mismatch.")
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Hold the units until the lot is confirmed.",
            evidence=both_ev,
            benefits=["Prevents release with an unresolved lot"],
            operational_risks=["Holding cost"],
            preconditions=["Units are still in inventory"],
            what_would_change="Confirmed lot master allows release.")
        add("WAIT_FOR_TRANSMISSION", "NOT_RECOMMENDED",
            "The records already arrived; waiting adds no evidence.",
            evidence=both_ev)
        add("ESCALATE_SUSPECT", "NOT_RECOMMENDED",
            "A lot data mismatch alone is not evidence of an illegitimate product.",
            evidence=both_ev)

    elif exc_type == "E3":
        add("REQUEST_CORRECTED_EXPIRY_DATA", "RECOMMENDED",
            "The ASN expiry disagrees with the lot master, so a corrected expiry record is required.",
            evidence=both_ev,
            benefits=["Correct expiry supports safe dispensing"],
            operational_risks=["Product hold continues"],
            preconditions=["The lot master expiry is authoritative"],
            missing_information=["Manufacturer confirmation of the expiry date"],
            what_would_change="A corrected expiry removes the mismatch.")
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Hold until expiry is confirmed.", evidence=both_ev)
        add("WAIT_FOR_TRANSMISSION", "NOT_RECOMMENDED",
            "Both records are present; waiting does not resolve the conflict.", evidence=both_ev)
        add("ESCALATE_SUSPECT", "NOT_RECOMMENDED",
            "Expiry data disagreement is not evidence of an illegitimate product.", evidence=both_ev)

    elif exc_type == "E4":
        missing_children = detail.get("missing_on_receipt") or []
        add("REQUEST_CORRECTED_AGGREGATION", "RECOMMENDED",
            "The packed and received child sets differ, so the aggregation record needs correction.",
            evidence=both_ev,
            benefits=["Restores case-level traceability"],
            operational_risks=["Case stays on hold"],
            preconditions=["The packing record is authoritative"],
            missing_information=["Repack or unpack event at receipt"],
            what_would_change="A matching aggregation record closes the case.")
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED"
            if missing_children else "NOT_RECOMMENDED",
            "Hold the case while serials are unaccounted for.",
            evidence=both_ev)
        add("WAIT_FOR_TRANSMISSION", "CONDITIONALLY_RECOMMENDED"
            if receiving and (_hours_since(receiving.get("record_time")) or 999) < 24
            else "NOT_RECOMMENDED",
            "A late aggregation event may still arrive shortly after receipt.",
            evidence=receiving_ev)
        add("ESCALATE_SUSPECT", "NOT_RECOMMENDED",
            "The missing serials are present in the network, so the current record does not support "
            "suspect escalation.", evidence=both_ev)

    elif exc_type in ("E5", "E8"):
        commissioned = [hop for hop in chain if hop.get("biz_step") == "commissioning"]
        if exc_type == "E5":
            evidence = both_ev + [hop["event_id"] for hop in commissioned][:4]
            reasoning = (
                "Deterministic E5 is verified. DSCSA requires suspect-product escalation; the AI "
                "cannot downgrade it because the root cause is uncertain."
            )
        else:
            evidence = both_ev + [hop["event_id"] for hop in chain if hop.get("biz_step") == "decommissioning"][:2]
            reasoning = (
                "Deterministic E8 is verified. Mandatory suspect escalation applies; the AI cannot "
                "downgrade it."
            )
        add("ESCALATE_SUSPECT", "RECOMMENDED", reasoning,
            evidence=evidence, mandatory=True,
            benefits=["Meets the DSCSA suspect-product obligation", "Starts the 24 hour clock"],
            operational_risks=["Product remains unavailable"],
            compliance_risks=["Failure to escalate is a regulatory violation"],
            preconditions=["Analyst approval of the escalation"],
            missing_information=["Root-cause confirmation is separate and may remain open"],
            what_would_change="Nothing in the visible record can remove mandatory escalation.")
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Hold the physical units while the suspect investigation is open.",
            evidence=evidence,
            benefits=["Prevents distribution of the suspect units"],
            operational_risks=["Holding cost"],
            preconditions=["The affected units are located"],
            what_would_change="Escalation alone does not prove the units are secured; a confirmed "
            "physical hold is a separate executed action.")
        add("REQUEST_COMMISSIONING_DATA", "CONDITIONALLY_RECOMMENDED",
            "This can support the root-cause investigation, but it cannot replace escalation.",
            evidence=evidence,
            benefits=["May explain serial reuse"],
            missing_information=["Manufacturer serialization history"],
            what_would_change="A commissioning explanation still does not remove escalation.")
        add("WAIT_FOR_TRANSMISSION", "BLOCKED_BY_POLICY",
            "Waiting would replace mandatory escalation for a verified E5/E8 case.",
            evidence=evidence,
            compliance_risks=["Blocked by deterministic policy S4"])
        add("REQUEST_CORRECTED_LOT_DATA", "BLOCKED_BY_POLICY",
            "A data correction cannot replace mandatory suspect escalation.",
            evidence=evidence,
            compliance_risks=["Blocked by deterministic policy S4"])

    elif exc_type == "E6":
        late = detail.get("late_by_seconds")
        window_open = late is not None and (late or 0) < TRANSMISSION_WINDOW_HOURS * 3600
        if late:
            add("WAIT_FOR_TRANSMISSION", "RECOMMENDED" if window_open else "NOT_RECOMMENDED",
                "The shipping event exists and arrived late; waiting is appropriate only while the "
                f"{TRANSMISSION_WINDOW_HOURS} hour window is open.",
                evidence=both_ev,
                benefits=["Avoids chasing data that already arrived"],
                operational_risks=["A late record may still hide a timing defect"],
                preconditions=[f"Less than {TRANSMISSION_WINDOW_HOURS} hours since receipt"],
                what_would_change="The window closing makes a direct request appropriate.")
            add("REQUEST_MISSING_SHIPPING_DATA", "CONDITIONALLY_RECOMMENDED"
                if not window_open else "NOT_RECOMMENDED",
                "Request the record only if the transmission window has elapsed.",
                evidence=receiving_ev,
                benefits=["Forces a definitive partner response"],
                operational_risks=["May duplicate an in-flight retry"],
                what_would_change="A late arrival closes the case without a request.")
        else:
            add("REQUEST_MISSING_SHIPPING_DATA", "RECOMMENDED",
                "Receipt exists with no shipping event, so the sender must transmit it.",
                evidence=receiving_ev,
                benefits=["Restores the upstream chain"],
                operational_risks=["Product remains on hold"],
                missing_information=["Shipping event"],
                what_would_change="A valid shipping event closes the exception.")
            add("WAIT_FOR_TRANSMISSION", "CONDITIONALLY_RECOMMENDED"
                if receiving and (_hours_since(receiving.get("record_time")) or 999) < 24
                else "NOT_RECOMMENDED",
                "A short grace period is reasonable right after receipt.",
                evidence=receiving_ev)
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Hold the units until the upstream record exists.",
            evidence=receiving_ev)
        add("ESCALATE_SUSPECT", "NOT_RECOMMENDED",
            "A timing defect alone is not evidence of an illegitimate product.", evidence=both_ev)

    elif exc_type == "E7":
        age_days = float(detail.get("age_hours") or 0) / 24
        add("INVESTIGATE_CARRIER", "RECOMMENDED" if shipping else "INSUFFICIENT_EVIDENCE",
            "The shipment left the sender with no receipt, so the carrier trail is the next evidence "
            "source.", evidence=shipping_ev,
            benefits=["Locates the shipment or confirms loss"],
            operational_risks=["Requires carrier cooperation"],
            missing_information=["Proof of delivery", "Carrier scan history"],
            what_would_change="A delivery scan makes this a receiving-record problem.")
        add("WAIT_FOR_TRANSMISSION", "CONDITIONALLY_RECOMMENDED" if age_days < TRANSIT_WINDOW_DAYS
            else "NOT_RECOMMENDED",
            "In-transit delay is plausible only inside the normal transit window.",
            evidence=shipping_ev,
            what_would_change="Passing the transit window makes carrier investigation urgent.")
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Treat the consignment as unavailable until its location is known.",
            evidence=shipping_ev)
        add("ESCALATE_SUSPECT", "CONDITIONALLY_RECOMMENDED" if age_days >= TRANSIT_WINDOW_DAYS
            else "NOT_RECOMMENDED",
            "Escalation becomes appropriate only if loss or diversion is suspected after the transit "
            "window.", evidence=shipping_ev,
            compliance_risks=["Premature escalation is not supported by the evidence"])

    elif exc_type == "E9":
        add("REQUEST_ROUTING_CORRECTION", "RECOMMENDED",
            "The event destination disagrees with the receiving partner GLN.",
            evidence=shipping_ev,
            benefits=["Restores the correct routing record"],
            operational_risks=["Delivery may already be in progress"],
            preconditions=["The purchase order destination is authoritative"],
            missing_information=["Confirmation of the physical delivery location"],
            what_would_change="A corrected destination closes the exception.")
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Hold if the physical units went to the wrong site.",
            evidence=shipping_ev)
        add("WAIT_FOR_TRANSMISSION", "NOT_RECOMMENDED",
            "The routing record is already present and wrong.", evidence=shipping_ev)
        add("ESCALATE_SUSPECT", "NOT_RECOMMENDED",
            "A routing error is not evidence of an illegitimate product.", evidence=shipping_ev)

    else:  # E10
        if line:
            add("RECONCILE_COMMERCIAL_DOCS", "RECOMMENDED",
                "The serialized count and the ASN quantity differ, so the commercial documents must be "
                "reconciled.", evidence=shipping_ev,
                benefits=["Resolves the quantity variance against an authoritative count"],
                operational_risks=["Invoice and payment may be delayed"],
                preconditions=["ASN or invoice quantity is available"],
                missing_information=["Receiving count"],
                what_would_change="A matching count on both records closes the exception.")
        else:
            add("RECONCILE_COMMERCIAL_DOCS", "INSUFFICIENT_EVIDENCE",
                "No commercial line is visible, so the variance cannot be reconciled yet.",
                evidence=shipping_ev,
                missing_information=["ASN line", "Invoice quantity"])
        add("WAIT_FOR_TRANSMISSION", "CONDITIONALLY_RECOMMENDED",
            "Some serials may still arrive on a later transmission.",
            evidence=shipping_ev)
        add("QUARANTINE_PRODUCT", "CONDITIONALLY_RECOMMENDED",
            "Hold the short quantity until the count is reconciled.",
            evidence=shipping_ev)
        add("ESCALATE_SUSPECT", "NOT_RECOMMENDED",
            "A quantity variance is not evidence of an illegitimate product by itself.",
            evidence=shipping_ev)

    # The final action after guardrail is the proposal. Keep it visible, and make
    # its status consistent with policy.
    if final_action:
        for item in items:
            if item["action"] == final_action:
                if not (suspect and item["status"] == "BLOCKED_BY_POLICY"):
                    item["status"] = "RECOMMENDED"
                item["is_proposed"] = True
                break
        else:
            items.append(_alt(
                final_action, "RECOMMENDED",
                "This action was selected after deterministic policy checks.",
                evidence=both_ev, mandatory=suspect,
            ))
            items[-1]["is_proposed"] = True

    if suspect:
        mandatory = MANDATORY_ACTION[exc_type]
        for item in items:
            if item["action"] in REPLACING_ACTIONS and item["action"] != mandatory:
                item["status"] = "BLOCKED_BY_POLICY"
                item["reasoning"] = (
                    "Blocked by policy S4: a verified E5/E8 case must be escalated. This action can "
                    "only be supplementary."
                )
                if "Blocked by deterministic policy S4" not in item["compliance_risks"]:
                    item["compliance_risks"].append("Blocked by deterministic policy S4")

    # Stable order: proposed first, then mandatory, then by status importance.
    rank = {
        "RECOMMENDED": 0,
        "CONDITIONALLY_RECOMMENDED": 1,
        "INSUFFICIENT_EVIDENCE": 2,
        "NOT_RECOMMENDED": 3,
        "BLOCKED_BY_POLICY": 4,
    }
    items.sort(key=lambda item: (not item.get("is_proposed"), not item["mandatory"],
                                 rank.get(item["status"], 9)))
    return items


def assess(
    *,
    conn: sqlite3.Connection,
    exception: dict[str, Any],
    shipment: dict[str, Any],
    events: list[dict[str, Any]],
    detail: dict[str, Any],
    chain: list[dict[str, Any]],
    docs: dict[str, Any] | None,
    aggregation: list[dict[str, Any]],
    partner: dict[str, Any],
    root_cause_code: str | None,
    final_action: str | None,
) -> dict[str, Any]:
    analysis = root_cause_analysis(
        conn=conn, exception=exception, shipment=shipment, events=events, detail=detail,
        chain=chain, docs=docs, aggregation=aggregation, root_cause_code=root_cause_code,
    )
    alternatives = alternative_actions(
        conn=conn, exception=exception, shipment=shipment, events=events, detail=detail,
        chain=chain, docs=docs, aggregation=aggregation, partner=partner,
        final_action=final_action,
    )
    counts = {status: 0 for status in
              ("RECOMMENDED", "CONDITIONALLY_RECOMMENDED", "NOT_RECOMMENDED",
               "INSUFFICIENT_EVIDENCE", "BLOCKED_BY_POLICY")}
    for item in alternatives:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {**analysis, "alternative_actions": alternatives, "status_counts": counts}
