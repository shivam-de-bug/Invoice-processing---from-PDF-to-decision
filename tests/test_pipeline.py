from __future__ import annotations

import asyncio
from pathlib import Path
import pytest

from engine import store
from engine.models import DecisionStatus
from engine.pipeline import execute_invoice_pipeline_stream
from scripts.generate_demo_data import generate_all_demo_pdfs

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_invoices"


async def _run_pdf(filename: str):
    pdf_bytes = (SAMPLE_DIR / filename).read_bytes()
    final_run = None
    async for ev in execute_invoice_pipeline_stream(pdf_bytes, filename):
        if ev["type"] == "run_complete":
            final_run = ev["run"]
    return final_run


@pytest.fixture(scope="session", autouse=True)
def ensure_pdfs():
    generate_all_demo_pdfs()


@pytest.fixture(autouse=True)
def clean_db():
    store.seed_default_data(reset=True)
    yield


def test_happy_path_acme_cloud():
    run = asyncio.run(_run_pdf("01_happy_path_acme_cloud.pdf"))
    assert run is not None
    assert run["decision"] == DecisionStatus.APPROVED.value
    assert run["matched_po_number"] == "PO-2026-101"
    assert run["extracted"]["extraction_method"] == "text_layer"
    assert run["extracted"]["total_amount"] == 4860.00


def test_scanned_image_pdf_ocr_fallback():
    run = asyncio.run(_run_pdf("02_scanned_apex_logistics.pdf"))
    assert run is not None
    assert run["extracted"]["extraction_method"] == "ocr_vision"
    assert run["decision"] == DecisionStatus.APPROVED.value
    assert run["matched_po_number"] == "PO-2026-102"
    assert run["extracted"]["total_amount"] == 2862.00


def test_split_po_partial_and_close():
    run1 = asyncio.run(_run_pdf("03a_split_po_part1_nova_design.pdf"))
    assert run1["decision"] == DecisionStatus.APPROVED.value
    po_mid = store.get_purchase_order("PO-2026-103")
    assert po_mid.remaining_amount == 4000.00
    assert po_mid.status == "PARTIALLY_INVOICED"

    run2 = asyncio.run(_run_pdf("03b_split_po_part2_nova_design.pdf"))
    assert run2["decision"] == DecisionStatus.APPROVED.value
    po_end = store.get_purchase_order("PO-2026-103")
    assert po_end.remaining_amount == 0.00
    assert po_end.status == "CLOSED"


def test_embedded_tax_and_tolerance():
    run = asyncio.run(_run_pdf("04_embedded_tax_tolerance_vertex.pdf"))
    assert run is not None
    assert run["extracted"]["tax_mode"] == "embedded"
    assert run["decision"] == DecisionStatus.APPROVED.value
    assert run["matched_po_number"] == "PO-2026-104"


def test_implied_po_and_human_override():
    run = asyncio.run(_run_pdf("05_implied_po_brightstar.pdf"))
    assert run is not None
    assert run["decision"] == DecisionStatus.NEEDS_REVIEW.value
    assert run["matched_po_number"] == "PO-2026-105"
    assert run["po_match_method"] == "implied_semantic"

    updated = store.apply_human_override(
        run_id=run["run_id"],
        new_decision=DecisionStatus.APPROVED,
        reviewer="AP Analyst",
        note="Confirmed implied PO.",
        po_number="PO-2026-105",
    )
    assert updated.decision == DecisionStatus.APPROVED
    po = store.get_purchase_order("PO-2026-105")
    assert po.status == "CLOSED"


def test_missing_critical_fields_rejected():
    run = asyncio.run(_run_pdf("06_missing_fields_incomplete.pdf"))
    assert run is not None
    assert run["decision"] == DecisionStatus.REJECTED.value


def test_duplicate_detection():
    run1 = asyncio.run(_run_pdf("01_happy_path_acme_cloud.pdf"))
    assert run1["decision"] == DecisionStatus.APPROVED.value
    run2 = asyncio.run(_run_pdf("01_happy_path_acme_cloud.pdf"))
    assert run2["decision"] == DecisionStatus.REJECTED.value
    assert "Duplicate" in run2["decision_headline"]
