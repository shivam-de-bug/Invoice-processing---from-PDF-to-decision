from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Optional

from engine.models import (
    DecisionStatus,
    LineItem,
    PurchaseOrder,
    RunRecord,
    Vendor,
)

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ledgerflow.db"


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS vendors (
            vendor_id TEXT PRIMARY KEY,
            legal_name TEXT NOT NULL,
            aliases_json TEXT NOT NULL,
            status TEXT NOT NULL,
            default_tax_mode TEXT NOT NULL,
            tolerance_pct REAL NOT NULL,
            payment_terms TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS purchase_orders (
            po_number TEXT PRIMARY KEY,
            vendor_id TEXT NOT NULL,
            vendor_name TEXT NOT NULL,
            issue_date TEXT NOT NULL,
            currency TEXT NOT NULL,
            expected_items_json TEXT NOT NULL,
            subtotal_amount REAL NOT NULL,
            tax_amount REAL NOT NULL,
            total_amount REAL NOT NULL,
            invoiced_amount REAL NOT NULL DEFAULT 0.0,
            remaining_amount REAL NOT NULL,
            status TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_hash TEXT NOT NULL,
            invoice_number TEXT,
            vendor_id TEXT,
            po_number TEXT,
            total_amount REAL,
            invoice_date TEXT,
            decision TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        """
    )
    conn.commit()
    conn.close()


def seed_default_data(db_path: Path = DB_PATH, reset: bool = False) -> None:
    init_db(db_path)
    conn = get_connection(db_path)
    cur = conn.cursor()

    if reset:
        cur.execute("DELETE FROM runs")
        cur.execute("DELETE FROM purchase_orders")
        cur.execute("DELETE FROM vendors")
        conn.commit()

    existing_vendors = cur.execute("SELECT COUNT(*) FROM vendors").fetchone()[0]
    if existing_vendors > 0 and not reset:
        conn.close()
        return

    vendors = [
        Vendor(
            vendor_id="V-1001",
            legal_name="Acme Cloud Services Inc.",
            aliases=["Acme Cloud", "Acme Cloud Services"],
            status="active",
            default_tax_mode="separate",
            tolerance_pct=0.02,
            payment_terms="Net 30",
        ),
        Vendor(
            vendor_id="V-1002",
            legal_name="Apex Global Logistics Ltd.",
            aliases=["Apex Logistics", "Apex Global Logistics"],
            status="active",
            default_tax_mode="separate",
            tolerance_pct=0.02,
            payment_terms="Net 30",
        ),
        Vendor(
            vendor_id="V-1003",
            legal_name="Nova Brand & Design Studio",
            aliases=["Nova Design", "Nova Brand Studio"],
            status="active",
            default_tax_mode="separate",
            tolerance_pct=0.02,
            payment_terms="Net 15",
        ),
        Vendor(
            vendor_id="V-1004",
            legal_name="Vertex Industrial Components",
            aliases=["Vertex Components", "Vertex Industrial"],
            status="active",
            default_tax_mode="embedded",
            tolerance_pct=0.02,
            payment_terms="Net 45",
        ),
        Vendor(
            vendor_id="V-1005",
            legal_name="BrightStar Office Supplies LLC",
            aliases=["BrightStar Supplies", "BrightStar Office"],
            status="active",
            default_tax_mode="separate",
            tolerance_pct=0.02,
            payment_terms="Net 30",
        ),
        Vendor(
            vendor_id="V-1006",
            legal_name="ShadowByte Consulting Group",
            aliases=["ShadowByte"],
            status="suspended",
            default_tax_mode="separate",
            tolerance_pct=0.02,
            payment_terms="Net 30",
        ),
    ]

    for v in vendors:
        cur.execute(
            """
            INSERT OR REPLACE INTO vendors
            (vendor_id, legal_name, aliases_json, status, default_tax_mode, tolerance_pct, payment_terms)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                v.vendor_id,
                v.legal_name,
                json.dumps(v.aliases),
                v.status,
                v.default_tax_mode,
                v.tolerance_pct,
                v.payment_terms,
            ),
        )

    pos = [
        PurchaseOrder(
            po_number="PO-2026-101",
            vendor_id="V-1001",
            vendor_name="Acme Cloud Services Inc.",
            issue_date="2026-11-01",
            expected_items=[
                LineItem(description="Enterprise Kubernetes Cluster Hosting", quantity=1, unit_price=3200.00, amount=3200.00),
                LineItem(description="Managed Postgres Database Tier-2", quantity=1, unit_price=1300.00, amount=1300.00),
            ],
            subtotal_amount=4500.00,
            tax_amount=360.00,
            total_amount=4860.00,
            invoiced_amount=0.0,
            remaining_amount=4860.00,
            status="OPEN",
        ),
        PurchaseOrder(
            po_number="PO-2026-102",
            vendor_id="V-1002",
            vendor_name="Apex Global Logistics Ltd.",
            issue_date="2026-11-03",
            expected_items=[
                LineItem(description="Air Freight Shipment SFO-LHR", quantity=2, unit_price=1100.00, amount=2200.00),
                LineItem(description="Customs Clearance & Handling", quantity=1, unit_price=450.00, amount=450.00),
            ],
            subtotal_amount=2650.00,
            tax_amount=212.00,
            total_amount=2862.00,
            invoiced_amount=0.0,
            remaining_amount=2862.00,
            status="OPEN",
        ),
        PurchaseOrder(
            po_number="PO-2026-103",
            vendor_id="V-1003",
            vendor_name="Nova Brand & Design Studio",
            issue_date="2026-10-20",
            expected_items=[
                LineItem(description="Q4 Product Rebrand & Design System", quantity=1, unit_price=6000.00, amount=6000.00),
                LineItem(description="Interactive Web Prototype & Assets", quantity=1, unit_price=4000.00, amount=4000.00),
            ],
            subtotal_amount=10000.00,
            tax_amount=0.00,
            total_amount=10000.00,
            invoiced_amount=0.0,
            remaining_amount=10000.00,
            status="OPEN",
        ),
        PurchaseOrder(
            po_number="PO-2026-104",
            vendor_id="V-1004",
            vendor_name="Vertex Industrial Components",
            issue_date="2026-11-05",
            expected_items=[
                LineItem(description="Precision Servo Actuator Kit (Tax Incl.)", quantity=10, unit_price=250.00, amount=2500.00),
                LineItem(description="Calibration Harness Assembly (Tax Incl.)", quantity=5, unit_price=100.00, amount=500.00),
            ],
            subtotal_amount=3000.00,
            tax_amount=0.00,
            total_amount=3000.00,
            invoiced_amount=0.0,
            remaining_amount=3000.00,
            status="OPEN",
        ),
        PurchaseOrder(
            po_number="PO-2026-105",
            vendor_id="V-1005",
            vendor_name="BrightStar Office Supplies LLC",
            issue_date="2026-11-10",
            expected_items=[
                LineItem(description="Ergonomic Standing Desk Converter", quantity=4, unit_price=300.00, amount=1200.00),
                LineItem(description="Dual Monitor Articulating Arm", quantity=4, unit_price=150.00, amount=600.00),
            ],
            subtotal_amount=1800.00,
            tax_amount=144.00,
            total_amount=1944.00,
            invoiced_amount=0.0,
            remaining_amount=1944.00,
            status="OPEN",
        ),
    ]

    for po in pos:
        cur.execute(
            """
            INSERT OR REPLACE INTO purchase_orders
            (po_number, vendor_id, vendor_name, issue_date, currency, expected_items_json,
             subtotal_amount, tax_amount, total_amount, invoiced_amount, remaining_amount, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                po.po_number,
                po.vendor_id,
                po.vendor_name,
                po.issue_date,
                po.currency,
                json.dumps([i.model_dump() for i in po.expected_items]),
                po.subtotal_amount,
                po.tax_amount,
                po.total_amount,
                po.invoiced_amount,
                po.remaining_amount,
                po.status,
            ),
        )

    conn.commit()
    conn.close()


def list_vendors(db_path: Path = DB_PATH) -> list[Vendor]:
    conn = get_connection(db_path)
    rows = conn.execute("SELECT * FROM vendors ORDER BY vendor_id").fetchall()
    conn.close()
    return [
        Vendor(
            vendor_id=r["vendor_id"],
            legal_name=r["legal_name"],
            aliases=json.loads(r["aliases_json"]),
            status=r["status"],
            default_tax_mode=r["default_tax_mode"],
            tolerance_pct=r["tolerance_pct"],
            payment_terms=r["payment_terms"],
        )
        for r in rows
    ]


def list_purchase_orders(db_path: Path = DB_PATH) -> list[PurchaseOrder]:
    conn = get_connection(db_path)
    rows = conn.execute("SELECT * FROM purchase_orders ORDER BY po_number").fetchall()
    conn.close()
    return [_row_to_po(r) for r in rows]


def get_purchase_order(po_number: str, db_path: Path = DB_PATH) -> Optional[PurchaseOrder]:
    conn = get_connection(db_path)
    row = conn.execute(
        "SELECT * FROM purchase_orders WHERE UPPER(po_number) = UPPER(?)", (po_number,)
    ).fetchone()
    conn.close()
    return _row_to_po(row) if row else None


def get_vendor_open_pos(vendor_id: str, db_path: Path = DB_PATH) -> list[PurchaseOrder]:
    conn = get_connection(db_path)
    rows = conn.execute(
        "SELECT * FROM purchase_orders WHERE vendor_id = ? AND status != 'CLOSED' ORDER BY issue_date DESC",
        (vendor_id,),
    ).fetchall()
    conn.close()
    return [_row_to_po(r) for r in rows]


def allocate_po_amount(po_number: str, amount: float, db_path: Path = DB_PATH) -> Optional[PurchaseOrder]:
    conn = get_connection(db_path)
    row = conn.execute(
        "SELECT * FROM purchase_orders WHERE UPPER(po_number) = UPPER(?)", (po_number,)
    ).fetchone()
    if not row:
        conn.close()
        return None
    po = _row_to_po(row)
    new_invoiced = round(po.invoiced_amount + amount, 2)
    new_remaining = round(max(0.0, po.total_amount - new_invoiced), 2)
    new_status = "CLOSED" if new_remaining <= 0.01 else "PARTIALLY_INVOICED"
    conn.execute(
        """
        UPDATE purchase_orders
        SET invoiced_amount = ?, remaining_amount = ?, status = ?
        WHERE po_number = ?
        """,
        (new_invoiced, new_remaining, new_status, po.po_number),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM purchase_orders WHERE po_number = ?", (po.po_number,)
    ).fetchone()
    conn.close()
    return _row_to_po(updated)


def save_run(run: RunRecord, db_path: Path = DB_PATH) -> None:
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT OR REPLACE INTO runs
        (run_id, created_at, filename, file_hash, invoice_number, vendor_id, po_number,
         total_amount, invoice_date, decision, payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run.run_id,
            run.created_at,
            run.filename,
            run.file_hash,
            run.extracted.invoice_number,
            run.matched_vendor_id,
            run.matched_po_number,
            run.extracted.total_amount,
            run.extracted.invoice_date,
            run.decision.value,
            run.model_dump_json(),
        ),
    )
    conn.commit()
    conn.close()


def list_runs(db_path: Path = DB_PATH) -> list[RunRecord]:
    conn = get_connection(db_path)
    rows = conn.execute("SELECT payload_json FROM runs ORDER BY created_at DESC").fetchall()
    conn.close()
    return [RunRecord.model_validate_json(r["payload_json"]) for r in rows]


def get_run(run_id: str, db_path: Path = DB_PATH) -> Optional[RunRecord]:
    conn = get_connection(db_path)
    row = conn.execute("SELECT payload_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    conn.close()
    return RunRecord.model_validate_json(row["payload_json"]) if row else None


def find_duplicate_runs(
    vendor_id: Optional[str],
    invoice_number: Optional[str],
    total_amount: Optional[float],
    file_hash: str,
    db_path: Path = DB_PATH,
) -> list[RunRecord]:
    """Find prior APPROVED or NEEDS_REVIEW runs that match by hash, invoice#, or vendor+amount."""
    conn = get_connection(db_path)
    rows = conn.execute(
        "SELECT payload_json FROM runs WHERE decision != 'REJECTED' ORDER BY created_at DESC"
    ).fetchall()
    conn.close()
    matches: list[RunRecord] = []
    for r in rows:
        rec = RunRecord.model_validate_json(r["payload_json"])
        if rec.file_hash == file_hash:
            matches.append(rec)
            continue
        if (
            vendor_id
            and invoice_number
            and rec.matched_vendor_id == vendor_id
            and rec.extracted.invoice_number
            and rec.extracted.invoice_number.strip().upper() == invoice_number.strip().upper()
        ):
            matches.append(rec)
            continue
        if (
            vendor_id
            and total_amount is not None
            and rec.matched_vendor_id == vendor_id
            and rec.extracted.total_amount is not None
            and abs(rec.extracted.total_amount - total_amount) < 0.01
        ):
            matches.append(rec)
    return matches


def apply_human_override(
    run_id: str,
    new_decision: DecisionStatus,
    reviewer: str,
    note: str,
    po_number: Optional[str] = None,
    db_path: Path = DB_PATH,
) -> Optional[RunRecord]:
    run = get_run(run_id, db_path)
    if not run:
        return None
    was_approved = run.decision == DecisionStatus.APPROVED
    run.decision = new_decision
    if po_number:
        run.matched_po_number = po_number
    run.human_override = {
        "reviewer": reviewer,
        "decision": new_decision.value,
        "note": note,
        "po_number": run.matched_po_number,
    }
    if new_decision == DecisionStatus.APPROVED:
        run.decision_headline = f"Approved via AP Review ({reviewer})"
        run.recommended_action = "Post to ERP and schedule payment per vendor terms."
        if not was_approved and run.matched_po_number and run.extracted.total_amount:
            allocate_po_amount(run.matched_po_number, run.extracted.total_amount, db_path)
    else:
        run.decision_headline = f"Rejected via AP Review ({reviewer})"
        run.recommended_action = "Return to vendor with rejection note."
    save_run(run, db_path)
    return run


def _row_to_po(r: sqlite3.Row) -> PurchaseOrder:
    return PurchaseOrder(
        po_number=r["po_number"],
        vendor_id=r["vendor_id"],
        vendor_name=r["vendor_name"],
        issue_date=r["issue_date"],
        currency=r["currency"],
        expected_items=[LineItem(**i) for i in json.loads(r["expected_items_json"])],
        subtotal_amount=r["subtotal_amount"],
        tax_amount=r["tax_amount"],
        total_amount=r["total_amount"],
        invoiced_amount=r["invoiced_amount"],
        remaining_amount=r["remaining_amount"],
        status=r["status"],
    )
