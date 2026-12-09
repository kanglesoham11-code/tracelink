import pytest

from app.db import db
from app.rules import TYPE_META, detect_all, detection_report, load_bundles
from app.simulator import Simulator


def test_detection_recall_and_precision(seeded):
    with db() as conn:
        report = detection_report(conn)
    assert report["recall"] >= 0.99, report
    assert report["precision"] >= 0.97, report
    assert report["false_negative"] == 0


@pytest.mark.parametrize("code", list(TYPE_META))
def test_each_rule_fires_on_its_injected_defect(seeded, code):
    with db() as conn:
        sim = Simulator(conn, seed=7)
        sim.seed_static()
        # Establish prior shipments across every product so a forced E5 has something to duplicate.
        for _ in range(12):
            sim.generate_shipment(0, fault_rate=0.0)
        shipment_id = None
        for _ in range(24):
            faults = sim.generate_shipment(0, forced_fault=code)
            if faults and faults[0]["exception_type"] == code:
                shipment_id = faults[0]["shipment_id"]
                break
        assert shipment_id, f"could not generate a {code} defect"
        detect_all(conn, load_bundles(conn))
        row = conn.execute(
            "SELECT id, suspect FROM exceptions WHERE shipment_id = ? AND type = ?",
            (shipment_id, code),
        ).fetchone()
        assert row is not None, f"{code} was not detected"
        if TYPE_META[code]["suspect"]:
            assert row["suspect"] == 1


def test_rule_does_not_flag_a_clean_shipment(seeded):
    with db() as conn:
        sim = Simulator(conn, seed=555)
        sim.seed_static()
        assert sim.generate_shipment(0, fault_rate=0.0) == []
        shipment_id = conn.execute("SELECT id FROM shipments ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        detect_all(conn, load_bundles(conn))
        count = conn.execute(
            "SELECT COUNT(*) FROM exceptions WHERE shipment_id = ?", (shipment_id,)
        ).fetchone()[0]
    assert count == 0
