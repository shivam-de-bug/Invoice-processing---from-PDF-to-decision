from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from datetime import datetime, timezone
from typing import AsyncGenerator

from engine.extractor import extract_invoice_from_pdf
from engine.models import DecisionStatus, RunRecord, StageEvent
from engine.rules import evaluate_invoice_rules
from engine import store


async def execute_invoice_pipeline_stream(
    pdf_bytes: bytes,
    filename: str,
) -> AsyncGenerator[dict, None]:
    """
    Executes the 6-stage invoice processing pipeline, yielding real-time stage
    events for the Live Run View and persisting the final RunRecord.
    """
    t_start = time.perf_counter()
    run_id = f"RUN-{uuid.uuid4().hex[:8].upper()}"
    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    stages: list[StageEvent] = []

    # ── Stage 1: Ingestion & PDF Classification ───────────────────────────────
    t0 = time.perf_counter()
    yield {"type": "stage_start", "stage_id": "S1_INGEST", "stage_name": "PDF Ingestion & Classification"}
    await asyncio.sleep(0.05)

    extract_task = asyncio.create_task(asyncio.to_thread(extract_invoice_from_pdf, pdf_bytes))
    while not extract_task.done():
        try:
            await asyncio.wait_for(asyncio.shield(extract_task), timeout=1.5)
        except asyncio.TimeoutError:
            yield {"type": "heartbeat", "stage_id": "S1_INGEST"}
    extracted = await extract_task
    s1_ms = int((time.perf_counter() - t0) * 1000)
    s1 = StageEvent(
        stage_id="S1_INGEST",
        stage_name="PDF Ingestion & Classification",
        status="completed",
        duration_ms=s1_ms,
        message=(
            f"Detected scanned image PDF ({extracted.page_count}p) → ran RapidOCR Vision."
            if "ocr_vision" in extracted.extraction_method
            else f"Detected machine-readable PDF ({extracted.page_count}p) → extracted text layer."
        ),
        data={"extraction_method": extracted.extraction_method, "page_count": extracted.page_count},
    )
    stages.append(s1)
    yield {"type": "stage_done", "stage": s1.model_dump()}

    # ── Stage 2: Structured Field Extraction ──────────────────────────────────
    t0 = time.perf_counter()
    yield {"type": "stage_start", "stage_id": "S2_EXTRACT", "stage_name": "Structured Field Extraction"}
    await asyncio.sleep(0.18)
    s2_ms = int((time.perf_counter() - t0) * 1000)
    s2 = StageEvent(
        stage_id="S2_EXTRACT",
        stage_name="Structured Field Extraction",
        status="completed" if extracted.invoice_number and extracted.total_amount is not None else "warning",
        duration_ms=s2_ms,
        message=(
            f"Extracted Invoice #{extracted.invoice_number or 'MISSING'}, "
            f"Vendor '{extracted.vendor_name or 'MISSING'}', "
            f"Total ${extracted.total_amount:,.2f}"
            if extracted.total_amount is not None
            else f"Partial extraction: missing critical fields (Invoice#={extracted.invoice_number}, Total=MISSING)."
        ),
        data={"extracted": extracted.model_dump()},
    )
    stages.append(s2)
    yield {"type": "stage_done", "stage": s2.model_dump()}

    # ── Stage 3: Rules Evaluation (Vendor, Duplicate, PO, Tolerance) ──────────
    t0 = time.perf_counter()
    yield {"type": "stage_start", "stage_id": "S3_VALIDATE", "stage_name": "Vendor & Duplicate Controls"}
    await asyncio.sleep(0.18)

    (
        decision,
        headline,
        reasoning,
        action,
        rules,
        matched_vendor,
        matched_po,
        po_match_method,
        po_match_conf,
    ) = evaluate_invoice_rules(extracted, file_hash)

    s3_rules = [r for r in rules if r.rule_id in {"R1_COMPLETENESS", "R2_MATH_SANITY", "R3_VENDOR_VERIFY", "R4_DUPLICATE_CHECK"}]
    s3_failed = any(r.outcome.value == "FAIL" for r in s3_rules)
    s3_ms = int((time.perf_counter() - t0) * 1000)
    s3 = StageEvent(
        stage_id="S3_VALIDATE",
        stage_name="Vendor & Duplicate Controls",
        status="failed" if s3_failed else "completed",
        duration_ms=s3_ms,
        message=f"Vendor: {matched_vendor.legal_name if matched_vendor else 'Unmatched'} | {len(s3_rules)} checks evaluated.",
        data={"rules": [r.model_dump() for r in s3_rules]},
    )
    stages.append(s3)
    yield {"type": "stage_done", "stage": s3.model_dump()}

    # ── Stage 4: PO Matching & Split-PO / Tolerance Reconciliation ────────────
    t0 = time.perf_counter()
    yield {"type": "stage_start", "stage_id": "S4_PO_MATCH", "stage_name": "PO Matching & Tolerance Math"}
    await asyncio.sleep(0.18)
    s4_rules = [r for r in rules if r.rule_id in {"R5_PO_MATCH", "R6_PO_BALANCE_TOLERANCE"}]
    s4_failed = any(r.outcome.value == "FAIL" for r in s4_rules)
    s4_warn = any(r.outcome.value == "WARN" for r in s4_rules)
    s4_ms = int((time.perf_counter() - t0) * 1000)
    s4 = StageEvent(
        stage_id="S4_PO_MATCH",
        stage_name="PO Matching & Tolerance Math",
        status="failed" if s4_failed else ("warning" if s4_warn else "completed"),
        duration_ms=s4_ms,
        message=(
            f"Matched {matched_po.po_number} ({po_match_method})"
            if matched_po
            else "No matching Purchase Order found."
        ),
        data={"rules": [r.model_dump() for r in s4_rules]},
    )
    stages.append(s4)
    yield {"type": "stage_done", "stage": s4.model_dump()}

    # ── Stage 5: Final Decision & Ledger Allocation ───────────────────────────
    t0 = time.perf_counter()
    yield {"type": "stage_start", "stage_id": "S5_DECISION", "stage_name": "Decision Synthesis & Ledger Update"}
    await asyncio.sleep(0.15)

    if decision == DecisionStatus.APPROVED and matched_po and extracted.total_amount is not None:
        store.allocate_po_amount(matched_po.po_number, extracted.total_amount)

    s5_ms = int((time.perf_counter() - t0) * 1000)
    s5 = StageEvent(
        stage_id="S5_DECISION",
        stage_name="Decision Synthesis & Ledger Update",
        status="completed" if decision == DecisionStatus.APPROVED else ("warning" if decision == DecisionStatus.NEEDS_REVIEW else "failed"),
        duration_ms=s5_ms,
        message=headline,
        data={"decision": decision.value},
    )
    stages.append(s5)
    yield {"type": "stage_done", "stage": s5.model_dump()}

    total_ms = int((time.perf_counter() - t_start) * 1000)
    record = RunRecord(
        run_id=run_id,
        created_at=datetime.now(timezone.utc).isoformat(),
        filename=filename,
        file_hash=file_hash,
        decision=decision,
        decision_headline=headline,
        decision_reasoning=reasoning,
        recommended_action=action,
        matched_vendor_id=matched_vendor.vendor_id if matched_vendor else None,
        matched_vendor_name=matched_vendor.legal_name if matched_vendor else None,
        matched_po_number=matched_po.po_number if matched_po else None,
        po_match_method=po_match_method,
        po_match_confidence=po_match_conf,
        extracted=extracted,
        rules=rules,
        stages=stages,
        total_duration_ms=total_ms,
    )
    store.save_run(record)
    yield {"type": "run_complete", "run": record.model_dump()}
