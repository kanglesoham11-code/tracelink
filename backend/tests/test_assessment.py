"""Deterministic assessment regression tests.

These tests cover the separation the product depends on:

* the exception is confirmed by a rule, but the root cause may stay unproven;
* every alternative action gets its own status from real evidence;
* a mandatory E5/E8 escalation cannot be replaced;
* EXC-00073 keeps SHP-00880 as the current shipment and only uses SHP-00554
  when the same serial is verified there.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.agents import _tenant_context, run_pipeline
from app.agents import assessment
from app.custody import container_tree, custody_chain
from app.db import db, one
from app.tools import TenantContext, ToolLayer, is_event_visible

STATUSES = {
    "RECOMMENDED",
    "CONDITIONALLY_RECOMMENDED",
    "NOT_RECOMMENDED",
    "INSUFFICIENT_EVIDENCE",
    "BLOCKED_BY_POLICY",
}


def _context(conn, exception_id: str) -> tuple[dict, TenantContext, dict]:
    row = one(conn, "SELECT * FROM exceptions WHERE id = ?", (exception_id,))
    shipment = one(conn, "SELECT * FROM shipments WHERE id = ?", (row["shipment_id"],))
    ctx = _tenant_context(conn, shipment["dest_tenant_id"], "compliance_analyst")
    exception = {**dict(row), "detail": json.loads(row["detail"])}
    return exception, ctx, shipment


def _assess(conn, exception_id: str) -> tuple[dict, dict]:
    exception, ctx, _ = _context(conn, exception_id)
    tools = ToolLayer(conn, ctx)
    shipment = tools.get_shipment(exception["shipment_id"]) or {}
    events = tools.get_events(exception["shipment_id"])
    docs = tools.get_commercial_docs(exception["shipment_id"])
    aggregation = tools.get_aggregation(exception["shipment_id"])
    chain = (
        tools.get_custody_chain(exception["subject"])
        if exception["subject"].startswith("urn:epc:id:sgtin:")
        else []
    )
    partner = tools.get_partner_history(
        shipment["source_gln"] if shipment["dest_tenant_id"] == ctx.tenant_id else shipment["dest_gln"]
    )
    result = assessment.assess(
        conn=conn,
        exception=exception,
        shipment=shipment,
        events=events,
        detail=exception["detail"],
        chain=chain,
        docs=docs,
        aggregation=aggregation,
        partner=partner,
        root_cause_code=None,
        final_action="ESCALATE_SUSPECT" if exception["type"] in ("E5", "E8") else None,
    )
    return exception, result


def _one_per_type(conn) -> dict[str, str]:
    found: dict[str, str] = {}
    for row in conn.execute(
        "SELECT id, type FROM exceptions WHERE status NOT IN ('resolved','closed') ORDER BY id"
    ):
        found.setdefault(row["type"], row["id"])
    return found


def test_seeded_types_get_independent_alternative_statuses(seeded):
    with db() as conn:
        cases = _one_per_type(conn)
        assert len(cases) >= 5
        seen_statuses: set[str] = set()
        for code, exception_id in cases.items():
            _, result = _assess(conn, exception_id)
            items = result["alternative_actions"]
            assert items, code
            statuses = {item["status"] for item in items}
            assert statuses <= STATUSES
            # No case may label every alternative NOT_RECOMMENDED.
            assert statuses != {"NOT_RECOMMENDED"}, (code, items)
            assert "RECOMMENDED" in statuses or "INSUFFICIENT_EVIDENCE" in statuses, code
            seen_statuses |= statuses
        assert {"RECOMMENDED", "CONDITIONALLY_RECOMMENDED"} <= seen_statuses


DETAILS = {
    "E1": {},
    "E2": {"epcis_lot": "L1", "asn_lot": "L2"},
    "E3": {"epcis_expiry": "2028-01-01", "asn_expiry": "2028-02-01"},
    "E4": {"missing_on_receipt": ["child-1"]},
    "E5": {"shipments": ["SHP-1", "SHP-2"], "sgtin": "urn:epc:id:sgtin:1.2.3"},
    "E6": {"late_by_seconds": 3600},
    "E7": {"age_hours": 72},
    "E8": {},
    "E9": {"destination_on_event": "gln-a", "expected_destination": "gln-b"},
    "E10": {"shipped_qty": 10, "asn_qty": 12},
}


def _synthetic_events(code: str) -> list[dict]:
    events = [{
        "id": "EVT-SHIP", "type": "ObjectEvent", "step": "shipping",
        "event_time": "2026-12-01T00:00:00Z", "record_time": "2026-12-01T00:00:00Z",
    }]
    if code != "E7":
        events.append({
            "id": "EVT-RECV", "type": "ObjectEvent", "step": "receiving",
            "event_time": "2026-12-02T00:00:00Z", "record_time": "2026-12-02T00:00:00Z",
        })
    return events


@pytest.mark.parametrize("code", sorted(DETAILS))
def test_all_ten_types_have_a_valid_assessment(seeded, code):
    with db() as conn:
        exception = {
            "id": "EXC-TEST", "type": code, "severity": "medium",
            "suspect": code in ("E5", "E8"), "subject": "urn:epc:id:sgtin:1.2.3",
            "summary": "synthetic", "shipment_id": "SHP-1",
        }
        shipment = {
            "id": "SHP-1", "source_gln": "gln-a", "dest_gln": "gln-b",
            "source_tenant_id": "t-source", "dest_tenant_id": "t-dest",
        }
        final_action = "ESCALATE_SUSPECT" if code in ("E5", "E8") else None
        items = assessment.alternative_actions(
            conn=conn, exception=exception, shipment=shipment,
            events=_synthetic_events(code), detail=DETAILS[code], chain=[],
            docs={"line": {"qty": 12}} if code == "E10" else None,
            aggregation=[], partner={}, final_action=final_action,
        )
        assert items, code
        statuses = {item["status"] for item in items}
        assert statuses <= STATUSES
        assert statuses != {"NOT_RECOMMENDED"}, (code, items)
        assert any(item["reasoning"] for item in items)
        if code in ("E5", "E8"):
            escalation = next(item for item in items if item["action"] == "ESCALATE_SUSPECT")
            assert escalation["status"] == "RECOMMENDED"
            assert escalation["mandatory"] is True
            assert any(item["status"] == "BLOCKED_BY_POLICY" for item in items)


def test_e5_mandatory_escalation_cannot_be_replaced(seeded):
    with db() as conn:
        exception_id = _one_per_type(conn)["E5"]
        exception, result = _assess(conn, exception_id)
        items = {item["action"]: item for item in result["alternative_actions"]}
        escalation = items["ESCALATE_SUSPECT"]
        assert escalation["status"] == "RECOMMENDED"
        assert escalation["mandatory"] is True
        for action in ("WAIT_FOR_TRANSMISSION", "REQUEST_CORRECTED_LOT_DATA"):
            if action in items:
                assert items[action]["status"] == "BLOCKED_BY_POLICY", action
        # Detection is confirmed; counterfeit activity is never a confirmed cause.
        assert result["exception_detection"]["classification"] == "CONFIRMED"
        assert result["root_cause"]["classification"] in ("PROBABLE", "POSSIBLE", "UNKNOWN")
        assert "counterfeit" not in result["root_cause"]["statement"].lower() or (
            "not proven" in result["root_cause"]["statement"].lower()
        )
        assert exception["shipment_id"]


def test_alternative_status_depends_on_case_evidence(seeded):
    with db() as conn:
        rows = conn.execute(
            "SELECT id, detail FROM exceptions WHERE type = 'E6'"
            " AND status NOT IN ('resolved','closed')"
        ).fetchall()
        late = [row["id"] for row in rows if json.loads(row["detail"]).get("late_by_seconds")]
        missing = [row["id"] for row in rows if not json.loads(row["detail"]).get("late_by_seconds")]
        if not late or not missing:
            pytest.skip("seed does not contain both late and missing E6 variants")
        _, late_result = _assess(conn, late[0])
        _, missing_result = _assess(conn, missing[0])
        late_status = {item["action"]: item["status"] for item in late_result["alternative_actions"]}
        missing_status = {item["action"]: item["status"] for item in missing_result["alternative_actions"]}
        assert late_status["WAIT_FOR_TRANSMISSION"] != missing_status["WAIT_FOR_TRANSMISSION"]
        assert missing_status["REQUEST_MISSING_SHIPPING_DATA"] == "RECOMMENDED"


def test_pipeline_persists_assessment_and_does_not_claim_executed_actions(seeded):
    with db() as conn:
        row = conn.execute(
            "SELECT id, shipment_id FROM exceptions WHERE type = 'E5'"
            " AND status NOT IN ('resolved','closed') LIMIT 1"
        ).fetchone()
        exception_id, _, _ = _context(conn, row["id"])
        ctx = _tenant_context(conn, one(conn, "SELECT dest_tenant_id FROM shipments WHERE id = ?",
                                        (row["shipment_id"],))["dest_tenant_id"], "compliance_analyst")
        result = run_pipeline(conn, row["id"], ctx, llm=None, actor="test", allow_ai=False)
        proposal = result["proposal"]
        assert proposal["alternative_actions"]
        assert proposal["root_cause_analysis"]["classification"] in ("PROBABLE", "POSSIBLE", "UNKNOWN")
        assert proposal["status_counts"]["RECOMMENDED"] >= 1
        message = proposal["draft_partner_message"].lower()
        for completed_claim in (
            "are quarantined",
            "is quarantined",
            "has been opened",
            "holds have been",
        ):
            assert completed_claim not in message
        assert proposal["status"] in ("pending", "blocked", "needs_human_manual_review")
        assert result["guardrail"]["final_action"] == "ESCALATE_SUSPECT"


LIVE_DB = Path(__file__).resolve().parents[1] / "sentinel.db"


@pytest.mark.skipif(not LIVE_DB.exists(), reason="live Sentinel database is not present")
def test_exc_00073_regression_on_live_database():
    """EXC-00073: E5, SHP-00880, serial 614141.3100426.337.

    SHP-00554 is only usable because the same serial is verified there. The
    current shipment stays SHP-00880, and escalation stays mandatory.
    """
    conn = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        row = one(conn, "SELECT * FROM exceptions WHERE id = 'EXC-00073'")
        assert row is not None, "EXC-00073 is missing from the live database"
        assert row["type"] == "E5"
        assert row["shipment_id"] == "SHP-00880"
        assert row["subject"] == "urn:epc:id:sgtin:614141.3100426.337"
        detail = json.loads(row["detail"])
        assert "SHP-00554" in detail["shipments"]
        verified = assessment._serial_shipments(conn, row["subject"])
        assert "SHP-00554" in verified
        assert "SHP-00880" in verified

        exception, ctx, shipment = _context(conn, "EXC-00073")
        # Read-only: no tool layer, because it writes audit rows.
        events: list[dict] = []
        for event in conn.execute(
            "SELECT * FROM events WHERE shipment_id = ? ORDER BY event_time", ("SHP-00880",)
        ):
            raw = json.loads(event["raw"])
            events.append({**dict(event), "step": (raw.get("bizStep") or "").split(":")[-1]})
        line = one(conn, "SELECT * FROM transaction_lines WHERE shipment_id = ?", ("SHP-00880",))
        chain = [
            hop for hop in custody_chain(conn, exception["subject"])
            if is_event_visible(conn, hop["event_id"], ctx.tenant_id)
        ]
        result = assessment.assess(
            conn=conn,
            exception=exception,
            shipment=shipment,
            events=events,
            detail=exception["detail"],
            chain=chain,
            docs={"line": dict(line) if line else None},
            aggregation=container_tree(conn, "SHP-00880"),
            partner={"partner": None, "exceptions": 0, "by_type": {}},
            root_cause_code="POSSIBLE_COUNTERFEIT",
            final_action="ESCALATE_SUSPECT",
        )
        items = {item["action"]: item for item in result["alternative_actions"]}
        assert items["ESCALATE_SUSPECT"]["status"] == "RECOMMENDED"
        assert items["WAIT_FOR_TRANSMISSION"]["status"] == "BLOCKED_BY_POLICY"
        assert result["root_cause"]["classification"] != "CONFIRMED"
        assert "counterfeit" not in result["root_cause"]["statement"].lower() or (
            "not proven" in result["root_cause"]["statement"].lower()
        )
        # A shipment that does not contain the serial may not count as related.
        assert "SHP-00000" not in assessment._serial_shipments(conn, row["subject"])
    finally:
        conn.close()
