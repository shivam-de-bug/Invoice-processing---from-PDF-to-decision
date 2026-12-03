# LedgerFlow AP — Automated Invoice-to-Decision Engine (PS-1)

An end-to-end Accounts Payable automation system that ingests vendor invoice PDFs (both machine-readable and scanned images), extracts structured fields, reconciles against a live Purchase Order & Vendor ledger, and outputs an explainable decision (`APPROVED`, `NEEDS_REVIEW`, or `REJECTED`) with a real-time execution UI.

## Quick Start

```powershell
python app.py
```

Then open **http://127.0.0.1:8000** in your browser.

> **Optional LLM Enhancement:** Set `GEMINI_API_KEY` in your environment to enable Gemini 2.5 Flash structured extraction on top of the built-in PDF text layer + RapidOCR Vision pipeline. Out of the box, the system runs 100% locally with zero external API dependencies.

## Architecture

1. **Ingestion & Classification (`engine/extractor.py`)**
   - Reads the native PDF text layer via `PyMuPDF`.
   - Automatically falls back to **RapidOCR Vision** (`rapidocr-onnxruntime`) when a PDF has no text layer (scanned/image-only PDFs), preserving per-field confidence scores.
2. **Deterministic Rules & Reconciliation (`engine/rules.py`)**
   - **Completeness Check:** Verifies mandatory fields (`invoice_number`, `invoice_date`, `vendor_name`, `total_amount`).
   - **Arithmetic & Tax Sanity:** Handles both `separate` tax and `embedded` (tax-included) line items.
   - **Vendor Registry:** Exact + fuzzy `RapidFuzz` matching against approved/suspended vendors.
   - **Duplicate & Near-Duplicate Detection:** Catches exact file hashes, repeat `vendor + invoice_number`, and suspicious same-amount duplicates.
   - **PO Matching & Split-PO Accounting:** Supports explicit `PO-XXXX` references, **implied PO semantic matching** when `PO#` is omitted, partial/split-PO balance tracking, and configurable `±2%` tolerance thresholds.
3. **Live Run View & Dashboard (`static/index.html` + `app.py`)**
   - Streams 5 pipeline stages in real time via Server-Sent Events (SSE).
   - Displays source PDF side-by-side with extracted data, rule-by-rule audit trail, human-in-the-loop override controls, Runs Dashboard, and live PO Ledger.

## Prepared Demo Scenarios (`sample_invoices/`)

| Scenario | What It Demonstrates | Expected Outcome |
| :--- | :--- | :--- |
| `01_happy_path_acme_cloud.pdf` | Clean digital PDF, explicit `PO-2026-101`, separate 8% tax | **APPROVED** |
| `02_scanned_apex_logistics.pdf` | Tilted raster-only scanned PDF → RapidOCR Vision fallback | **APPROVED** |
| `03a` & `03b_split_po_nova_design.pdf` | Split PO (\$6,000 + \$4,000 against \$10,000 `PO-2026-103`) | **APPROVED** (updates PO balance live) |
| `04_embedded_tax_tolerance_vertex.pdf` | Tax embedded in unit price + 1.5% variance (within 2% tolerance) | **APPROVED** |
| `05_implied_po_brightstar.pdf` | Omits `PO#` + uses trade alias → semantic PO match | **NEEDS_REVIEW** (1-click override) |
| `06_missing_fields_incomplete.pdf` | Missing Invoice # and Total Amount | **REJECTED** |
| Re-run `01_happy_path_acme_cloud.pdf` | Duplicate / double-billing prevention | **REJECTED (Duplicate)** |
