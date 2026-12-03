from __future__ import annotations

from typing import Optional, Tuple
from rapidfuzz import fuzz

from engine.models import (
    DecisionStatus,
    ExtractedInvoice,
    PurchaseOrder,
    RuleCheck,
    RuleOutcome,
    Vendor,
)
from engine import store


def match_vendor(vendor_name: Optional[str], vendors: list[Vendor]) -> Tuple[Optional[Vendor], float]:
    if not vendor_name:
        return None, 0.0
    target = vendor_name.strip().lower()
    best_vendor: Optional[Vendor] = None
    best_score = 0.0
    for v in vendors:
        candidates = [v.legal_name] + v.aliases
        for cand in candidates:
            score = fuzz.token_sort_ratio(target, cand.lower()) / 100.0
            if score > best_score:
                best_score = score
                best_vendor = v
    if best_score >= 0.72:
        return best_vendor, round(best_score, 3)
    return None, round(best_score, 3)


def match_implied_po(
    extracted: ExtractedInvoice, vendor_pos: list[PurchaseOrder]
) -> Tuple[Optional[PurchaseOrder], float]:
    """When PO# is omitted, score open vendor POs by line-item semantic similarity."""
    if not vendor_pos:
        return None, 0.0
    inv_text = " ".join(li.description.lower() for li in extracted.line_items)
    if not inv_text:
        inv_text = extracted.raw_text_preview.lower()

    best_po: Optional[PurchaseOrder] = None
    best_score = 0.0
    for po in vendor_pos:
        po_text = " ".join(li.description.lower() for li in po.expected_items)
        item_sim = fuzz.token_set_ratio(inv_text, po_text) / 100.0
        # Bonus if total fits within remaining PO balance
        amt_bonus = 0.0
        if extracted.total_amount is not None and po.remaining_amount > 0:
            if extracted.total_amount <= po.remaining_amount * 1.05:
                amt_bonus = 0.15
        score = min(1.0, round(item_sim * 0.85 + amt_bonus, 3))
        if score > best_score:
            best_score = score
            best_po = po
    if best_score >= 0.60:
        return best_po, best_score
    return None, best_score


def evaluate_invoice_rules(
    extracted: ExtractedInvoice,
    file_hash: str,
) -> Tuple[
    DecisionStatus,
    str,
    str,
    str,
    list[RuleCheck],
    Optional[Vendor],
    Optional[PurchaseOrder],
    str,
    float,
]:
    rules: list[RuleCheck] = []
    vendors = store.list_vendors()

    # ── Rule 1: Completeness & Critical Fields ────────────────────────────────
    missing_fields: list[str] = []
    if not extracted.invoice_number:
        missing_fields.append("invoice_number")
    if not extracted.invoice_date:
        missing_fields.append("invoice_date")
    if not extracted.vendor_name:
        missing_fields.append("vendor_name")
    if extracted.total_amount is None:
        missing_fields.append("total_amount")

    if missing_fields:
        rules.append(
            RuleCheck(
                rule_id="R1_COMPLETENESS",
                name="Required Fields Completeness",
                outcome=RuleOutcome.FAIL,
                summary=f"Missing critical invoice fields: {', '.join(missing_fields)}.",
                details={"missing_fields": missing_fields},
            )
        )
    else:
        rules.append(
            RuleCheck(
                rule_id="R1_COMPLETENESS",
                name="Required Fields Completeness",
                outcome=RuleOutcome.PASS,
                summary="All required header fields (Invoice #, Date, Vendor, Total) extracted.",
                details={"invoice_number": extracted.invoice_number, "total_amount": extracted.total_amount},
            )
        )

    # ── Rule 2: Internal Arithmetic Sanity ────────────────────────────────────
    if extracted.line_items and extracted.total_amount is not None:
        items_sum = round(sum(li.amount for li in extracted.line_items), 2)
        expected_total = round(
            items_sum + (extracted.tax_amount if extracted.tax_mode == "separate" and extracted.tax_amount else 0.0),
            2,
        )
        diff = round(abs(expected_total - extracted.total_amount), 2)
        if diff <= 0.05:
            rules.append(
                RuleCheck(
                    rule_id="R2_MATH_SANITY",
                    name="Line-Item & Tax Math Check",
                    outcome=RuleOutcome.PASS,
                    summary=f"Line items (${items_sum:,.2f}) + {extracted.tax_mode} tax reconcile to ${extracted.total_amount:,.2f}.",
                    details={"items_sum": items_sum, "tax_mode": extracted.tax_mode, "total": extracted.total_amount},
                )
            )
        else:
            rules.append(
                RuleCheck(
                    rule_id="R2_MATH_SANITY",
                    name="Line-Item & Tax Math Check",
                    outcome=RuleOutcome.WARN,
                    summary=f"Line-item sum + tax (${expected_total:,.2f}) differs from stated total (${extracted.total_amount:,.2f}) by ${diff:,.2f}.",
                    details={"items_sum": items_sum, "expected_total": expected_total, "stated_total": extracted.total_amount},
                )
            )

    # ── Rule 3: Approved Vendor Verification ──────────────────────────────────
    matched_vendor, vendor_score = match_vendor(extracted.vendor_name, vendors)
    if not matched_vendor:
        rules.append(
            RuleCheck(
                rule_id="R3_VENDOR_VERIFY",
                name="Approved Vendor Registry",
                outcome=RuleOutcome.FAIL,
                summary=f"Vendor '{extracted.vendor_name or 'Unknown'}' not found in approved vendor registry.",
                details={"best_fuzzy_score": vendor_score},
            )
        )
    elif matched_vendor.status != "active":
        rules.append(
            RuleCheck(
                rule_id="R3_VENDOR_VERIFY",
                name="Approved Vendor Registry",
                outcome=RuleOutcome.FAIL,
                summary=f"Vendor '{matched_vendor.legal_name}' is currently '{matched_vendor.status}'.",
                details={"vendor_id": matched_vendor.vendor_id, "status": matched_vendor.status},
            )
        )
    else:
        exact = matched_vendor.legal_name.lower() == (extracted.vendor_name or "").strip().lower()
        rules.append(
            RuleCheck(
                rule_id="R3_VENDOR_VERIFY",
                name="Approved Vendor Registry",
                outcome=RuleOutcome.PASS if exact else RuleOutcome.WARN,
                summary=(
                    f"Verified active vendor {matched_vendor.legal_name} ({matched_vendor.vendor_id})."
                    if exact
                    else f"Matched trade name '{extracted.vendor_name}' → {matched_vendor.legal_name} ({int(vendor_score*100)}% confidence)."
                ),
                details={"vendor_id": matched_vendor.vendor_id, "match_score": vendor_score},
            )
        )

    # ── Rule 4: Duplicate & Near-Duplicate Detection ──────────────────────────
    dups = store.find_duplicate_runs(
        vendor_id=matched_vendor.vendor_id if matched_vendor else None,
        invoice_number=extracted.invoice_number,
        total_amount=extracted.total_amount,
        file_hash=file_hash,
    )
    if dups:
        prior = dups[0]
        rules.append(
            RuleCheck(
                rule_id="R4_DUPLICATE_CHECK",
                name="Duplicate & Near-Duplicate Detection",
                outcome=RuleOutcome.FAIL,
                summary=f"Duplicate detected: matches prior run {prior.run_id} (Invoice {prior.extracted.invoice_number or 'N/A'}, ${prior.extracted.total_amount or 0:,.2f}, status {prior.decision.value}).",
                details={"prior_run_id": prior.run_id, "prior_decision": prior.decision.value},
            )
        )
    else:
        rules.append(
            RuleCheck(
                rule_id="R4_DUPLICATE_CHECK",
                name="Duplicate & Near-Duplicate Detection",
                outcome=RuleOutcome.PASS,
                summary="No duplicate or near-duplicate invoices found in AP history.",
            )
        )

    # ── Rule 5: PO Matching, Split-PO & Tolerance Reconciliation ──────────────
    matched_po: Optional[PurchaseOrder] = None
    po_match_method = "none"
    po_match_conf = 0.0

    if extracted.po_number:
        matched_po = store.get_purchase_order(extracted.po_number)
        if matched_po:
            po_match_method = "explicit"
            po_match_conf = 1.0
    elif matched_vendor:
        open_pos = store.get_vendor_open_pos(matched_vendor.vendor_id)
        matched_po, po_match_conf = match_implied_po(extracted, open_pos)
        if matched_po:
            po_match_method = "implied_semantic"

    if not matched_po:
        rules.append(
            RuleCheck(
                rule_id="R5_PO_MATCH",
                name="Purchase Order Matching",
                outcome=RuleOutcome.FAIL,
                summary=(
                    f"Referenced PO '{extracted.po_number}' does not exist in procurement ledger."
                    if extracted.po_number
                    else "No PO number provided and no open vendor PO could be confidently matched."
                ),
            )
        )
    else:
        if po_match_method == "explicit":
            rules.append(
                RuleCheck(
                    rule_id="R5_PO_MATCH",
                    name="Purchase Order Matching",
                    outcome=RuleOutcome.PASS,
                    summary=f"Explicitly matched to {matched_po.po_number} (Remaining balance: ${matched_po.remaining_amount:,.2f} of ${matched_po.total_amount:,.2f}).",
                    details={"po_number": matched_po.po_number, "remaining_before": matched_po.remaining_amount},
                )
            )
        else:
            rules.append(
                RuleCheck(
                    rule_id="R5_PO_MATCH",
                    name="Purchase Order Matching",
                    outcome=RuleOutcome.WARN,
                    summary=f"PO# omitted on invoice — implied match to {matched_po.po_number} via line-item similarity ({int(po_match_conf*100)}% confidence).",
                    details={"po_number": matched_po.po_number, "confidence": po_match_conf},
                )
            )

        # Check remaining balance & tolerance (supports Split POs!)
        if extracted.total_amount is not None:
            tol_pct = matched_vendor.tolerance_pct if matched_vendor else 0.02
            allowed_max = round(matched_po.remaining_amount * (1.0 + tol_pct), 2)
            variance = round(extracted.total_amount - matched_po.remaining_amount, 2)
            variance_pct = round((variance / matched_po.remaining_amount) * 100, 2) if matched_po.remaining_amount > 0 else 100.0

            if matched_po.remaining_amount <= 0.01:
                rules.append(
                    RuleCheck(
                        rule_id="R6_PO_BALANCE_TOLERANCE",
                        name="PO Balance & Tolerance Check",
                        outcome=RuleOutcome.FAIL,
                        summary=f"{matched_po.po_number} is already fully invoiced ($0.00 remaining). Over-billing of ${extracted.total_amount:,.2f}.",
                        details={"remaining": matched_po.remaining_amount, "invoice_total": extracted.total_amount},
                    )
                )
            elif extracted.total_amount <= matched_po.remaining_amount:
                is_partial = extracted.total_amount < (matched_po.remaining_amount - 0.01)
                new_rem = round(matched_po.remaining_amount - extracted.total_amount, 2)
                rules.append(
                    RuleCheck(
                        rule_id="R6_PO_BALANCE_TOLERANCE",
                        name="PO Balance & Tolerance Check",
                        outcome=RuleOutcome.PASS,
                        summary=(
                            f"Partial/Split PO invoice (${extracted.total_amount:,.2f} of ${matched_po.remaining_amount:,.2f} remaining). Post-approval balance: ${new_rem:,.2f}."
                            if is_partial
                            else f"Exact match to remaining PO balance (${extracted.total_amount:,.2f}). PO will close."
                        ),
                        details={"is_partial": is_partial, "remaining_after": new_rem},
                    )
                )
            elif extracted.total_amount <= allowed_max:
                rules.append(
                    RuleCheck(
                        rule_id="R6_PO_BALANCE_TOLERANCE",
                        name="PO Balance & Tolerance Check",
                        outcome=RuleOutcome.PASS,
                        summary=f"Invoice (${extracted.total_amount:,.2f}) is +{variance_pct}% (${variance:,.2f}) above PO remaining (${matched_po.remaining_amount:,.2f}), within {int(tol_pct*100)}% tolerance.",
                        details={"variance": variance, "variance_pct": variance_pct, "tolerance_pct": tol_pct * 100},
                    )
                )
            else:
                rules.append(
                    RuleCheck(
                        rule_id="R6_PO_BALANCE_TOLERANCE",
                        name="PO Balance & Tolerance Check",
                        outcome=RuleOutcome.FAIL,
                        summary=f"Invoice (${extracted.total_amount:,.2f}) exceeds PO remaining (${matched_po.remaining_amount:,.2f}) by +{variance_pct}% (${variance:,.2f}), breaching {int(tol_pct*100)}% tolerance.",
                        details={"variance": variance, "variance_pct": variance_pct, "tolerance_pct": tol_pct * 100},
                    )
                )

    # ── Final Decision Synthesis ──────────────────────────────────────────────
    failed = [r for r in rules if r.outcome == RuleOutcome.FAIL]
    warned = [r for r in rules if r.outcome == RuleOutcome.WARN]

    has_missing = any(r.rule_id == "R1_COMPLETENESS" and r.outcome == RuleOutcome.FAIL for r in rules)
    has_dup = any(r.rule_id == "R4_DUPLICATE_CHECK" and r.outcome == RuleOutcome.FAIL for r in rules)
    has_vendor_fail = any(r.rule_id == "R3_VENDOR_VERIFY" and r.outcome == RuleOutcome.FAIL for r in rules)
    has_implied_po = po_match_method == "implied_semantic"

    if has_dup:
        decision = DecisionStatus.REJECTED
        headline = "Rejected — Duplicate Invoice Detected"
        reasoning = failed[0].summary + " Blocked automatically to prevent double payment."
        action = "Do not pay. Archive as duplicate and notify AP lead if unexpected."
    elif has_missing:
        decision = DecisionStatus.REJECTED
        headline = "Rejected — Missing Critical Invoice Fields"
        reasoning = failed[0].summary + " Cannot safely book an invoice without mandatory identifiers and total."
        action = "Request a corrected invoice PDF from the vendor containing all required fields."
    elif has_vendor_fail:
        decision = DecisionStatus.REJECTED
        headline = "Rejected — Unapproved or Suspended Vendor"
        reasoning = next(r.summary for r in failed if r.rule_id == "R3_VENDOR_VERIFY")
        action = "Route to Procurement for vendor onboarding/reactivation before payment."
    elif failed:
        decision = DecisionStatus.NEEDS_REVIEW
        headline = "Flagged for AP Review — Policy / PO Exception"
        reasoning = " ".join(r.summary for r in failed)
        action = "AP Analyst to verify variance or PO status and either approve override or reject."
    elif has_implied_po or warned:
        decision = DecisionStatus.NEEDS_REVIEW
        headline = "Flagged for AP Review — Implied PO / Soft Warning"
        reasoning = " ".join(r.summary for r in warned)
        action = f"Confirm implied match to {matched_po.po_number if matched_po else 'PO'} and click Approve Override."
    else:
        decision = DecisionStatus.APPROVED
        headline = f"Approved — Auto-Reconciled to {matched_po.po_number if matched_po else 'PO'}"
        reasoning = (
            f"Invoice {extracted.invoice_number} from {matched_vendor.legal_name} "
            f"(${extracted.total_amount:,.2f}, {extracted.tax_mode} tax) passed all {len(rules)} AP controls "
            f"via {extracted.extraction_method}."
        )
        action = "Auto-post to ERP and schedule payment per vendor terms."

    return (
        decision,
        headline,
        reasoning,
        action,
        rules,
        matched_vendor,
        matched_po,
        po_match_method,
        po_match_conf,
    )
