from __future__ import annotations

import io
from pathlib import Path
import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageFilter

OUT_DIR = Path(__file__).resolve().parent.parent / "sample_invoices"


def _build_invoice_pdf(
    filename: str,
    vendor_name: str,
    vendor_addr: str,
    invoice_number: str | None,
    invoice_date: str | None,
    due_date: str | None,
    po_number: str | None,
    items: list[tuple[str, int, float, float]],
    subtotal: float | None,
    tax_label: str | None,
    tax_amount: float | None,
    total_amount: float | None,
    notes: str = "",
    as_scanned_image: bool = False,
) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)  # US Letter

    # Header bar
    page.draw_rect(fitz.Rect(0, 0, 612, 86), color=(0.09, 0.14, 0.24), fill=(0.09, 0.14, 0.24))
    page.insert_text((44, 38), vendor_name, fontsize=17, fontname="helv", color=(1, 1, 1))
    page.insert_text((44, 58), vendor_addr, fontsize=9.5, fontname="helv", color=(0.78, 0.84, 0.92))
    page.insert_text((465, 46), "INVOICE", fontsize=22, fontname="helv", color=(0.38, 0.65, 0.98))

    # Metadata block
    y = 118
    page.insert_text((44, y), "BILL TO:", fontsize=9, fontname="helv", color=(0.45, 0.50, 0.58))
    page.insert_text((44, y + 16), "Zamp Demo Operations Corp.", fontsize=11, fontname="helv", color=(0.1, 0.12, 0.18))
    page.insert_text((44, y + 32), "548 Market St, San Francisco, CA 94104", fontsize=9.5, fontname="helv", color=(0.35, 0.4, 0.48))

    meta_x = 365
    meta_rows = [
        ("Invoice Number:", invoice_number or "—"),
        ("Invoice Date:", invoice_date or "—"),
        ("Due Date:", due_date or "—"),
        ("PO Number:", po_number or "Not Specified"),
    ]
    for idx, (lbl, val) in enumerate(meta_rows):
        ry = y + idx * 18
        page.insert_text((meta_x, ry), lbl, fontsize=9.5, fontname="helv", color=(0.45, 0.50, 0.58))
        page.insert_text((meta_x + 95, ry), val, fontsize=10, fontname="helv", color=(0.1, 0.12, 0.18))

    # Table header
    ty = 230
    page.draw_rect(fitz.Rect(44, ty, 568, ty + 24), color=(0.94, 0.96, 0.98), fill=(0.94, 0.96, 0.98))
    page.insert_text((52, ty + 16), "Description", fontsize=9.5, fontname="helv", color=(0.25, 0.30, 0.38))
    page.insert_text((335, ty + 16), "Qty", fontsize=9.5, fontname="helv", color=(0.25, 0.30, 0.38))
    page.insert_text((400, ty + 16), "Unit Price", fontsize=9.5, fontname="helv", color=(0.25, 0.30, 0.38))
    page.insert_text((495, ty + 16), "Amount", fontsize=9.5, fontname="helv", color=(0.25, 0.30, 0.38))

    # Line items
    ry = ty + 42
    for desc, qty, unit_p, amt in items:
        # Insert single spaced/tabbed line so both text_layer and OCR keep columns aligned
        page.insert_text((52, ry), desc, fontsize=10, fontname="helv", color=(0.12, 0.15, 0.22))
        page.insert_text((340, ry), str(qty), fontsize=10, fontname="helv", color=(0.12, 0.15, 0.22))
        page.insert_text((400, ry), f"${unit_p:,.2f}", fontsize=10, fontname="helv", color=(0.12, 0.15, 0.22))
        page.insert_text((495, ry), f"${amt:,.2f}", fontsize=10, fontname="helv", color=(0.12, 0.15, 0.22))
        page.draw_line((44, ry + 8), (568, ry + 8), color=(0.90, 0.92, 0.95), width=0.7)
        ry += 28

    # Totals block
    sy = max(ry + 24, 390)
    if subtotal is not None:
        page.insert_text((385, sy), "Subtotal:", fontsize=10, fontname="helv", color=(0.35, 0.40, 0.48))
        page.insert_text((495, sy), f"${subtotal:,.2f}", fontsize=10, fontname="helv", color=(0.12, 0.15, 0.22))
        sy += 20

    if tax_label is not None and tax_amount is not None:
        page.insert_text((385, sy), f"{tax_label}:", fontsize=10, fontname="helv", color=(0.35, 0.40, 0.48))
        page.insert_text((495, sy), f"${tax_amount:,.2f}", fontsize=10, fontname="helv", color=(0.12, 0.15, 0.22))
        sy += 20

    page.draw_line((380, sy - 4), (568, sy - 4), color=(0.2, 0.25, 0.35), width=1.0)
    if total_amount is not None:
        page.insert_text((385, sy + 16), "Total Amount Due:", fontsize=11, fontname="helv", color=(0.09, 0.14, 0.24))
        page.insert_text((495, sy + 16), f"${total_amount:,.2f}", fontsize=11.5, fontname="helv", color=(0.09, 0.14, 0.24))
    else:
        page.insert_text((385, sy + 16), "Total Amount Due:", fontsize=11, fontname="helv", color=(0.09, 0.14, 0.24))
        page.insert_text((495, sy + 16), "TBD", fontsize=11, fontname="helv", color=(0.75, 0.2, 0.2))

    if notes:
        page.insert_text((44, sy + 70), "Notes:", fontsize=9.5, fontname="helv", color=(0.45, 0.50, 0.58))
        page.insert_text((44, sy + 86), notes, fontsize=9.5, fontname="helv", color=(0.25, 0.30, 0.38))

    out_path = OUT_DIR / filename
    if not as_scanned_image:
        doc.save(str(out_path))
        doc.close()
        return out_path

    # Convert to raster image-only PDF with subtle scan tilt & noise (no text layer!)
    pix = page.get_pixmap(dpi=180)
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
    img = img.rotate(0.6, resample=Image.BICUBIC, expand=False, fillcolor=(248, 248, 246))
    arr = np.array(img, dtype=np.int16)
    rng = np.random.default_rng(42)
    noise = rng.integers(-6, 7, size=arr.shape, dtype=np.int16)
    arr = np.clip(arr + noise, 0, 255).astype(np.uint8)
    noisy_img = Image.fromarray(arr).filter(ImageFilter.GaussianBlur(radius=0.3))

    buf = io.BytesIO()
    noisy_img.save(buf, format="PNG")
    doc.close()

    scan_doc = fitz.open()
    scan_page = scan_doc.new_page(width=612, height=792)
    scan_page.insert_image(fitz.Rect(0, 0, 612, 792), stream=buf.getvalue())
    scan_doc.save(str(out_path))
    scan_doc.close()
    return out_path


def generate_all_demo_pdfs() -> list[Path]:
    files: list[Path] = []

    # 1. Happy Path (Clean PDF, explicit PO-2026-101, separate 8% tax) -> APPROVED
    files.append(
        _build_invoice_pdf(
            filename="01_happy_path_acme_cloud.pdf",
            vendor_name="Acme Cloud Services Inc.",
            vendor_addr="100 Cloud Way, Seattle, WA 98101",
            invoice_number="INV-2026-8801",
            invoice_date="2026-11-15",
            due_date="2026-12-15",
            po_number="PO-2026-101",
            items=[
                ("Enterprise Kubernetes Cluster Hosting", 1, 3200.00, 3200.00),
                ("Managed Postgres Database Tier-2", 1, 1300.00, 1300.00),
            ],
            subtotal=4500.00,
            tax_label="Sales Tax (8%)",
            tax_amount=360.00,
            total_amount=4860.00,
            notes="Thank you for your business. Remit via ACH.",
        )
    )

    # 2. Scanned Image-Only PDF (No text layer -> RapidOCR Vision fallback) -> APPROVED
    files.append(
        _build_invoice_pdf(
            filename="02_scanned_apex_logistics.pdf",
            vendor_name="Apex Global Logistics Ltd.",
            vendor_addr="42 Harbor Blvd, Newark, NJ 07102",
            invoice_number="INV-2026-4410",
            invoice_date="2026-11-16",
            due_date="2026-12-16",
            po_number="PO-2026-102",
            items=[
                ("Air Freight Shipment SFO-LHR", 2, 1100.00, 2200.00),
                ("Customs Clearance & Handling", 1, 450.00, 450.00),
            ],
            subtotal=2650.00,
            tax_label="Sales Tax (8%)",
            tax_amount=212.00,
            total_amount=2862.00,
            notes="Scanned copy of signed waybill invoice.",
            as_scanned_image=True,
        )
    )

    # 3a. Split PO Part 1 ($6,000 of $10,000 PO-2026-103) -> APPROVED (Partial)
    files.append(
        _build_invoice_pdf(
            filename="03a_split_po_part1_nova_design.pdf",
            vendor_name="Nova Brand & Design Studio",
            vendor_addr="88 Crosby St, New York, NY 10012",
            invoice_number="INV-2026-501A",
            invoice_date="2026-11-05",
            due_date="2026-11-20",
            po_number="PO-2026-103",
            items=[
                ("Q4 Product Rebrand & Design System (Milestone 1)", 1, 6000.00, 6000.00),
            ],
            subtotal=6000.00,
            tax_label="Sales Tax",
            tax_amount=0.00,
            total_amount=6000.00,
            notes="Milestone 1 of 2 against PO-2026-103.",
        )
    )

    # 3b. Split PO Part 2 ($4,000 remaining of PO-2026-103) -> APPROVED (Closes PO)
    files.append(
        _build_invoice_pdf(
            filename="03b_split_po_part2_nova_design.pdf",
            vendor_name="Nova Brand & Design Studio",
            vendor_addr="88 Crosby St, New York, NY 10012",
            invoice_number="INV-2026-501B",
            invoice_date="2026-11-18",
            due_date="2026-12-03",
            po_number="PO-2026-103",
            items=[
                ("Interactive Web Prototype & Assets (Milestone 2)", 1, 4000.00, 4000.00),
            ],
            subtotal=4000.00,
            tax_label="Sales Tax",
            tax_amount=0.00,
            total_amount=4000.00,
            notes="Final milestone against PO-2026-103.",
        )
    )

    # 4. Embedded Tax + Within 2% Tolerance ($3,045 vs $3,000 PO = +1.5%) -> APPROVED
    files.append(
        _build_invoice_pdf(
            filename="04_embedded_tax_tolerance_vertex.pdf",
            vendor_name="Vertex Industrial Components",
            vendor_addr="710 Precision Dr, Austin, TX 78701",
            invoice_number="INV-2026-7720",
            invoice_date="2026-11-17",
            due_date="2027-01-01",
            po_number="PO-2026-104",
            items=[
                ("Precision Servo Actuator Kit (Tax Incl.)", 10, 254.50, 2545.00),
                ("Calibration Harness Assembly (Tax Incl.)", 5, 100.00, 500.00),
            ],
            subtotal=3045.00,
            tax_label=None,
            tax_amount=None,
            total_amount=3045.00,
            notes="Prices include applicable industrial excise tax. Minor copper surcharge (+1.5%).",
        )
    )

    # 5. Implied PO (No PO# on invoice + trade name alias) -> NEEDS_REVIEW
    files.append(
        _build_invoice_pdf(
            filename="05_implied_po_brightstar.pdf",
            vendor_name="BrightStar Supplies",
            vendor_addr="205 Commerce Pkwy, Chicago, IL 60607",
            invoice_number="INV-2026-9912",
            invoice_date="2026-11-19",
            due_date="2026-12-19",
            po_number=None,
            items=[
                ("Ergonomic Standing Desk Converter", 4, 300.00, 1200.00),
                ("Dual Monitor Articulating Arm", 4, 150.00, 600.00),
            ],
            subtotal=1800.00,
            tax_label="Sales Tax (8%)",
            tax_amount=144.00,
            total_amount=1944.00,
            notes="Delivered to SF HQ Floor 3.",
        )
    )

    # 6. Missing Critical Fields (No Invoice#, No Total) -> REJECTED
    files.append(
        _build_invoice_pdf(
            filename="06_missing_fields_incomplete.pdf",
            vendor_name="Acme Cloud Services Inc.",
            vendor_addr="100 Cloud Way, Seattle, WA 98101",
            invoice_number=None,
            invoice_date="2026-11-20",
            due_date=None,
            po_number="PO-2026-101",
            items=[
                ("Ad-hoc Cloud Storage Overage", 1, 250.00, 250.00),
            ],
            subtotal=None,
            tax_label=None,
            tax_amount=None,
            total_amount=None,
            notes="Draft statement — awaiting final billing figure.",
        )
    )

    return files


if __name__ == "__main__":
    generated = generate_all_demo_pdfs()
    print(f"Generated {len(generated)} sample invoice PDFs in {OUT_DIR}")
    for p in generated:
        print(f" - {p.name}")
