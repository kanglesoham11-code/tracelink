import sqlite3

import pytest

from app.db import db, reset_db
from app.gs1 import (
    IdentifierError,
    gtin_check_digit,
    make_gtin,
    make_sgtin,
    parse_sgtin,
    validate_gtin,
)
from app.rules import detect_all, epc_index, load_bundles
from app.simulator import Simulator, seed


def test_gtin_check_digit_and_roundtrip():
    gtin = make_gtin("614141", "100121", "3")
    assert len(gtin) == 14
    assert validate_gtin(gtin)
    assert gtin[13] == str(gtin_check_digit(gtin[:13]))
    assert not validate_gtin(gtin[:13] + str((int(gtin[13]) + 1) % 10))


def test_sgtin_parses_to_its_gtin():
    sgtin = make_sgtin("614141", "3100121", 42)
    parsed = parse_sgtin(sgtin)
    assert parsed.company_prefix == "614141"
    assert parsed.item_ref == "3100121"
    assert parsed.serial == "42"
    assert validate_gtin(parsed.gtin)


def test_malformed_identifiers_are_rejected():
    with pytest.raises(IdentifierError):
        parse_sgtin("urn:epc:id:sgtin:614141.3100121")
    with pytest.raises(IdentifierError):
        parse_sgtin("not-an-epc")
    with pytest.raises(IdentifierError):
        gtin_check_digit("123")


def test_fault_rate_and_labels(seeded):
    with db() as conn:
        shipments = conn.execute("SELECT COUNT(*) FROM shipments").fetchone()[0]
        faults = conn.execute("SELECT COUNT(*) FROM faults").fetchone()[0]
        labelled = conn.execute("SELECT COUNT(*) FROM faults WHERE root_cause_code != ''").fetchone()[0]
        ambiguous = conn.execute("SELECT COUNT(*) FROM faults WHERE ambiguous = 1").fetchone()[0]
    assert shipments == 320
    assert 0.03 <= faults / shipments <= 0.14, faults / shipments
    assert labelled == faults
    assert ambiguous <= faults


def test_generation_is_deterministic_and_causal(tmp_path, monkeypatch):
    import app.db as dbmod

    monkeypatch.setattr(dbmod, "DB_PATH", tmp_path / "determinism.db")
    dbmod.init_db()
    from datetime import datetime, timezone

    anchor = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
    with db() as conn:
        seed(conn, shipments=40, seed_value=99, now=anchor)
        first = [tuple(row) for row in conn.execute("SELECT id, event_time, record_time FROM events ORDER BY id")]
        reset_db(conn)
        seed(conn, shipments=40, seed_value=99, now=anchor)
        second = [tuple(row) for row in conn.execute("SELECT id, event_time, record_time FROM events ORDER BY id")]
        assert first == second

        # Every receiving event must not precede its shipment's shipping event.
        rows = conn.execute(
            "SELECT v.biz_step, v.event_time, v.shipment_id FROM events v"
            " WHERE v.biz_step IN ('shipping','receiving') AND v.type = 'ObjectEvent'"
        ).fetchall()
        by_shipment: dict[str, dict[str, str]] = {}
        for step, event_time, shipment_id in rows:
            by_shipment.setdefault(shipment_id, {})[step] = event_time
        for steps in by_shipment.values():
            if "shipping" in steps and "receiving" in steps:
                assert steps["shipping"] <= steps["receiving"]


def test_clean_shipment_creates_no_exception(seeded):
    with db() as conn:
        before = conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0]
        sim = Simulator(conn, seed=1234)
        sim.seed_static()
        faults = sim.generate_shipment(0, fault_rate=0.0)
        assert faults == []
        shipment_id = conn.execute("SELECT id FROM shipments ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        detect_all(conn, load_bundles(conn))
        after = conn.execute("SELECT COUNT(*) FROM exceptions WHERE shipment_id = ?", (shipment_id,)).fetchone()
        assert after[0] == 0


def test_reingestion_is_idempotent(seeded):
    with db() as conn:
        before = conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0]
        detect_all(conn, load_bundles(conn))
        detect_all(conn, load_bundles(conn))
        after = conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0]
    assert before == after
