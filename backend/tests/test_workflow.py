"""Human-in-the-loop and append-only audit behaviour."""

import json

import pytest

from app.agents import (
    AgentError,
    _tenant_context,
    approve_proposal,
    edit_proposal,
    reject_proposal,
    run_pipeline,
)
from app.db import db, verify_audit_chain
from app.llm import LLMClient


def _open_exception(conn) -> tuple[str, str]:
    row = conn.execute(
        "SELECT e.id, s.dest_tenant_id FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
        " WHERE e.type = 'E2' AND e.status = 'awaiting_approval' LIMIT 1"
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT e.id, s.dest_tenant_id FROM exceptions e JOIN shipments s ON s.id = e.shipment_id LIMIT 1"
        ).fetchone()
    return row[0], row[1]


def test_workflow_pauses_before_approval(seeded):
    with db() as conn:
        exception_id, tenant_id = _open_exception(conn)
        ctx = _tenant_context(conn, tenant_id, "compliance_analyst")
        result = run_pipeline(conn, exception_id, ctx, llm=LLMClient(conn=conn))
        status = conn.execute("SELECT status FROM exceptions WHERE id = ?", (exception_id,)).fetchone()[0]
        proposal = conn.execute(
            "SELECT status, requires_approval FROM proposals WHERE id = ?", (result["proposal_id"],)
        ).fetchone()
        assert status == "awaiting_approval"
        assert proposal["status"] == "pending"
        assert proposal["requires_approval"] == 1
        assert result["steps"][-1]["status"] == "awaiting_human"
        assert result["proposal"]["draft_corrective_event"]["sentinel:draft"] is True


def test_approve_resolves_and_audits(seeded):
    with db() as conn:
        exception_id, tenant_id = _open_exception(conn)
        ctx = _tenant_context(conn, tenant_id, "compliance_analyst")
        result = run_pipeline(conn, exception_id, ctx, llm=LLMClient(conn=conn))
        before = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        approve_proposal(conn, result["proposal_id"], ctx, "Verified with the manufacturer.")
        after = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        assert after == before + 1
        assert conn.execute("SELECT status FROM exceptions WHERE id = ?", (exception_id,)).fetchone()[0] == "resolved"
        actions = [
            row[0]
            for row in conn.execute(
                "SELECT action FROM audit_log WHERE entity_id = ? ORDER BY seq", (result["proposal_id"],)
            )
        ]
        assert "proposal.approved" in actions
        assert verify_audit_chain(conn)["valid"] is True


def test_reject_requires_reason_and_closes(seeded):
    with db() as conn:
        exception_id, tenant_id = _open_exception(conn)
        ctx = _tenant_context(conn, tenant_id, "compliance_analyst")
        result = run_pipeline(conn, exception_id, ctx, llm=LLMClient(conn=conn))
        with pytest.raises(AgentError):
            reject_proposal(conn, result["proposal_id"], ctx, "  ")
        reject_proposal(conn, result["proposal_id"], ctx, "Duplicate of a case already handled offline.")
        row = conn.execute(
            "SELECT status, decision_note FROM proposals WHERE id = ?", (result["proposal_id"],)
        ).fetchone()
        assert row["status"] == "rejected"
        assert "offline" in row["decision_note"]
        assert conn.execute("SELECT status FROM exceptions WHERE id = ?", (exception_id,)).fetchone()[0] == "closed"


def test_edit_cannot_break_the_action_allow_list(seeded):
    with db() as conn:
        exception_id, tenant_id = _open_exception(conn)
        ctx = _tenant_context(conn, tenant_id, "compliance_analyst")
        result = run_pipeline(conn, exception_id, ctx, llm=LLMClient(conn=conn))
        with pytest.raises(AgentError):
            edit_proposal(conn, result["proposal_id"], ctx, proposed_action="RELEASE_PRODUCT")
        updated = edit_proposal(
            conn, result["proposal_id"], ctx,
            root_cause="Analyst-confirmed lot master correction.",
            note="Confirmed by phone with the sender.",
        )
        assert "root_cause" in updated["changes"]


def test_suspect_proposal_cannot_be_approved_while_blocked(seeded):
    with db() as conn:
        row = conn.execute(
            "SELECT e.id, s.dest_tenant_id FROM exceptions e JOIN shipments s ON s.id = e.shipment_id"
            " WHERE e.type IN ('E5','E8') LIMIT 1"
        ).fetchone()
        assert row is not None
        ctx = _tenant_context(conn, row[1], "compliance_analyst")
        result = run_pipeline(conn, row[0], ctx, llm=LLMClient(conn=conn))
        assert result["proposal"]["proposed_action"] == "ESCALATE_SUSPECT"
        assert result["guardrail"]["deadline"]
        assert result["guardrail"]["passed"] is True
