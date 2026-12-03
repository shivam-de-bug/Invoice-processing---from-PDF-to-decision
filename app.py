from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from engine import store
from engine.models import DecisionStatus
from engine.pipeline import execute_invoice_pipeline_stream

BASE_DIR = Path(__file__).resolve().parent
SAMPLE_DIR = BASE_DIR / "sample_invoices"
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="LedgerFlow AP — Invoice-to-Decision Engine", version="1.0.0")


@app.on_event("startup")
def on_startup() -> None:
    store.seed_default_data(reset=False)
    if not SAMPLE_DIR.exists() or not any(SAMPLE_DIR.glob("*.pdf")):
        from scripts.generate_demo_data import generate_all_demo_pdfs
        generate_all_demo_pdfs()
    from engine.extractor import warm_ocr_engine
    warm_ocr_engine()


class OverrideRequest(BaseModel):
    decision: DecisionStatus
    reviewer: str = "AP Analyst"
    note: str = ""
    po_number: Optional[str] = None


@app.get("/", response_class=HTMLResponse)
def serve_ui() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>UI not found</h1>", status_code=404)
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/samples")
def list_samples() -> list[dict]:
    if not SAMPLE_DIR.exists():
        return []
    descriptions = {
        "01_happy_path_acme_cloud.pdf": {
            "label": "01 · Happy Path (Acme Cloud)",
            "badge": "Expected: Approved",
            "hint": "Clean digital PDF, explicit PO-2026-101, 8% separate tax",
        },
        "02_scanned_apex_logistics.pdf": {
            "label": "02 · Scanned Image PDF (Apex)",
            "badge": "Edge: OCR Vision",
            "hint": "Zero text layer, tilted raster scan → RapidOCR fallback",
        },
        "03a_split_po_part1_nova_design.pdf": {
            "label": "03a · Split PO Part 1 (Nova)",
            "badge": "Edge: Partial PO",
            "hint": "$6,000 of $10,000 PO-2026-103 → leaves $4,000 remaining",
        },
        "03b_split_po_part2_nova_design.pdf": {
            "label": "03b · Split PO Part 2 (Nova)",
            "badge": "Edge: Closes PO",
            "hint": "$4,000 final milestone → closes PO-2026-103",
        },
        "04_embedded_tax_tolerance_vertex.pdf": {
            "label": "04 · Embedded Tax & Tolerance",
            "badge": "Edge: +1.5% Tol.",
            "hint": "Tax embedded in unit price + 1.5% variance (within 2%)",
        },
        "05_implied_po_brightstar.pdf": {
            "label": "05 · Implied PO & Alias (BrightStar)",
            "badge": "Edge: Review",
            "hint": "Omits PO# + uses trade alias → semantic PO match",
        },
        "06_missing_fields_incomplete.pdf": {
            "label": "06 · Missing Critical Fields",
            "badge": "Edge: Rejected",
            "hint": "No Invoice # and no Total Amount → hard reject",
        },
    }
    out = []
    for p in sorted(SAMPLE_DIR.glob("*.pdf")):
        meta = descriptions.get(p.name, {"label": p.name, "badge": "Sample", "hint": ""})
        out.append({"filename": p.name, **meta})
    return out


@app.get("/api/samples/{filename}")
def get_sample_pdf(filename: str):
    target = (SAMPLE_DIR / filename).resolve()
    if not target.is_file() or target.parent != SAMPLE_DIR.resolve():
        raise HTTPException(status_code=404, detail="Sample PDF not found")
    return FileResponse(str(target), media_type="application/pdf", filename=filename)


@app.post("/api/runs/stream")
async def run_uploaded_pdf(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a valid PDF file.")
    pdf_bytes = await file.read()

    async def event_stream():
        async for ev in execute_invoice_pipeline_stream(pdf_bytes, file.filename):
            yield f"data: {json.dumps(ev)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/runs/sample/{filename}")
async def run_sample_pdf(filename: str):
    target = (SAMPLE_DIR / filename).resolve()
    if not target.is_file() or target.parent != SAMPLE_DIR.resolve():
        raise HTTPException(status_code=404, detail="Sample PDF not found")
    pdf_bytes = target.read_bytes()

    async def event_stream():
        async for ev in execute_invoice_pipeline_stream(pdf_bytes, filename):
            yield f"data: {json.dumps(ev)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/api/runs")
def get_runs():
    return [r.model_dump() for r in store.list_runs()]


@app.get("/api/runs/{run_id}")
def get_run_detail(run_id: str):
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run.model_dump()


@app.post("/api/runs/{run_id}/override")
def override_run(run_id: str, req: OverrideRequest):
    updated = store.apply_human_override(
        run_id=run_id,
        new_decision=req.decision,
        reviewer=req.reviewer,
        note=req.note,
        po_number=req.po_number,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Run not found")
    return updated.model_dump()


@app.get("/api/ledger")
def get_ledger():
    return {
        "vendors": [v.model_dump() for v in store.list_vendors()],
        "purchase_orders": [po.model_dump() for po in store.list_purchase_orders()],
    }


@app.post("/api/demo/reset")
def reset_demo():
    store.seed_default_data(reset=True)
    return {"status": "ok", "message": "Demo database reset to clean initial state."}


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


if __name__ == "__main__":
    import os
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=False)
