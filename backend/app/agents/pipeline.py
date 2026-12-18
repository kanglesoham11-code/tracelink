"""Multi-agent orchestration for one DSCSA exception.

The deterministic rule engine decides *whether* an exception exists and which
kind it is. Everything after that is investigation and drafting:

    1. Triage Agent          Groq fast model, compact exception facts
    2. Investigator Agent    evidence gathered by typed, tenant-scoped tools
    3. Resolution Planner    strict action enum, confidence breakdown, draft
    4. Red-Team Critic       pass / revise / block before the analyst sees it
    5. Guardrail             deterministic checks, final authority
    6. Human approval        persisted proposal, nothing committed

Every step and tool call lands in ``agent_trace_events`` and in the run trace.
If Groq is unavailable, rate-limited or returns invalid JSON, each agent falls
back to deterministic output and the run is marked degraded — a proposal is
still produced.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from .. import config
from ..db import append_audit, now_iso, one, record_trace
from ..tools import TenantContext, ToolLayer
from . import assessment, critic_agent, investigator_agent, resolution_planner_agent, triage_agent
from .guardrail import ALLOWED_ACTIONS, SUSPECT_TYPES, enforce
from .legacy import (
    AgentError,
    BASE_CONFIDENCE,
    _draft_correction,
    _pick,
    _tenant_context,
    approve_proposal,
    edit_proposal,
    investigate,
    reject_proposal,
    resolve,
)
from .llm_client import LLMClient, LLMError

__all__ = [
    "AgentError",
    "_tenant_context",
    "approve_proposal",
    "edit_proposal",
    "reject_proposal",
    "run_pipeline",
]


def _rank(severity: str) -> int:
    return {"low": 0, "medium": 1, "high": 2, "critical": 3}.get(severity, 0)


def _breakdown(exception: dict[str, Any], evidence_ids: list[str], chain: list[dict[str, Any]],
               partner: dict[str, Any]) -> dict[str, float]:
    ambiguous = bool(exception.get("truth_ambiguous"))
    return {
        "evidence_strength": round(min(1.0, len(evidence_ids) / 8), 3),
        "rule_match_strength": BASE_CONFIDENCE.get(exception["type"], 0.8),
        "custody_chain_completeness": round(min(1.0, len(chain) / 4), 3),
        "partner_history_support": round(min(1.0, 0.4 + partner.get("exceptions", 0) * 0.05), 3),
        "ambiguity_penalty": 0.25 if ambiguous else 0.05,
    }


def _compact_exception(exception: dict[str, Any], shipment: dict[str, Any],
                       partner: dict[str, Any], findings: list[dict[str, Any]],
                       evidence_ids: list[str]) -> dict[str, Any]:
    """The only data the model sees: compact, tenant-scoped, no raw rows."""
    product = shipment.get("product") or {}
    source = shipment.get("source") or {}
    dest = shipment.get("destination") or {}
    # Token budget: lists of serials become counts, long strings are clipped.
    slim_detail: dict[str, Any] = {}
    for key, value in (exception.get("detail") or {}).items():
        if isinstance(value, list):
            slim_detail[key] = {"count": len(value), "sample": value[:2]}
        elif isinstance(value, str):
            slim_detail[key] = value[:180]
        else:
            slim_detail[key] = value
    return {
        "exception": {
            "id": exception["id"], "type": exception["type"],
            "severity": exception["severity"], "summary": exception["summary"],
            "subject": exception["subject"], "detected_at": exception["detected_at"],
            "detail": slim_detail,
        },
        "shipment": {
            "id": shipment["id"], "po": shipment.get("po_number"),
            "product": product.get("name"), "pack_size": product.get("pack_size"),
            "lot": shipment.get("lot_number"), "expiry": shipment.get("expiry_date"),
            "qty": shipment.get("expected_qty"),
            "source": source.get("name"), "source_gln": shipment.get("source_gln"),
            "destination": dest.get("name"), "destination_gln": shipment.get("dest_gln"),
            "ship_date": shipment.get("ship_date"), "receive_date": shipment.get("receive_date"),
        },
        "partner_history": {
            "name": (partner.get("partner") or {}).get("name"),
            "exceptions": partner.get("exceptions", 0),
            "by_type": partner.get("by_type", {}),
        },
        "deterministic_findings": [
            {"claim": item["claim"][:220], "evidence": item["evidence"][:4]} for item in findings[:6]
        ],
        "allowed_evidence_ids": evidence_ids[:12],
    }


def run_pipeline(
    conn: PgConnection,
    exception_id: str,
    ctx: TenantContext,
    llm: LLMClient | None = None,
    actor: str | None = None,
    allow_ai: bool = True,
    use_critic: bool = True,
) -> dict[str, Any]:
    started = time.perf_counter()
    run_id = f"RUN-{uuid.uuid4().hex[:10].upper()}"
    exception_row = one(conn, "SELECT * FROM exceptions WHERE id = ?", (exception_id,))
    if not exception_row:
        raise AgentError(f"exception {exception_id} not found")
    exception = {
        **exception_row,
        "detail": json.loads(exception_row["detail"]),
        "evidence": json.loads(exception_row["evidence"]),
    }
    tools = ToolLayer(conn, ctx)
    shipment = tools.get_shipment(exception["shipment_id"])
    if shipment is None:
        raise AgentError("exception is outside the caller's tenant scope")

    client = llm or LLMClient(conn=conn)
    if not allow_ai:
        client = LLMClient(conn=None)
        client.backend = "offline"
        client._key = ""

    steps: list[dict[str, Any]] = []
    overrides: list[str] = []
    usage = {"input_tokens": 0, "output_tokens": 0, "requests": 0, "cached": 0}
    run_started = now_iso()
    conn.execute(
        "INSERT INTO agent_runs (id, exception_id, model, backend, state, started_at, trace)"
        " VALUES (?,?,?,?,?,?,?)",
        (
            run_id, exception_id,
            (client.models()["reasoning"] if client.available else "deterministic-engine"),
            client.label, "running", run_started, "{}",
        ),
    )

    def trace(
        agent: str,
        step_type: str,
        status: str,
        input_summary: str,
        output_summary: str,
        *,
        payload: dict[str, Any] | None = None,
        model: str | None = None,
        meta: dict[str, Any] | None = None,
        latency_ms: int = 0,
        tool_name: str | None = None,
        tool_input: dict[str, Any] | None = None,
        tool_output: str | None = None,
    ) -> None:
        meta = meta or {}
        if meta:
            usage["input_tokens"] += int(meta.get("input_tokens") or 0)
            usage["output_tokens"] += int(meta.get("output_tokens") or 0)
            usage["requests"] += 0 if meta.get("cached") else 1
            usage["cached"] += 1 if meta.get("cached") else 0
        record_trace(
            conn, run_id=run_id, exception_id=exception_id, agent_name=agent,
            step_type=step_type, status=status, input_summary=input_summary,
            output_summary=output_summary, payload=payload, tool_name=tool_name,
            tool_input=tool_input, tool_output_summary=tool_output, model=model,
            input_tokens=int(meta.get("input_tokens") or 0),
            output_tokens=int(meta.get("output_tokens") or 0),
            latency_ms=latency_ms or int(meta.get("latency_ms") or 0),
        )
        steps.append({
            "agent": agent, "step_type": step_type, "status": status,
            "summary": output_summary, "input_summary": input_summary,
            "output": payload or {}, "model": model,
            "input_tokens": int(meta.get("input_tokens") or 0),
            "output_tokens": int(meta.get("output_tokens") or 0),
            "latency_ms": latency_ms or int(meta.get("latency_ms") or 0),
        })

    # 0. RULE — deterministic, always first, never model-assisted.
    trace(
        "rule-engine", "rule", "ok",
        f"{exception['type']} rule evaluated shipment {exception['shipment_id']}",
        exception["summary"],
        payload={"type": exception["type"], "severity": exception["severity"],
                 "suspect": bool(exception["suspect"]), "detector": "deterministic"},
    )

    # 1. TOOLS — typed and tenant-scoped, executed by backend code only.
    events = tools.get_events(exception["shipment_id"])
    docs = tools.get_commercial_docs(exception["shipment_id"])
    aggregation = tools.get_aggregation(exception["shipment_id"])
    product = tools.get_product_master(shipment["gtin"]) or {}
    partner_gln = shipment["source_gln"] if shipment["dest_tenant_id"] == ctx.tenant_id else shipment["dest_gln"]
    partner = tools.get_partner_history(partner_gln)
    chain = (
        tools.get_custody_chain(exception["subject"])
        if exception["subject"].startswith("urn:epc:id:sgtin:")
        else []
    )
    related = tools.get_related_exceptions(exception["shipment_id"])

    findings = investigate(tools, exception, shipment, events, docs, aggregation, chain, partner)["findings"]
    allowed_ids = set(tools.visible_event_ids(exception["shipment_id"]))
    for call in tools.calls:
        allowed_ids.update(call.event_ids)
    for call in tools.calls:
        trace(
            "tool-layer", "tool_call", "denied" if call.denied else "ok",
            f"{call.tool}({json.dumps(call.arguments, default=str)[:120]})",
            call.result_summary,
            tool_name=call.tool, tool_input=call.arguments, tool_output=call.result_summary,
        )
    evidence_ids = [event["id"] for event in events]
    compact = _compact_exception(exception, shipment, partner, findings, evidence_ids)

    # 2. TRIAGE
    triage_compact = {key: value for key, value in compact.items() if key != "deterministic_findings"}
    tri = triage_agent.run(client, exception=exception, shipment=shipment, compact=triage_compact)
    triage_out = tri["output"]
    trace(
        "Triage Agent", "agent", tri["status"],
        f"{exception['type']} / {exception['severity']} / tenant {ctx.tenant_id}",
        f"{triage_out['urgency']} urgency · suspect risk {triage_out['suspect_product_risk']}",
        payload=triage_out, model=(tri.get("meta") or {}).get("model"),
        meta=tri.get("meta"), latency_ms=(tri.get("meta") or {}).get("latency_ms", 0),
    )
    overrides.extend(tri.get("overrides", []))

    # 3. INVESTIGATOR
    baseline = resolve(exception, shipment, events, exception["detail"], chain, product, docs)
    breakdown = _breakdown(exception, evidence_ids, chain, partner)
    inv = investigator_agent.run(
        client, exception=exception, compact={**compact, "allowed_evidence_ids": evidence_ids[:12]},
        baseline=baseline, findings=findings, evidence_ids=evidence_ids,
        allowed_event_ids=allowed_ids,
    )
    investigation = inv["output"]
    trace(
        "Investigator Agent", "agent", inv["status"],
        f"{len(tools.calls)} tool calls · {len(evidence_ids)} visible events",
        investigation["investigation_summary"],
        payload=investigation, model=(inv.get("meta") or {}).get("model"),
        meta=inv.get("meta"), latency_ms=(inv.get("meta") or {}).get("latency_ms", 0),
    )
    overrides.extend(inv.get("overrides", []))

    # 4. PLANNER
    plan_input = {
        **{key: value for key, value in compact.items() if key != "deterministic_findings"},
        "triage": triage_out,
        "investigation": investigation,
        "allowed_actions": sorted({
            "REQUEST_CORRECTED_DATA", "REQUEST_CORRECTED_AGGREGATION", "QUARANTINE_AND_INVESTIGATE",
            "WAIT_FOR_DELAYED_DATA", "ESCALATE_SUSPECT_PRODUCT", "RECONCILE_QUANTITY",
            "REQUEST_DESTINATION_CORRECTION", "NO_ACTION_NEEDS_HUMAN_REVIEW",
        }),
        "deterministic_action": baseline["proposed_action"],
        "deterministic_confidence": baseline["confidence"],
        "suggested_breakdown": breakdown,
        "tenant_role": ctx.role,
        "caller": ctx.name,
        "counterparty": (partner.get("partner") or {}).get("name"),
        "suspect": exception["type"] in SUSPECT_TYPES,
        "allowed_evidence_ids": evidence_ids[:8],
        "dscsa_policy": (
            "Suspect product must be escalated; no release; corrective EPCIS events are drafts only; "
            "an analyst approves every regulated action."
        ),
    }
    planning = resolution_planner_agent.run(
        client, exception=exception, compact=plan_input, baseline=baseline, breakdown=breakdown,
    )
    plan = planning["output"]
    trace(
        "Resolution Planner Agent", "agent", planning["status"],
        f"{exception['type']} · suspect={plan_input['suspect']} · {len(allowed_ids)} allowed evidence ids",
        f"{plan['proposed_action']} · confidence {plan['confidence']:.2f} · {plan['root_cause'][:110]}",
        payload=plan, model=(planning.get("meta") or {}).get("model"),
        meta=planning.get("meta"), latency_ms=(planning.get("meta") or {}).get("latency_ms", 0),
    )
    overrides.extend(planning.get("overrides", []))

    # 5. CRITIC
    critic_input = {
        **{key: value for key, value in compact.items() if key != "deterministic_findings"},
        "triage": triage_out,
        "investigation": investigation,
        "proposal": {
            "root_cause": plan["root_cause"], "action": plan["proposed_action"],
            "confidence": plan["confidence"], "message": plan["draft_partner_message"],
            "evidence_event_ids": plan["evidence_event_ids"],
        },
        "evidence_ids": sorted(allowed_ids)[:12],
    }
    if use_critic:
        review = critic_agent.run(client, exception=exception, compact=critic_input)
        critic = review["output"]
        trace(
            "Red-Team Critic Agent", "agent", review["status"],
            "adversarial review of planner output",
            f"verdict {critic['critic_verdict']} · {len(critic['main_concerns'])} concerns",
            payload=critic, model=(review.get("meta") or {}).get("model"),
            meta=review.get("meta"), latency_ms=(review.get("meta") or {}).get("latency_ms", 0),
        )
    else:
        review = {"output": critic_agent.deterministic(exception), "meta": {}, "status": "skipped"}
        critic = review["output"]

    # 5b. Up to two planner revisions. Each revision is re-reviewed so the
    # final proposal never carries a stale "revise" verdict.
    revision_cycles = 0
    while critic["critic_verdict"] == "revise" and client.available and revision_cycles < 2:
        spent = usage["input_tokens"] + usage["output_tokens"]
        if spent >= config.RUN_TOKEN_BUDGET - config.BUDGET_PLANNER - config.BUDGET_CRITIC:
            overrides.append("critic revision skipped: token budget reached")
            break
        revised = resolution_planner_agent.run(
            client, exception=exception, compact=plan_input, baseline=baseline,
            breakdown=breakdown, revision=revision_cycles + 1,
            critic_concerns=critic["main_concerns"],
        )
        if revised["status"] != "ok":
            break
        plan = revised["output"]
        revision_cycles += 1
        overrides.append(f"critic revision applied (pass {revision_cycles})")
        trace(
            "Resolution Planner Agent", "agent", "ok",
            f"revision pass {revision_cycles} requested by critic",
            f"revised: {plan['proposed_action']} · confidence {plan['confidence']:.2f}",
            payload=plan, model=(revised.get("meta") or {}).get("model"),
            meta=revised.get("meta"), latency_ms=(revised.get("meta") or {}).get("latency_ms", 0),
        )
        critic_input = {
            **{key: value for key, value in compact.items() if key != "deterministic_findings"},
            "triage": triage_out,
            "investigation": investigation,
            "proposal": {
                "root_cause": plan["root_cause"], "action": plan["proposed_action"],
                "confidence": plan["confidence"], "message": plan["draft_partner_message"],
                "evidence_event_ids": plan["evidence_event_ids"],
            },
            "evidence_ids": sorted(allowed_ids)[:12],
            "revision": revision_cycles,
        }
        review = critic_agent.run(client, exception=exception, compact=critic_input)
        critic = review["output"]
        trace(
            "Red-Team Critic Agent", "agent", review["status"],
            f"revalidation after revision pass {revision_cycles}",
            f"verdict {critic['critic_verdict']} · {len(critic['main_concerns'])} concerns",
            payload=critic, model=(review.get("meta") or {}).get("model"),
            meta=review.get("meta"), latency_ms=(review.get("meta") or {}).get("latency_ms", 0),
        )

    # 6. GUARDRAIL — deterministic, after all AI output.
    guard_started = time.perf_counter()
    source_texts = [row["raw"] for row in conn.execute(
        "SELECT raw FROM events WHERE shipment_id = ?", (exception["shipment_id"],)
    )] + [exception["summary"], plan["draft_partner_message"]]
    internal_action = plan.get("internal_action") or resolution_planner_agent.map_action(
        plan["proposed_action"], baseline["proposed_action"]
    )
    guardrail = enforce(
        conn=conn,
        exception=exception,
        shipment=shipment,
        proposal={
            "proposed_action": internal_action,
            "evidence_event_ids": plan["evidence_event_ids"],
            "created_at": now_iso(),
            "confidence": plan["confidence"],
            "severity": triage_out["urgency"],
            "draft_partner_message": plan["draft_partner_message"],
            "root_cause": plan["root_cause"],
        },
        tenant_id=ctx.tenant_id,
        source_texts=source_texts,
        allowed_event_ids=allowed_ids,
        critic=critic,
    )
    overrides.extend(guardrail["overrides"])
    trace(
        "Guardrail", "guardrail", "passed" if guardrail["passed"] else "blocked",
        "deterministic policy validation after AI output",
        "; ".join(f"{c['control']} {'pass' if c['passed'] else 'fail'}" for c in guardrail["checks"]),
        payload=guardrail, latency_ms=int((time.perf_counter() - guard_started) * 1000),
    )

    # 6b. DETERMINISTIC ASSESSMENT — root cause kept separate from detection, and
    # every alternative action judged on its own evidence.
    assessment_result = assessment.assess(
        conn=conn,
        exception=exception,
        shipment=shipment,
        events=events,
        detail=exception["detail"],
        chain=chain,
        docs=docs,
        aggregation=aggregation,
        partner=partner,
        root_cause_code=baseline["root_cause_code"],
        final_action=guardrail["final_action"] or internal_action,
    )
    trace(
        "Alternative Assessment", "assessment", "ok",
        f"{exception['type']} · root cause {assessment_result['root_cause']['classification']}",
        ", ".join(f"{status} {count}" for status, count in assessment_result["status_counts"].items()),
        payload=assessment_result,
    )

    # 7. DRAFT CORRECTIVE EPCIS (never committed) and human approval gate.
    draft = _draft_correction(tools, exception, shipment, plan, events)
    final_action = guardrail["final_action"]
    if final_action not in ALLOWED_ACTIONS:
        guardrail["passed"] = False
    critic_blocked = critic["critic_verdict"] == "block"
    if guardrail["passed"] and not critic_blocked:
        status = "pending"
    elif critic_blocked:
        status = "needs_human_manual_review"
    else:
        status = "blocked"
    trace(
        "Human Approval", "approval", "awaiting_human",
        "proposal persisted for analyst decision",
        "nothing is released or committed until a human approves"
        if guardrail["passed"] else "guardrail or critic blocked auto-proposal; manual review required",
        payload={"requires_approval": True, "deadline": guardrail["deadline"], "status": status},
    )

    confidence = plan["confidence"] if guardrail["passed"] else min(plan["confidence"], 0.5)
    created_at = now_iso()
    conn.execute(
        "UPDATE proposals SET status = 'superseded' WHERE exception_id = ? AND status IN ('pending','blocked','needs_human_manual_review')",
        (exception_id,),
    )
    proposal_id = f"PRO-{uuid.uuid4().hex[:10].upper()}"
    conn.execute(
        "INSERT INTO proposals (id, exception_id, run_id, root_cause, root_cause_code, confidence,"
        " proposed_action, evidence_event_ids, draft_partner_message, draft_corrective_event,"
        " requires_approval, status, guardrail, created_at, confidence_breakdown, critic, agent_meta)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            proposal_id, exception_id, run_id, plan["root_cause"], baseline["root_cause_code"],
            confidence, final_action or internal_action,
            json.dumps(plan["evidence_event_ids"]),
            plan["draft_partner_message"], json.dumps(draft),
            True, status, json.dumps(guardrail), created_at,
            json.dumps(plan.get("confidence_breakdown") or breakdown),
            json.dumps({**critic, "status": review["status"]}),
            json.dumps({
                "backend": client.label, "requests": usage["requests"], "cached": usage["cached"],
                "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
                "overrides": overrides, "assessment": assessment_result,
                "revision_cycles": revision_cycles,
            }),
        ),
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    conn.execute(
        "UPDATE agent_runs SET model = ?, backend = ?, state = ?, finished_at = ?,"
        " input_tokens = ?, output_tokens = ?, latency_ms = ?, trace = ? WHERE id = ?",
        (
            (client.models()["reasoning"] if client.available else "deterministic-engine"),
            client.label, "awaiting_approval" if status == "pending" else status,
            now_iso(), usage["input_tokens"], usage["output_tokens"], latency_ms,
            json.dumps({
                "steps": steps, "tool_calls": tools.manifest(), "overrides": overrides,
                "agent_meta": {"requests": usage["requests"], "cached": usage["cached"]},
                "narrative_source": "groq" if client.available else "deterministic",
            }),
            run_id,
        ),
    )
    exception_status = "awaiting_approval" if status == "pending" else "needs_human"
    conn.execute(
        "UPDATE exceptions SET status = ?, updated_at = ? WHERE id = ?",
        (exception_status, now_iso(), exception_id),
    )
    append_audit(
        conn,
        actor=actor or f"agent:{ctx.tenant_id}",
        action="agent.run",
        entity_type="exception",
        entity_id=exception_id,
        payload={
            "run_id": run_id, "proposal_id": proposal_id, "action": final_action,
            "root_cause_code": baseline["root_cause_code"],
            "guardrail_passed": guardrail["passed"], "critic_verdict": critic["critic_verdict"],
            "overrides": overrides, "latency_ms": latency_ms,
            "llm_backend": client.label, "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
        },
        tenant_id=ctx.tenant_id,
    )
    append_audit(
        conn,
        actor="guardrail",
        action="proposal.created",
        entity_type="proposal",
        entity_id=proposal_id,
        payload={"exception_id": exception_id, "checks": [
            {"control": item["control"], "passed": item["passed"]} for item in guardrail["checks"]
        ]},
        tenant_id=ctx.tenant_id,
    )
    conn.commit()

    return {
        "run_id": run_id,
        "proposal_id": proposal_id,
        "latency_ms": latency_ms,
        "guardrail": guardrail,
        "steps": steps,
        "agent_meta": {
            "backend": client.label, "requests": usage["requests"], "cached": usage["cached"],
            "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
            "overrides": overrides,
        },
        "proposal": {
            "id": proposal_id,
            "exception_id": exception_id,
            "root_cause": plan["root_cause"],
            "root_cause_code": baseline["root_cause_code"],
            "confidence": confidence,
            "confidence_breakdown": plan.get("confidence_breakdown") or breakdown,
            "proposed_action": final_action or internal_action,
            "draft_partner_message": plan["draft_partner_message"],
            "draft_corrective_event": draft,
            "evidence_event_ids": plan["evidence_event_ids"],
            "critic": critic,
            "root_cause_analysis": assessment_result["root_cause"],
            "exception_detection": assessment_result["exception_detection"],
            "alternative_actions": assessment_result["alternative_actions"],
            "status_counts": assessment_result["status_counts"],
            "status": status,
            "requires_approval": True,
            "created_at": created_at,
            "guardrail": guardrail,
        },
    }
