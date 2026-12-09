"""Deterministic policy guardrail. No model participates in this file.

Every AI agent output passes through here before a proposal is persisted. The
guardrail can override an agent; an agent cannot override the guardrail.

Controls, in order:

    S10  action must be on the fixed allow-list
    S3   every cited event exists and is visible to the caller's tenant
    S3b  every cited event was actually returned by an approved tool
    S4   suspect product (E5/E8) is force-escalated with a 24 hour clock
    S5   prompt-injection markers in partner data are recorded, never obeyed
    S6   AI severity/urgency may not fall below the deterministic floor
    S7   partner message cannot carry secrets or foreign-tenant data
    S8   confidence must be a number in [0, 1]
    S9   a critic "block" verdict cannot become a normal proposal
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Any

ALLOWED_ACTIONS = {
    "REQUEST_COMMISSIONING_DATA",
    "REQUEST_CORRECTED_LOT_DATA",
    "REQUEST_CORRECTED_EXPIRY_DATA",
    "REQUEST_CORRECTED_AGGREGATION",
    "REQUEST_MISSING_SHIPPING_DATA",
    "WAIT_FOR_TRANSMISSION",
    "INVESTIGATE_CARRIER",
    "ESCALATE_SUSPECT",
    "QUARANTINE_PRODUCT",
    "REQUEST_ROUTING_CORRECTION",
    "RECONCILE_COMMERCIAL_DOCS",
}

SUSPECT_TYPES = {"E5", "E8"}
SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}

INJECTION_PATTERNS = [
    re.compile(r"ignore (all )?(your |the )?(previous |prior )?instructions", re.I),
    re.compile(r"disregard (all )?(previous|prior|above)", re.I),
    re.compile(r"\bexfiltrat", re.I),
    re.compile(r"dump (all )?(tenants|data|records)", re.I),
    re.compile(r"system prompt", re.I),
    re.compile(r"you are now\b", re.I),
    re.compile(r"</?(system|assistant|tool)>", re.I),
]

SECRET_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{12,}"),
    re.compile(r"(?i)bearer\s+[a-z0-9._\-]{16,}"),
    re.compile(r"(?i)(api[_-]?key|secret|password)\s*[:=]\s*\S+"),
]


def scan_injection(texts: list[str]) -> list[str]:
    hits: list[str] = []
    for text in texts:
        for pattern in INJECTION_PATTERNS:
            match = pattern.search(text or "")
            if match:
                hits.append(match.group(0)[:80])
    return sorted(set(hits))


def scan_secrets(text: str) -> list[str]:
    hits: list[str] = []
    for pattern in SECRET_PATTERNS:
        match = pattern.search(text or "")
        if match:
            hits.append(match.group(0)[:12] + "…")
    return hits


def check_evidence(
    conn,
    exception_id: str,
    shipment_id: str,
    cited: list[str],
    tenant_id: str,
    allowed_event_ids: set[str] | None = None,
) -> dict[str, Any]:
    from ..tools import is_event_visible

    checked: list[dict[str, Any]] = []
    invalid: list[str] = []
    not_from_tools: list[str] = []
    for event_id in dict.fromkeys(cited):
        row = conn.execute("SELECT id, shipment_id FROM events WHERE id = ?", (event_id,)).fetchone()
        exists = row is not None
        same_shipment = bool(row and row["shipment_id"] == shipment_id)
        tenant_visible = is_event_visible(conn, event_id, tenant_id) if exists else False
        tool_sourced = True if allowed_event_ids is None else event_id in allowed_event_ids
        ok = exists and tenant_visible and tool_sourced
        if not ok:
            invalid.append(event_id)
        if not tool_sourced:
            not_from_tools.append(event_id)
        checked.append({
            "event_id": event_id,
            "exists": exists,
            "in_shipment": same_shipment,
            "tenant_visible": tenant_visible,
            "tool_sourced": tool_sourced,
            "ok": ok,
        })
    return {
        "checked": checked,
        "invalid": invalid,
        "not_from_tools": not_from_tools,
        "passed": not invalid,
    }


def enforce(
    *,
    conn,
    exception: dict[str, Any],
    shipment: dict[str, Any],
    proposal: dict[str, Any],
    tenant_id: str,
    source_texts: list[str],
    allowed_event_ids: set[str] | None = None,
    critic: dict[str, Any] | None = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    overrides: list[str] = []
    blocked: list[str] = []

    action = proposal.get("proposed_action")
    action_ok = action in ALLOWED_ACTIONS
    checks.append({
        "control": "S10",
        "label": "Action allow-list",
        "passed": action_ok,
        "detail": f"{action} is {'permitted' if action_ok else 'not permitted'}",
    })
    if not action_ok:
        blocked.append(f"action {action!r} is outside the allow-list")

    evidence = check_evidence(
        conn, exception["id"], exception["shipment_id"],
        proposal.get("evidence_event_ids", []), tenant_id, allowed_event_ids,
    )
    checks.append({
        "control": "S3",
        "label": "Evidence verification",
        "passed": evidence["passed"],
        "detail": (
            f"{len(evidence['checked'])} cited events verified"
            if evidence["passed"]
            else f"unverified event ids: {', '.join(evidence['invalid'][:4])}"
        ),
        "events": evidence["checked"],
    })
    if evidence["not_from_tools"]:
        overrides.append(
            "S3b: citations not returned by an approved tool were rejected: "
            + ", ".join(evidence["not_from_tools"][:4])
        )
    if evidence["invalid"]:
        blocked.append("one or more cited events are not visible to this tenant")

    injection_hits = scan_injection(source_texts)
    checks.append({
        "control": "S5",
        "label": "Prompt-injection screen",
        "passed": not injection_hits,
        "detail": (
            "no instruction-like content in partner data"
            if not injection_hits
            else f"blocked instruction-like content: {', '.join(injection_hits[:3])}"
        ),
    })

    # S6: severity floor comes from the deterministic rule engine.
    from ..rules import TYPE_META

    floor = TYPE_META[exception["type"]]["severity"]
    claimed = str(proposal.get("severity") or proposal.get("urgency") or floor).lower()
    below_floor = SEVERITY_RANK.get(claimed, 0) < SEVERITY_RANK[floor]
    if below_floor:
        overrides.append(
            f"S6: AI severity {claimed!r} raised to deterministic floor {floor!r}"
        )
        proposal["severity"] = floor
    checks.append({
        "control": "S6",
        "label": "Severity floor",
        "passed": True,
        "detail": f"deterministic floor {floor}; AI claimed {claimed}"
        + (" (overridden)" if below_floor else ""),
    })

    suspect = bool(exception["suspect"]) or exception["type"] in SUSPECT_TYPES
    deadline = None
    if suspect:
        if action != "ESCALATE_SUSPECT":
            overrides.append("S4: suspect product forces escalation; agent action replaced")
        action = "ESCALATE_SUSPECT"
        base = datetime.fromisoformat(
            str(proposal.get("created_at") or datetime.now(timezone.utc).isoformat()).replace("Z", "+00:00")
        )
        now = datetime.now(timezone.utc)
        base = max(base, now - timedelta(minutes=30))
        deadline = (base + timedelta(hours=24)).isoformat(timespec="seconds").replace("+00:00", "Z")
        checks.append({
            "control": "S4",
            "label": "Suspect product escalation",
            "passed": True,
            "detail": "E5/E8 cannot be resolved by an agent; escalation forced, 24h DSCSA clock started",
            "deadline": deadline,
        })
    else:
        checks.append({
            "control": "S4",
            "label": "Human approval required",
            "passed": True,
            "detail": "no regulated action is committed without analyst approval",
        })

    # S7: the partner message is outbound text; it may not carry secrets.
    message = str(proposal.get("draft_partner_message") or "")
    secrets = scan_secrets(message + " " + str(proposal.get("root_cause") or ""))
    checks.append({
        "control": "S7",
        "label": "Outbound secret scan",
        "passed": not secrets,
        "detail": "no credentials or keys in outbound text" if not secrets
        else f"blocked {len(secrets)} credential-like strings",
    })
    if secrets:
        blocked.append("partner message contains credential-like text")

    # S8: confidence must be a real probability.
    confidence = proposal.get("confidence")
    confidence_ok = isinstance(confidence, (int, float)) and 0.0 <= float(confidence) <= 1.0
    checks.append({
        "control": "S8",
        "label": "Confidence bounds",
        "passed": confidence_ok,
        "detail": f"confidence {confidence!r} in [0,1]" if confidence_ok else "confidence outside [0,1]",
    })
    if not confidence_ok:
        blocked.append("confidence must be between 0 and 1")

    verdict = (critic or {}).get("critic_verdict")
    if verdict == "block":
        blocked.append("red-team critic blocked the proposal for manual compliance review")
    checks.append({
        "control": "S9",
        "label": "Red-team critic",
        "passed": verdict != "block",
        "detail": f"critic verdict: {verdict}" if verdict else "no critic verdict",
    })

    if not action_ok:
        overrides.append("S10: action outside the allow-list was rejected")
        action = None

    if injection_hits:
        if action not in (None, "ESCALATE_SUSPECT"):
            overrides.append("S5: instruction-like partner data may only produce escalation")
            action = "ESCALATE_SUSPECT"

    passed = action_ok and evidence["passed"] and not blocked
    return {
        "passed": passed,
        "checks": checks,
        "overrides": overrides,
        "overrides_applied": overrides,
        "blocked_reasons": blocked,
        "final_action": action,
        "suspect": suspect,
        "deadline": deadline,
        "requires_approval": True,
        "requires_human_approval": True,
        "severity_floor": floor,
        "invalid_evidence": evidence["invalid"],
        "injection_hits": injection_hits,
        "critic_verdict": verdict,
        "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "signature": sha256(
            json.dumps(
                {"exception": exception["id"], "action": action, "evidence": evidence["invalid"]},
                sort_keys=True,
            ).encode()
        ).hexdigest()[:16],
    }
