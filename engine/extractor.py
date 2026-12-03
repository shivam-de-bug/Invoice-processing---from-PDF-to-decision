from __future__ import annotations

import os
import re
from typing import Optional

import fitz  # PyMuPDF
import numpy as np
from PIL import Image
import io

from engine.models import ExtractedInvoice, LineItem

_OCR_ENGINE = None


def _get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_ENGINE = RapidOCR(use_angle_cls=False)
    return _OCR_ENGINE


def warm_ocr_engine() -> None:
    """Pre-load RapidOCR ONNX models at startup so scanned PDFs run immediately."""
    _get_ocr_engine()


def extract_invoice_from_pdf(pdf_bytes: bytes) -> ExtractedInvoice:
    """
    Hybrid PDF extraction:
    1. Inspect native PDF text layer via PyMuPDF.
    2. If text layer is sparse/absent (< 40 chars), render pages to images and run RapidOCR.
    3. Optionally refine with Gemini if GEMINI_API_KEY is configured; otherwise run
       layout-aware deterministic invoice parser.
    """
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    page_count = len(doc)
    text_pages: list[str] = []
    for page in doc:
        text_pages.append(page.get_text("text") or "")
    raw_text = "\n".join(text_pages).strip()

    extraction_method = "text_layer"
    ocr_confidences: list[float] = []

    if len(raw_text) < 40:
        extraction_method = "ocr_vision"
        ocr = _get_ocr_engine()
        ocr_lines: list[str] = []
        for page in doc:
            pix = page.get_pixmap(dpi=100)
            img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            result, _ = ocr(np.array(img), use_cls=False)
            if result:
                # Sort by top-y then left-x to preserve reading order
                sorted_boxes = sorted(result, key=lambda r: (round(r[0][0][1] / 12) * 12, r[0][0][0]))
                # Group into lines by approximate Y coordinate
                current_y = None
                line_buf: list[str] = []
                for box, txt, conf in sorted_boxes:
                    y_top = box[0][1]
                    ocr_confidences.append(float(conf))
                    if current_y is None or abs(y_top - current_y) <= 14:
                        line_buf.append(txt)
                        if current_y is None:
                            current_y = y_top
                    else:
                        ocr_lines.append("   ".join(line_buf))
                        line_buf = [txt]
                        current_y = y_top
                if line_buf:
                    ocr_lines.append("   ".join(line_buf))
        raw_text = "\n".join(ocr_lines).strip()

    doc.close()

    base_conf = (
        round(sum(ocr_confidences) / len(ocr_confidences), 3)
        if ocr_confidences
        else 0.98
    )

    # Optional Gemini enhancement if API key is explicitly provided
    api_key = os.environ.get("GEMINI_API_KEY")
    if api_key and os.environ.get("USE_GEMINI_EXTRACTION", "1") == "1":
        gemini_result = _try_gemini_extract(raw_text, api_key, extraction_method, page_count)
        if gemini_result is not None:
            return gemini_result

    return _parse_invoice_text(raw_text, extraction_method, page_count, base_conf)


def _try_gemini_extract(
    raw_text: str, api_key: str, base_method: str, page_count: int
) -> Optional[ExtractedInvoice]:
    try:
        from google import genai
        client = genai.Client(api_key=api_key)
        prompt = (
            "Extract structured invoice fields from the text below as JSON matching "
            "the schema: invoice_number, invoice_date (YYYY-MM-DD), due_date, vendor_name, "
            "po_number, currency, subtotal (float), tax_amount (float), tax_rate (float), "
            "tax_mode ('separate'|'embedded'|'none'), total_amount (float), "
            "line_items ([{description, quantity, unit_price, amount}]).\n\n"
            f"INVOICE TEXT:\n{raw_text}"
        )
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config={"response_mime_type": "application/json"},
        )
        import json
        data = json.loads(resp.text)
        items = [LineItem(**i) for i in data.get("line_items", [])]
        return ExtractedInvoice(
            extraction_method=f"{base_method}+gemini_llm",
            raw_text_preview=raw_text[:1500],
            page_count=page_count,
            invoice_number=data.get("invoice_number"),
            invoice_date=data.get("invoice_date"),
            due_date=data.get("due_date"),
            vendor_name=data.get("vendor_name"),
            po_number=data.get("po_number"),
            currency=data.get("currency") or "USD",
            subtotal=data.get("subtotal"),
            tax_amount=data.get("tax_amount"),
            tax_rate=data.get("tax_rate"),
            tax_mode=data.get("tax_mode") or "unknown",
            total_amount=data.get("total_amount"),
            line_items=items,
            field_confidence={
                "invoice_number": 0.96 if data.get("invoice_number") else 0.0,
                "vendor_name": 0.96 if data.get("vendor_name") else 0.0,
                "po_number": 0.95 if data.get("po_number") else 0.0,
                "total_amount": 0.97 if data.get("total_amount") is not None else 0.0,
            },
        )
    except Exception:
        return None


def _parse_money(val: str) -> Optional[float]:
    cleaned = re.sub(r"[^\d.]", "", val.replace(",", ""))
    if not cleaned:
        return None
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


def _parse_invoice_text(
    text: str, extraction_method: str, page_count: int, base_conf: float
) -> ExtractedInvoice:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    joined = "\n".join(lines)

    # 1. Invoice Number
    inv_match = re.search(
        r"(?:Invoice\s*(?:Number|No\.?|#)|INV\s*#?)\s*[:\-]?\s*([A-Z]{2,5}(?:-[A-Z0-9]{2,8})+|\d{4,10})",
        joined,
        re.IGNORECASE,
    )
    invoice_number = inv_match.group(1).strip() if inv_match else None
    if invoice_number and invoice_number.upper() in {"DATE", "TOTAL", "DUE", "N/A", "NONE", "MISSING"}:
        invoice_number = None

    # 2. Invoice Date & Due Date
    date_match = re.search(
        r"(?:Invoice\s*Date|Date\s*of\s*Issue|Issue\s*Date)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})",
        joined,
        re.IGNORECASE,
    )
    invoice_date = date_match.group(1).strip() if date_match else None

    due_match = re.search(
        r"(?:Due\s*Date)\s*[:\-]?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})",
        joined,
        re.IGNORECASE,
    )
    due_date = due_match.group(1).strip() if due_match else None

    # 3. PO Number
    po_match = re.search(
        r"(?:PO\s*(?:Number|No\.?|#|Ref)?|Purchase\s*Order)\s*[:\-]?\s*(PO-\d{4}-\d{2,6})",
        joined,
        re.IGNORECASE,
    )
    if not po_match:
        po_match = re.search(r"\b(PO-\d{4}-\d{2,6})\b", joined, re.IGNORECASE)
    po_number = po_match.group(1).upper() if po_match else None

    # 4. Vendor Name
    vendor_name: Optional[str] = None
    v_match = re.search(r"(?:Vendor|From|Supplier)\s*[:\-]\s*(.+)", joined, re.IGNORECASE)
    if v_match:
        vendor_name = v_match.group(1).strip()
    elif lines:
        # Usually the first non-INVOICE header line is the vendor name
        for ln in lines[:5]:
            if not re.match(r"^(INVOICE|TAX INVOICE|BILL TO|REMIT TO|PAGE)", ln, re.IGNORECASE):
                vendor_name = re.sub(r"\s+\bINVOICE\b.*$", "", ln, flags=re.IGNORECASE).strip()
                break

    # 5. Amounts (Subtotal, Tax, Total)
    sub_match = re.search(r"Subtotal\s*[:\-]?\s*\$?\s*([\d,]+\.\d{2})", joined, re.IGNORECASE)
    subtotal = _parse_money(sub_match.group(1)) if sub_match else None

    tax_embedded = bool(
        re.search(
            r"(?:tax\s*included|tax\s*embedded|tax\s*incl\.?|incl\.?\s*tax|prices?\s*include\s+.*?\btax\b)",
            joined,
            re.IGNORECASE,
        )
    )
    tax_match = re.search(
        r"(?:Sales\s*Tax|Tax\s*(?:\(\d+%?\))?|VAT)\s*[:\-]?\s*\$?\s*([\d,]+\.\d{2})",
        joined,
        re.IGNORECASE,
    )
    tax_amount = _parse_money(tax_match.group(1)) if tax_match else None

    total_matches = re.findall(
        r"\b(?:Total\s*Amount\s*Due|Amount\s*Due|Grand\s*Total|Total)\b\s*[:\-]?\s*\$?\s*([\d,]+\.\d{2})",
        joined,
        re.IGNORECASE,
    )
    if total_matches:
        total_amount = _parse_money(total_matches[-1])
    else:
        # Handle tilted OCR lines where amount appears to the left of "Total Amount Due:"
        rev_matches = re.findall(
            r"\$?[ \t]*([\d,]+\.\d{2})[ \t]+[^\n]*\b(?:Total\s*Amount\s*Due|Amount\s*Due|Grand\s*Total|Total)\b",
            joined,
            re.IGNORECASE,
        )
        total_amount = _parse_money(rev_matches[-1]) if rev_matches else None

    if tax_embedded:
        tax_mode = "embedded"
        if tax_amount is None:
            tax_amount = 0.0
    elif tax_amount is not None and tax_amount > 0:
        tax_mode = "separate"
    elif subtotal is not None and total_amount is not None and abs(subtotal - total_amount) < 0.01:
        tax_mode = "none"
        tax_amount = 0.0
    else:
        tax_mode = "unknown"

    tax_rate = (
        round(tax_amount / subtotal, 4)
        if (tax_amount is not None and subtotal and subtotal > 0 and tax_mode == "separate")
        else None
    )

    # 6. Line items extraction
    # Look for lines with: description ... qty ... unit_price ... amount
    line_items: list[LineItem] = []
    item_pattern = re.compile(
        r"^(.{4,65}?)\s{2,}(\d+(?:\.\d+)?)\s+\$?([\d,]+\.\d{2})\s+\$?([\d,]+\.\d{2})$"
    )
    # Also support single-space separated OCR lines
    ocr_item_pattern = re.compile(
        r"^(.{4,65}?)\s+(\d+(?:\.\d+)?)\s+\$?([\d,]+\.\d{2})\s+\$?([\d,]+\.\d{2})$"
    )
    for ln in lines:
        if re.search(r"^(Description|Item|Subtotal|Tax|Total|Amount)", ln, re.IGNORECASE):
            continue
        m = item_pattern.match(ln) or ocr_item_pattern.match(ln)
        if m:
            desc = m.group(1).strip()
            qty = float(m.group(2))
            up = _parse_money(m.group(3)) or 0.0
            amt = _parse_money(m.group(4)) or 0.0
            line_items.append(LineItem(description=desc, quantity=qty, unit_price=up, amount=amt))

    # Fallback: handle multiline PDF text-layer tables where each cell is on its own line
    if not line_items:
        for idx in range(len(lines) - 3):
            a, b, c, d = lines[idx], lines[idx + 1], lines[idx + 2], lines[idx + 3]
            if (
                len(a) > 4
                and not re.match(r"^\$?[\d,]+\.\d{2}$", a)
                and not re.search(r"^(Description|Qty|Quantity|Unit|Amount|Subtotal|Tax|Total)", a, re.I)
                and re.match(r"^\d+(?:\.\d+)?$", b)
                and re.match(r"^\$?[\d,]+\.\d{2}$", c)
                and re.match(r"^\$?[\d,]+\.\d{2}$", d)
            ):
                line_items.append(
                    LineItem(
                        description=a,
                        quantity=float(b),
                        unit_price=_parse_money(c) or 0.0,
                        amount=_parse_money(d) or 0.0,
                    )
                )

    field_confidence = {
        "invoice_number": base_conf if invoice_number else 0.0,
        "invoice_date": base_conf if invoice_date else 0.0,
        "vendor_name": round(base_conf * 0.97, 3) if vendor_name else 0.0,
        "po_number": base_conf if po_number else 0.0,
        "subtotal": base_conf if subtotal is not None else 0.0,
        "total_amount": base_conf if total_amount is not None else 0.0,
        "line_items": round(base_conf * 0.95, 3) if line_items else 0.0,
    }

    return ExtractedInvoice(
        extraction_method=extraction_method,
        raw_text_preview=text[:1500],
        page_count=page_count,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        vendor_name=vendor_name,
        po_number=po_number,
        currency="USD",
        subtotal=subtotal,
        tax_amount=tax_amount,
        tax_rate=tax_rate,
        tax_mode=tax_mode,
        total_amount=total_amount,
        line_items=line_items,
        field_confidence=field_confidence,
    )
