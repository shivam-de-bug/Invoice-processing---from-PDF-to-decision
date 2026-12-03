from __future__ import annotations

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class DecisionStatus(str, Enum):
    APPROVED = "APPROVED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    REJECTED = "REJECTED"


class RuleOutcome(str, Enum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


class LineItem(BaseModel):
    description: str
    quantity: float = 1.0
    unit_price: float = 0.0
    amount: float = 0.0


class ExtractedFieldMeta(BaseModel):
    value: Any
    confidence: float = Field(ge=0.0, le=1.0)
    source: str = "text_layer"  # text_layer | ocr_vision | gemini_llm


class ExtractedInvoice(BaseModel):
    extraction_method: str  # text_layer | ocr_vision | gemini_llm
    raw_text_preview: str = ""
    page_count: int = 1
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    vendor_name: Optional[str] = None
    po_number: Optional[str] = None
    currency: str = "USD"
    subtotal: Optional[float] = None
    tax_amount: Optional[float] = None
    tax_rate: Optional[float] = None
    tax_mode: str = "unknown"  # separate | embedded | none | unknown
    total_amount: Optional[float] = None
    line_items: list[LineItem] = Field(default_factory=list)
    field_confidence: dict[str, float] = Field(default_factory=dict)


class RuleCheck(BaseModel):
    rule_id: str
    name: str
    outcome: RuleOutcome
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class StageEvent(BaseModel):
    stage_id: str
    stage_name: str
    status: str  # running | completed | warning | failed
    duration_ms: int = 0
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


class Vendor(BaseModel):
    vendor_id: str
    legal_name: str
    aliases: list[str] = Field(default_factory=list)
    status: str = "active"  # active | suspended | unapproved
    default_tax_mode: str = "separate"
    tolerance_pct: float = 0.02  # 2% default tolerance
    payment_terms: str = "Net 30"


class PurchaseOrder(BaseModel):
    po_number: str
    vendor_id: str
    vendor_name: str
    issue_date: str
    currency: str = "USD"
    expected_items: list[LineItem] = Field(default_factory=list)
    subtotal_amount: float
    tax_amount: float
    total_amount: float
    invoiced_amount: float = 0.0
    remaining_amount: float
    status: str = "OPEN"  # OPEN | PARTIALLY_INVOICED | CLOSED


class RunRecord(BaseModel):
    run_id: str
    created_at: str
    filename: str
    file_hash: str
    decision: DecisionStatus
    decision_headline: str
    decision_reasoning: str
    recommended_action: str
    matched_vendor_id: Optional[str] = None
    matched_vendor_name: Optional[str] = None
    matched_po_number: Optional[str] = None
    po_match_method: Optional[str] = None  # explicit | implied_semantic | none
    po_match_confidence: Optional[float] = None
    extracted: ExtractedInvoice
    rules: list[RuleCheck] = Field(default_factory=list)
    stages: list[StageEvent] = Field(default_factory=list)
    human_override: Optional[dict[str, Any]] = None
    total_duration_ms: int = 0
