"""Synthetic DSCSA trading network: EPCIS 2.0 event generation with ground-truth faults.

There is no lawful, labelled corpus of real serialized pharmaceutical data, so
Sentinel generates its own. Every injected defect is written to ``faults`` with a
root-cause code, which is what makes the evaluation harness meaningful: detection
and resolution are scored against labels the agents never see.

Determinism is a hard requirement. The same seed produces byte-identical rows so
demos, CI and the eval report can be replayed.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

from .db import PgConnection, now_iso
from .gs1 import make_gtin, make_sgtin, make_sgln, make_sscc

# --------------------------------------------------------------------------- network


@dataclass(frozen=True)
class Tenant:
    id: str
    name: str
    prefix: str
    gln: str
    type: str


def _build_network() -> tuple[list[Tenant], list[Tenant], list[Tenant]]:
    mfrs = [
        Tenant("tn-northwind", "Northwind Biologics", "614141", make_sgln("614141", "00100", 1), "manufacturer"),
        Tenant("tn-helix", "Helix Therapeutics", "863945", make_sgln("863945", "00100", 2), "manufacturer"),
        Tenant("tn-arcadia", "Arcadia Pharma", "086110", make_sgln("086110", "00100", 3), "manufacturer"),
    ]
    wholesaler = Tenant(
        "tn-meridian", "Meridian Health Distribution", "724139", make_sgln("724139", "00042", 4), "wholesaler"
    )
    pharmacies = [
        Tenant("tn-riverbend", "Riverbend Pharmacy", "512345", make_sgln("512345", "00110", 5), "pharmacy"),
        Tenant("tn-lakeside", "Lakeside Apothecary", "035260", make_sgln("035260", "00110", 6), "pharmacy"),
        Tenant("tn-oakhollow", "Oak Hollow Drug", "112233", make_sgln("112233", "00110", 7), "pharmacy"),
        Tenant("tn-summit", "Summit Community Rx", "445566", make_sgln("445566", "00110", 8), "pharmacy"),
        Tenant("tn-stfrancis", "St. Francis Hospital Pharmacy", "778899", make_sgln("778899", "00220", 9), "pharmacy"),
        Tenant("tn-carepoint", "CarePoint Infusion Center", "223344", make_sgln("223344", "00220", 10), "pharmacy"),
    ]
    return mfrs, [wholesaler], pharmacies


MFRS, WHOLESALERS, PHARMACIES = _build_network()
ALL_TENANTS: list[Tenant] = [*MFRS, *WHOLESALERS, *PHARMACIES]
WHOLESALER = WHOLESALERS[0]

# name, ndc, pack size, strength, item reference (6 digits), manufacturer index
PRODUCTS = [
    ("Semaglutide Injection 1 mg", "0169-4121-13", 6, "1 mg/0.5 mL", "100121", 0),
    ("Adalimumab Solution 40 mg", "0169-4330-02", 6, "40 mg/0.8 mL", "100208", 0),
    ("Insulin Glargine 100 U/mL", "0169-5512-10", 12, "100 U/mL", "100317", 0),
    ("Etanercept Injection 25 mg", "0169-6089-04", 6, "25 mg/0.5 mL", "100426", 0),
    ("Pembrolizumab Infusion 100 mg", "0863-1190-01", 6, "100 mg/4 mL", "200117", 1),
    ("Nivolumab Injection 40 mg", "0863-2204-03", 6, "40 mg/4 mL", "200229", 1),
    ("Bevacizumab Infusion 100 mg", "0863-3340-01", 6, "100 mg/4 mL", "200331", 1),
    ("Rituximab Infusion 100 mg", "0863-4412-02", 12, "100 mg/10 mL", "200448", 1),
    ("Somatropin 5 mg Cartridge", "0086-1120-07", 6, "5 mg/1.5 mL", "300105", 2),
    ("Teriparatide 250 mcg/mL", "0086-2288-03", 6, "250 mcg/mL", "300216", 2),
    ("Enoxaparin 40 mg/0.4 mL", "0086-3391-12", 12, "40 mg/0.4 mL", "300322", 2),
    ("Filgrastim 300 mcg/mL", "0086-4470-01", 6, "300 mcg/mL", "300411", 2),
]

EXCEPTION_TYPES = ["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9", "E10"]
FAULT_MIX = [
    ("E2", 20), ("E4", 18), ("E6", 16), ("E1", 12), ("E10", 10),
    ("E9", 8), ("E3", 6), ("E7", 4), ("E5", 3), ("E8", 3),
]


def _weighted_type(rng: random.Random) -> str:
    total = sum(weight for _, weight in FAULT_MIX)
    pick = rng.uniform(0, total)
    upto = 0.0
    for code, weight in FAULT_MIX:
        upto += weight
        if pick <= upto:
            return code
    return FAULT_MIX[-1][0]


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class Simulator:
    """Generates a network snapshot and writes it in one transaction."""

    def __init__(self, conn: PgConnection, seed: int = 42, now: datetime | None = None) -> None:
        self.conn = conn
        self.rng = random.Random(seed)
        self.seed = seed
        self.now = now or datetime.now(timezone.utc)
        # Continue identifier sequences from whatever is already persisted.
        self.event_seq = int(
            (
                conn.execute(
                    "SELECT COALESCE(MAX(CAST(SUBSTR(id, 5) AS INTEGER)), 0) FROM events"
                    " WHERE id ~ '^EVT-[0-9]{7}$'"
                ).fetchone()
                or [0]
            )[0]
        )
        self.shipment_seq = int(
            (
                conn.execute(
                    "SELECT COALESCE(MAX(CAST(SUBSTR(id, 5) AS INTEGER)), 0) FROM shipments"
                    " WHERE id ~ '^SHP-[0-9]{5}$'"
                ).fetchone()
                or [0]
            )[0]
        )
        self._serial_seq: dict[str, int] = {}
        self._lot_cache: dict[str, list[str]] = {}
        self._prior_serials: dict[str, list[dict]] = {}

    # ------------------------------------------------------------------ helpers
    def _eid(self) -> str:
        self.event_seq += 1
        return f"EVT-{self.event_seq:07d}"

    def _insert_event(
        self,
        *,
        type: str,
        event_time: datetime,
        record_time: datetime,
        tenant: Tenant,
        shipment_id: str | None,
        biz_step: str,
        disposition: str | None = None,
        action: str | None = None,
        epc_list: Iterable[str] = (),
        parent_id: str | None = None,
        child_epcs: Iterable[str] = (),
        source: Tenant | None = None,
        destination_gln: str | None = None,
        biz_transactions: list[dict] | None = None,
        location_gln: str | None = None,
        extra: dict | None = None,
    ) -> str:
        eid = self._eid()
        epcs = list(epc_list)
        children = list(child_epcs)
        doc: dict = {
            "@context": ["https://ref.gs1.org/standards/epcis/2.0.0/epcis-context.jsonld"],
            "type": type,
            "eventTime": _iso(event_time),
            "recordTime": _iso(record_time),
            "eventTimeZoneOffset": "+00:00",
            "bizStep": f"urn:epcglobal:cbv:bizstep:{biz_step}",
        }
        if action:
            doc["action"] = action
        if disposition:
            doc["disposition"] = f"urn:epcglobal:cbv:disp:{disposition}"
        if epcs:
            doc["epcList"] = epcs
        if parent_id:
            doc["parentID"] = parent_id
        if children:
            doc["childEPCs"] = children
        if biz_transactions:
            doc["bizTransactionList"] = biz_transactions
        doc["readPoint"] = {"id": location_gln or tenant.gln}
        doc["bizLocation"] = {"id": location_gln or tenant.gln}
        if source is not None:
            doc["sourceList"] = [{"type": "urn:epcglobal:cbv:sdt:owning_party", "id": source.gln}]
        if destination_gln:
            doc["destinationList"] = [{"type": "urn:epcglobal:cbv:sdt:owning_party", "id": destination_gln}]
        doc["sentinel:submittedBy"] = tenant.id
        if extra:
            doc.update(extra)
        self.conn.execute(
            "INSERT INTO events (id, type, event_time, record_time, action, biz_step, disposition,"
            " read_point_gln, biz_location_gln, submitting_tenant_id, shipment_id, raw)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                eid, type, _iso(event_time), _iso(record_time), action, biz_step, disposition,
                location_gln or tenant.gln, location_gln or tenant.gln, tenant.id, shipment_id,
                json.dumps(doc, separators=(",", ":")),
            ),
        )
        for epc in [*epcs, *children]:
            self.conn.execute("INSERT INTO event_epcs (event_id, sgtin) VALUES (?,?)", (eid, epc))
        return eid

    def _lot_for(self, gtin: str) -> tuple[str, str]:
        lots = self._lot_cache[gtin]
        lot = self.rng.choice(lots)
        row = self.conn.execute("SELECT expiry_date FROM lots WHERE id = ?", (lot,)).fetchone()
        return lot, row[0]

    # ------------------------------------------------------------------ seeding
    def seed_static(self) -> None:
        for tenant in ALL_TENANTS:
            self.conn.execute(
                "INSERT INTO tenants (id, name, gln, company_prefix, type) VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING",
                (tenant.id, tenant.name, tenant.gln, tenant.prefix, tenant.type),
            )
        for idx, (name, ndc, pack, strength, item_ref, mfr_idx) in enumerate(PRODUCTS):
            prefix = MFRS[mfr_idx].prefix
            gtin = make_gtin(prefix, item_ref, "3")
            self.conn.execute(
                "INSERT INTO products (gtin, ndc, name, pack_size, strength, manufacturer_tenant_id)"
                " VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                (gtin, ndc, name, pack, strength, MFRS[mfr_idx].id),
            )
            lots = []
            for n in range(4):
                lot_id = f"LOT-{idx+1:02d}-{n+1}"
                lot_number = f"{prefix[-3:]}{idx+1:02d}{(n+1)*7:02d}"
                expiry = (self.now + timedelta(days=240 + n * 90 + idx * 5)).date().isoformat()
                self.conn.execute(
                    "INSERT INTO lots (id, gtin, lot_number, expiry_date) VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                    (lot_id, gtin, lot_number, expiry),
                )
                lots.append(lot_id)
            self._lot_cache[gtin] = lots
        # Keep the original seed; ad-hoc demo shipments must not rewrite provenance.
        self.conn.execute("INSERT INTO meta (key, value) VALUES ('seed', ?) ON CONFLICT DO NOTHING", (str(self.seed),))

    # ------------------------------------------------------------------ shipments
    def _next_serial(self, gtin: str) -> int:
        if gtin not in self._serial_seq:
            # Continue numbering after any serials already in the database.
            existing = self.conn.execute(
                "SELECT COUNT(*) FROM serials WHERE gtin = ?", (gtin,)
            ).fetchone()[0]
            self._serial_seq[gtin] = int(existing)
        self._serial_seq[gtin] += 1
        return self._serial_seq[gtin]

    def _serial_for(self, product_idx: int) -> tuple[str, str, str, str, str]:
        name, ndc, pack, strength, item_ref, mfr_idx = PRODUCTS[product_idx]
        mfr = MFRS[mfr_idx]
        gtin = make_gtin(mfr.prefix, item_ref, "3")
        return gtin, make_sgtin(mfr.prefix, f"3{item_ref}", "pending"), mfr.id, pack, strength

    def generate(self, shipments: int = 600, fault_rate: float = 0.08) -> dict:
        self.seed_static()
        faults: list[dict] = []
        for index in range(shipments):
            faults.extend(self.generate_shipment(index, fault_rate=fault_rate))
        self.conn.commit()
        return {
            "shipments": shipments,
            "faults": len(faults),
            "events": self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            "serials": self.conn.execute("SELECT COUNT(*) FROM serials").fetchone()[0],
        }

    def generate_shipment(
        self,
        index: int,
        *,
        fault_rate: float = 0.08,
        forced_fault: str | None = None,
        forced_ambiguous: bool | None = None,
        ship_age_days: int | None = None,
    ) -> list[dict]:
        rng = self.rng
        self.shipment_seq += 1
        shipment_id = f"SHP-{self.shipment_seq:05d}"
        product_idx = rng.randrange(len(PRODUCTS))
        gtin, sgtin_seed, mfr_tenant_id, pack_size, _strength = self._serial_for(product_idx)
        mfr = next(t for t in MFRS if t.id == mfr_tenant_id)
        product_name = PRODUCTS[product_idx][0]

        leg = "mfr" if rng.random() < 0.42 else "pharmacy"
        if leg == "mfr":
            source, dest = mfr, WHOLESALER
        else:
            source = WHOLESALER
            dest = rng.choice(PHARMACIES)

        lot_id, expiry = self._lot_for(gtin)
        lot_number = self.conn.execute("SELECT lot_number FROM lots WHERE id = ?", (lot_id,)).fetchone()[0]
        cases = rng.choice([1, 2, 3])
        qty = cases * pack_size
        po_number = f"PO-{rng.randrange(100000, 999999)}"

        if ship_age_days is None:
            ship_age = rng.uniform(0.15, 9.5)
        else:
            ship_age = ship_age_days
        ship_time = self.now - timedelta(days=ship_age, hours=rng.uniform(0, 6))
        receive_time = ship_time + timedelta(hours=rng.uniform(4, 30))

        fault_type = None
        if forced_fault or rng.random() < fault_rate:
            fault_type = forced_fault or _weighted_type(rng)
        ambiguous = bool(self.rng.random() < 0.10) if forced_ambiguous is None else forced_ambiguous
        if fault_type == "E7" and ship_age_days is None:
            # Ambiguous (split) shipments are recent; genuine losses are older.
            age = self.rng.uniform(3.2, 4.6) if ambiguous else self.rng.uniform(5.4, 9.0)
            ship_time = self.now - timedelta(days=age)
            receive_time = ship_time + timedelta(hours=6)
        if fault_type == "E5" and not self._prior_serials.get(gtin):
            fault_type = "E1"  # nothing to duplicate yet

        units = [make_sgtin(mfr.prefix, f"3{PRODUCTS[product_idx][4]}", self._next_serial(gtin)) for _ in range(qty)]
        case_ids = [make_sscc(source.prefix, rng.randrange(10**9, 10**11)) for _ in range(cases)]
        case_children = {case_ids[c]: units[c * pack_size : (c + 1) * pack_size] for c in range(cases)}

        commission_time = ship_time - timedelta(days=2, hours=3)
        skip_commission = set()
        if fault_type == "E1":
            skip_commission = set(units[: min(3, len(units))])

        # --- commissioning (manufacturer private)
        for offset, unit in enumerate(units):
            commissioned = False if unit in skip_commission else True
            self.conn.execute(
                "INSERT INTO serials (sgtin, gtin, lot_id, commissioned, disposition, owner_tenant_id, location_gln)"
                " VALUES (?,?,?,?,?,?,?)",
                (unit, gtin, lot_id, commissioned, "active", mfr.id, mfr.gln),
            )
            if commissioned:
                # Commissioning is serial history, not shipment history: it happened before
                # this shipment existed and must not be attached to a partner's manifest.
                self._insert_event(
                    type="ObjectEvent",
                    event_time=commission_time + timedelta(seconds=offset * 3),
                    record_time=commission_time + timedelta(seconds=offset * 3, minutes=1),
                    tenant=mfr,
                    shipment_id=None,
                    biz_step="commissioning",
                    disposition="active",
                    action="ADD",
                    epc_list=[unit],
                )

        # --- packing at the shipping location
        packing_ids: list[str] = []
        for case_id in case_ids:
            packing_ids.append(
                self._insert_event(
                    type="AggregationEvent",
                    event_time=ship_time - timedelta(hours=9),
                    record_time=ship_time - timedelta(hours=9, minutes=-2),
                    tenant=source,
                    shipment_id=shipment_id,
                    biz_step="packing",
                    disposition="in_progress",
                    action="ADD",
                    parent_id=case_id,
                    child_epcs=case_children[case_id],
                )
            )
            for child in case_children[case_id]:
                self.conn.execute(
                    "INSERT INTO aggregations (event_id, parent_sscc, child_epc, action, shipment_id, stage)"
                    " VALUES (?,?,?,?,?,?)",
                    (packing_ids[-1], case_id, child, "ADD", shipment_id, "packing"),
                )

        shipped_units = list(units)
        root_cause = {
            "E1": "MFR_LINE_UPLOAD_FAILED",
            "E2": "LOT_MASTER_ERROR",
            "E3": "EXPIRY_MASTER_ERROR",
            "E4": "REPACK_NOT_RECORDED",
            "E5": "SERIAL_REUSE_BUG" if ambiguous else "POSSIBLE_COUNTERFEIT",
            "E6": "DELAYED_TRANSMISSION" if ambiguous else "MISSING_SHIPPING_EVENT",
            "E7": "SPLIT_SHIPMENT" if ambiguous else "LOST_IN_TRANSIT",
            "E8": "DIVERSION" if ambiguous else "INVENTORY_ERROR",
            "E9": "ROUTING_ERROR",
            "E10": "SHORT_SHIPMENT" if self.rng.random() < 0.5 else "OVER_SHIPMENT",
        }.get(fault_type, "")

        decommission_units: list[str] = []
        if fault_type == "E8":
            victim = units[min(1, len(units) - 1)]
            decommission_units = [victim]
            decommission_gln = source.gln
            if root_cause == "DIVERSION":
                wrong_site = self.rng.choice([p for p in PHARMACIES if p.gln != source.gln])
                decommission_gln = wrong_site.gln
            self._insert_event(
                type="ObjectEvent",
                event_time=ship_time - timedelta(days=1, hours=2),
                record_time=ship_time - timedelta(days=1),
                tenant=source,
                shipment_id=shipment_id,
                biz_step="decommissioning",
                disposition="inactive",
                action="DELETE",
                epc_list=[victim],
                location_gln=decommission_gln,
            )
            self.conn.execute(
                "UPDATE serials SET decommissioned = TRUE, disposition = 'inactive' WHERE sgtin = ?", (victim,)
            )

        duplicate_units: list[str] = []
        if fault_type == "E5":
            candidates = [item for item in self._prior_serials[gtin] if item["ship_time"] < ship_time]
            if not candidates:
                # For live /api/demo/inject runs on a fresh Simulator instance, load a prior serial from DB.
                db_prior = self.conn.execute(
                    "SELECT s.sgtin, sh.id AS shipment_id, sh.dest_gln AS gln, sh.ship_date AS ship_time"
                    " FROM serials s JOIN event_epcs ep ON ep.sgtin = s.sgtin"
                    " JOIN events e ON e.id = ep.event_id"
                    " JOIN shipments sh ON sh.id = e.shipment_id"
                    " WHERE s.gtin = ? AND sh.ship_date < ? LIMIT 1",
                    (gtin, ship_time.isoformat()),
                ).fetchone()
                if db_prior:
                    candidates = [dict(db_prior)]
            if not candidates:
                # A duplicate is only meaningful against an earlier shipment.
                fault_type = None
            else:
                prior = self.rng.choice(candidates)
                duplicate_units = [prior["sgtin"]]
                # The same serialized unit appears on two shipments; quantity is unchanged.
                shipped_units = [duplicate_units[0], *shipped_units[1:]]
                self._insert_event(
                    type="ObjectEvent",
                    event_time=commission_time + timedelta(minutes=20),
                    record_time=commission_time + timedelta(minutes=21),
                    tenant=mfr,
                    shipment_id=None,
                    biz_step="commissioning",
                    disposition="active",
                    action="ADD",
                    epc_list=duplicate_units,
                )

        if fault_type == "E10" and root_cause == "SHORT_SHIPMENT":
            shipped_units = shipped_units[:-2]
        elif fault_type == "E10":
            extras = [
                make_sgtin(mfr.prefix, f"3{PRODUCTS[product_idx][4]}", self._next_serial(gtin))
                for _ in range(2)
            ]
            for extra in extras:
                self.conn.execute(
                    "INSERT INTO serials (sgtin, gtin, lot_id, commissioned, disposition, owner_tenant_id, location_gln)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (extra, gtin, lot_id, True, "active", mfr.id, mfr.gln),
                )
            shipped_units = [*shipped_units, *extras]

        dest_gln = dest.gln
        if fault_type == "E9":
            candidates = [t for t in ALL_TENANTS if t.gln not in (dest.gln, source.gln)]
            wrong = self.rng.choice(candidates)
            dest_gln = wrong.gln

        shipping_record = ship_time + timedelta(minutes=self.rng.randint(3, 40))
        shipping_omitted = fault_type == "E6" and not ambiguous
        if fault_type == "E6" and ambiguous:
            shipping_record = receive_time + timedelta(hours=self.rng.uniform(2, 9))
        shipping_id = None
        if not shipping_omitted:
            shipping_id = self._insert_event(
                type="ObjectEvent",
                event_time=ship_time,
                record_time=shipping_record,
                tenant=source,
                shipment_id=shipment_id,
                biz_step="shipping",
                disposition="in_transit",
                action="OBSERVE",
                epc_list=shipped_units,
                source=source,
                destination_gln=dest_gln,
                biz_transactions=[{"type": "urn:epcglobal:cbv:btt:po", "bizTransaction": po_number}],
            )

        # --- transaction information (ASN / invoice line)
        txn_lot = lot_number
        txn_expiry = expiry
        txn_qty = qty
        if fault_type == "E2":
            txn_lot = f"{lot_number}B"
        if fault_type == "E3":
            txn_expiry = (datetime.fromisoformat(expiry) + timedelta(days=45)).date().isoformat()
        self.conn.execute(
            "INSERT INTO transaction_lines (shipment_id, gtin, lot_number, expiry_date, qty) VALUES (?,?,?,?,?)",
            (shipment_id, gtin, txn_lot, txn_expiry, txn_qty),
        )
        self._insert_event(
            type="TransactionEvent",
            event_time=ship_time - timedelta(minutes=30),
            record_time=ship_time - timedelta(minutes=28),
            tenant=source,
            shipment_id=shipment_id,
            biz_step="shipping",
            disposition="in_transit",
            action="ADD",
            epc_list=shipped_units,
            source=source,
            destination_gln=dest_gln,
            biz_transactions=[{"type": "urn:epcglobal:cbv:btt:po", "bizTransaction": po_number}],
            extra={
                "sentinel:commercialLine": {
                    "gtin": gtin,
                    "lotNumber": txn_lot,
                    "expiryDate": txn_expiry,
                    "quantity": txn_qty,
                }
            },
        )

        receiving_omitted = fault_type == "E7"
        if not receiving_omitted:
            self._insert_event(
                type="ObjectEvent",
                event_time=receive_time,
                record_time=receive_time + timedelta(minutes=self.rng.randint(2, 55)),
                tenant=dest,
                shipment_id=shipment_id,
                biz_step="receiving",
                disposition="in_progress",
                action="OBSERVE",
                epc_list=shipped_units,
                source=dest,
            )
            for case_id in case_ids:
                children = list(case_children[case_id])
                if fault_type == "E4" and children:
                    children = children[:-1]
                agg_id = self._insert_event(
                    type="AggregationEvent",
                    event_time=receive_time + timedelta(minutes=5),
                    record_time=receive_time + timedelta(minutes=6),
                    tenant=dest,
                    shipment_id=shipment_id,
                    biz_step="receiving",
                    disposition="in_progress",
                    action="ADD",
                    parent_id=case_id,
                    child_epcs=children,
                )
                for child in children:
                    self.conn.execute(
                        "INSERT INTO aggregations (event_id, parent_sscc, child_epc, action, shipment_id, stage)"
                        " VALUES (?,?,?,?,?,?)",
                        (agg_id, case_id, child, "ADD", shipment_id, "receiving"),
                    )

        status = "received" if not receiving_omitted else "in_transit"
        self.conn.execute(
            "INSERT INTO shipments (id, source_tenant_id, dest_tenant_id, source_gln, dest_gln, gtin,"
            " lot_number, expiry_date, expected_qty, po_number, ship_date, receive_date, status, route)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                shipment_id,                 source.id, dest.id, source.gln, dest.gln, gtin, lot_number, expiry,
                qty, po_number, _iso(ship_time), None if receiving_omitted else _iso(receive_time),
                status, leg,
            ),
        )

        self._prior_serials.setdefault(gtin, []).append(
            {"sgtin": units[0], "lot_number": lot_number, "shipment_id": shipment_id,
             "ship_time": ship_time}
        )

        if fault_type:
            fault = {
                "id": f"FLT-{shipment_id}",
                "shipment_id": shipment_id,
                "exception_type": fault_type,
                "root_cause_code": root_cause,
                "ambiguous": int(ambiguous),
            }
            self.conn.execute(
                "INSERT INTO faults (id, shipment_id, exception_type, root_cause_code, ambiguous)"
                " VALUES (?,?,?,?,?)",
                (fault["id"], shipment_id, fault_type, root_cause, bool(ambiguous)),
            )
            faults = [fault]
        else:
            faults = []

        # keep lots referenced so the CID can render master data
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES ('last_shipment', ?)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (shipment_id,),
        )
        return faults


def seed(
    conn: PgConnection,
    shipments: int = 600,
    seed_value: int = 42,
    now: datetime | None = None,
) -> dict:
    sim = Simulator(conn, seed=seed_value, now=now)
    return sim.generate(shipments=shipments)
