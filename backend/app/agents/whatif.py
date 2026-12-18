"""What-if resolution simulator.

Advisory only. The simulation never changes a proposal, approves anything, or
sends a message; it explains the trade-off of an alternative action under a
strict schema. A deterministic explanation is always available.
"""

from __future__ import annotations

import json
from typing import Any

from . import llm_client, schemas

ACTIONS = {
    "REQUEST_COMMISSIONING_DATA": "Ask the manufacturer to upload missing commissioning EPCIS records.",
    "REQUEST_CORRECTED_LOT_DATA": "Ask the trading partner to correct the mismatched lot number.",
    "REQUEST_CORRECTED_EXPIRY_DATA": "Ask the trading partner to correct the mismatched expiry date.",
    "REQUEST_CORRECTED_AGGREGATION": "Ask the sender to supply or correct the parent-child aggregation event.",
    "REQUEST_MISSING_SHIPPING_DATA": "Ask the sender to transmit the missing EPCIS shipping event.",
    "REQUEST_CORRECTED_RECEIVING_DATA": "Ask the receiver to transmit or correct the EPCIS receiving event.",
    "WAIT_FOR_TRANSMISSION": "Hold the case open within the configured EPCIS transmission grace window.",
    "INVESTIGATE_CARRIER": "Contact the carrier and sender to trace physical custody and proof of delivery.",
    "ESCALATE_SUSPECT": "Escalate to the DSCSA suspect-product investigation process with a 24h clock.",
    "QUARANTINE_PRODUCT": "Place affected units in physical quarantine pending suspect-product investigation.",
    "HOLD_PRODUCT": "Place the affected consignment on operational hold pending verification.",
    "REQUEST_ROUTING_CORRECTION": "Ask the sender to correct the ship-to GLN routing record.",
    "RECONCILE_COMMERCIAL_DOCS": "Reconcile serialized EPCIS counts against the ASN, PO, and invoice.",
    # Legacy aliases preserved for backward compatibility
    "REQUEST_CORRECTED_DATA": "Ask the partner to re-send the record.",
    "WAIT_FOR_DELAYED_DATA": "Hold the case open for the partner's retry window.",
    "ESCALATE_SUSPECT_PRODUCT": "Escalate to the suspect-product process with a 24h clock.",
    "RECONCILE_QUANTITY": "Reconcile the physical count against the commercial line.",
}

SYSTEM = (
    "You are Sentinel's what-if simulator. Compare the proposed action with the alternative the "
    "analyst selected. Be concrete about operational and compliance risk. You are advisory: you "
    "cannot approve, release product or change the proposal. Return the required JSON only."
)

FALLBACK_RISK = {
    "REQUEST_COMMISSIONING_DATA": ("Resolves missing upstream commissioning records.", "Shipment stays on hold pending manufacturer reply", "low"),
    "REQUEST_CORRECTED_LOT_DATA": ("Corrects clerical lot mismatches cleanly.", "Product remains held until corrected record arrives", "low"),
    "REQUEST_CORRECTED_EXPIRY_DATA": ("Aligns expiry master data before dispensing.", "Product remains held until verified", "low"),
    "REQUEST_CORRECTED_AGGREGATION": ("Restores parent SSCC to child SGTIN hierarchy.", "Receiving/putaway delayed until hierarchy is fixed", "low"),
    "REQUEST_MISSING_SHIPPING_DATA": ("Obtains missing upstream EPCIS shipping event.", "Delays receiving clearance", "low"),
    "REQUEST_CORRECTED_RECEIVING_DATA": ("Closes missing receipt reporting gap.", "Inventory reconciliation delayed", "low"),
    "WAIT_FOR_TRANSMISSION": ("Avoids premature partner escalation during grace window.", "Hold time grows if data never arrives", "low"),
    "INVESTIGATE_CARRIER": ("Locates physical shipment or confirms in-transit loss.", "Requires carrier cooperation", "medium"),
    "ESCALATE_SUSPECT": ("Satisfies mandatory DSCSA suspect-product escalation.", "Triggers formal 24h compliance workflow", "low"),
    "QUARANTINE_PRODUCT": ("Prevents suspect units from entering distribution.", "Blocks downstream order fulfillment", "low"),
    "HOLD_PRODUCT": ("Prevents premature release while evidence is gathered.", "Operational hold delays fulfillment", "low"),
    "REQUEST_ROUTING_CORRECTION": ("Fixes ship-to GLN discrepancy with sender.", "Shipment remains held until routing is confirmed", "low"),
    "RECONCILE_COMMERCIAL_DOCS": ("Resolves short/over shipment against ASN and PO.", "May require physical recount if docs disagree", "medium"),
    "REQUEST_CORRECTED_DATA": ("Fastest route to resolution when the defect is clerical.", "Shipment stays on hold", "low"),
    "WAIT_FOR_DELAYED_DATA": ("Avoids an unnecessary partner dispute.", "Hold time grows", "low"),
    "ESCALATE_SUSPECT_PRODUCT": ("Meets the DSCSA suspect-product obligation.", "Slower, triggers formal review", "low"),
    "RECONCILE_QUANTITY": ("Resolves short/over shipments with commercial records.", "May not fix unit-level data", "medium"),
}


def simulate(
    client: llm_client.LLMClient | None,
    *,
    exception: dict[str, Any],
    proposal: dict[str, Any],
    selected_action: str,
    evidence_ids: list[str],
) -> dict[str, Any]:
    if selected_action not in ACTIONS:
        raise ValueError(f"{selected_action} is not a simulated action")
    fallback = {
        "selected_action": selected_action,
        "expected_benefit": FALLBACK_RISK[selected_action][0],
        "operational_risk": FALLBACK_RISK[selected_action][1],
        "compliance_risk": FALLBACK_RISK[selected_action][2],
        "recommended_or_not": selected_action == proposal.get("proposed_action"),
        "reason": (
            f"Deterministic comparison: the proposal uses {proposal.get('proposed_action')}; "
            f"this alternative is {'aligned' if selected_action == proposal.get('proposed_action') else 'different'}."
        ),
    }
    if client is None or not client.available:
        return {**fallback, "model": "deterministic"}

    payload = {
        "exception": {"type": exception["type"], "summary": exception["summary"],
                      "severity": exception["severity"], "suspect": bool(exception["suspect"])},
        "proposed_action": proposal.get("proposed_action"),
        "proposed_confidence": proposal.get("confidence"),
        "selected_action": selected_action,
        "action_meaning": ACTIONS[selected_action],
        "evidence_ids": evidence_ids[:8],
        "policy": "No release, no committed corrective event, human approval required.",
    }
    try:
        result = client.complete_json(
            model=client.models()["fast"],
            messages=[{"role": "system", "content": SYSTEM},
                      {"role": "user", "content": json.dumps(payload, default=str)}],
            schema_name="whatif_output",
            json_schema=schemas.json_schema(schemas.WhatIfOutput, "whatif_output")["schema"],
            max_tokens=400,
            cache_key=f"whatif:{exception['id']}:{selected_action}",
        )
        output = schemas.validate(schemas.WhatIfOutput, dict(result)).model_dump()
        return {**output, "model": result.meta.model, "advisory_only": True}
    except (llm_client.LLMError, schemas.SchemaRejected) as exc:
        return {**fallback, "model": "deterministic", "degraded": str(exc), "advisory_only": True}

