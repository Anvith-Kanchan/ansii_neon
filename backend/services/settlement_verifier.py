"""Settlement verification & neutral discrepancy identification engine."""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List


def _D(v: Any) -> Decimal:
    return Decimal(str(v if v is not None else 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def verify_settlement(
    estimation: Dict[str, Any],
    coverage_analysis: Dict[str, Any],
    clauses: List[Dict[str, Any]],
    settlement_parsed: Dict[str, Any],
) -> Dict[str, Any]:
    meta = settlement_parsed.get("metadata") or {}
    deductions = settlement_parsed.get("deductions") or []
    params = coverage_analysis.get("policy_parameters") or {}
    waiting_periods = coverage_analysis.get("waiting_periods") or []

    estimated_payout = _D(estimation["estimated_insurer_payout"])
    actual_payout = _D(meta.get("approved_amount", 0))
    variance = _D(estimated_payout - actual_payout)

    clause_by_cat: Dict[str, Dict[str, Any]] = {}
    for c in clauses:
        clause_by_cat.setdefault(c["category"], c)

    exempt_cats = set(params.get("proportionate_exempt_categories") or [])
    has_consumables_rider = "CONSUMABLES_RIDER" in clause_by_cat
    deductible_val = float(params.get("deductible_amount") or 0.0)
    copay_pct = float(params.get("copay_percent") or 0.0)
    active_sublimit = params.get("active_sublimit")

    evaluated: List[Dict[str, Any]] = []
    contestable_total = _D(0)

    for ded in deductions:
        desc = ded["item_description"]
        cat = ded["category"]
        ded_amt = _D(ded["deducted_amount"])
        reason = ded.get("stated_reason", "")
        low_reason = reason.lower()

        assessment = "NEEDS_FURTHER_VERIFICATION"
        is_contestable = False
        explanation = ""
        relevant_clause = None
        recommended_action = "Request itemized calculation worksheet from insurer/TPA."

        if any(w in low_reason for w in ["missing", "not submitted", "invoice required", "sticker", "pending document", "document not provided"]):
            assessment, is_contestable = "REQUIRES_DOCUMENTATION", True
            explanation = f"Insurer withheld {ded_amt:,.2f} pending supporting documentation ('{reason}'). Resolvable by submitting the requested supporting invoice/records for reconsideration."
            recommended_action = "Obtain and upload the requested supporting invoice/document from the hospital and submit a supplementary claim."
        elif "proportionate" in low_reason and cat in exempt_cats:
            assessment, is_contestable = "POTENTIALLY_CONTESTABLE", True
            relevant_clause = clause_by_cat.get("PROPORTIONATE_DEDUCTION")
            explanation = f"Insurer applied a proportionate deduction of {ded_amt:,.2f} to '{desc}' ({cat}). However, {relevant_clause['clause_code'] if relevant_clause else 'the policy'} explicitly exempts {cat.lower()} expenses from proportionate room-rent deductions. This discrepancy warrants formal reassessment."
            recommended_action = "Challenge deduction citing the explicit proportionate-deduction exemption clause."
        elif cat == "CONSUMABLES_SURGICAL" and has_consumables_rider and any(w in low_reason for w in ["consumable", "non-payable", "non payable", "excluded"]):
            assessment, is_contestable = "POTENTIALLY_CONTESTABLE", True
            relevant_clause = clause_by_cat.get("CONSUMABLES_RIDER")
            explanation = f"Insurer deducted {ded_amt:,.2f} on '{desc}' as non-payable consumables. However, {relevant_clause['clause_code']} confirms active Surgical Consumables Rider coverage."
            recommended_action = "Submit policy schedule showing active Surgical Consumables Rider and request recalculation."
        elif "waiting period" in low_reason:
            satisfied_wp = next((w for w in waiting_periods if w.get("status") == "SATISFIED"), None)
            if satisfied_wp:
                assessment, is_contestable = "POTENTIALLY_CONTESTABLE", True
                relevant_clause = clause_by_cat.get("WAITING_PERIOD_SPECIFIC") or clause_by_cat.get("WAITING_PERIOD_INITIAL")
                explanation = f"Insurer deducted/rejected {ded_amt:,.2f} citing waiting period ('{reason}'). Policy continuity records indicate {satisfied_wp['elapsed']} elapsed vs {satisfied_wp['required']} required."
                recommended_action = "Attach continuous policy renewal certificates from inception date and request waiting-period re-verification."
            else:
                assessment, is_contestable = "NEEDS_FURTHER_VERIFICATION", False
                relevant_clause = clause_by_cat.get("WAITING_PERIOD_SPECIFIC")
                explanation = "Waiting period applicability could not be fully confirmed from uploaded dates; verify prior policy continuity."
        elif any(w in low_reason for w in ["reasonable and customary", "reasonable & customary", "as per policy terms", "as per tpa", "disallowed as per norms", "excessive charge"]):
            assessment, is_contestable = "INSUFFICIENTLY_EXPLAINED", True
            relevant_clause = clause_by_cat.get("REASONABLE_CUSTOMARY")
            explanation = f"Insurer deducted {ded_amt:,.2f} on '{desc}' citing '{reason}' without specifying a concrete tariff benchmark, agreed hospital package rate, or specific sub-limit formula."
            recommended_action = "Request written tariff comparison / Schedule of Charges (SOC) justifying this deduction, or request reversal."
        elif "co-pay" in low_reason or "copay" in low_reason:
            if copay_pct == 0 and "COPAYMENT" in clause_by_cat:
                assessment, is_contestable = "POTENTIALLY_CONTESTABLE", True
                relevant_clause = clause_by_cat.get("COPAYMENT")
                explanation = f"Insurer deducted {ded_amt:,.2f} as co-payment, whereas {relevant_clause['clause_code']} waives co-payment for network hospitalisations."
                recommended_action = "Cite network hospital status and co-payment waiver clause."
            else:
                assessment = "ALIGNED_WITH_POLICY"
                relevant_clause = clause_by_cat.get("COPAYMENT")
                explanation = f"Co-payment deduction of {ded_amt:,.2f} aligns with the policy's {copay_pct:.0f}% co-payment provision."
        elif cat in ("CONSUMABLES_NON_PAYABLE", "ADMIN_CHARGES"):
            assessment = "ALIGNED_WITH_POLICY"
            relevant_clause = clause_by_cat.get("EXCLUSION_NON_PAYABLE")
            explanation = f"Deduction of {ded_amt:,.2f} for '{desc}' is consistent with standard non-medical/administrative exclusions."
        elif "deductible" in low_reason and deductible_val > 0 and abs(float(ded_amt) - deductible_val) <= 1.0:
            assessment = "ALIGNED_WITH_POLICY"
            relevant_clause = clause_by_cat.get("DEDUCTIBLE")
            explanation = f"Deduction of {ded_amt:,.2f} matches the policy deductible of {deductible_val:,.2f}."
        elif cat == "ROOM_RENT" and ("room rent" in low_reason or "cap" in low_reason or "limit" in low_reason):
            expected_room_cut = _D(estimation["breakdown_totals"].get("room_icu_excess", 0))
            if abs(ded_amt - expected_room_cut) <= Decimal("50.00"):
                assessment = "ALIGNED_WITH_POLICY"
                relevant_clause = clause_by_cat.get("ROOM_RENT_LIMIT")
                explanation = f"Room rent cap deduction ({ded_amt:,.2f}) aligns with the policy daily limit."
            else:
                assessment, is_contestable = "POTENTIALLY_CONTESTABLE", True
                relevant_clause = clause_by_cat.get("ROOM_RENT_LIMIT")
                explanation = f"Room rent deduction ({ded_amt:,.2f}) differs from our policy-based calculation ({expected_room_cut:,.2f}). Request the insurer's day-count and room-limit breakdown."
        elif "proportionate" in low_reason and cat in ("SURGERY", "DOCTOR_FEE") and cat not in exempt_cats:
            assessment = "ALIGNED_WITH_POLICY"
            relevant_clause = clause_by_cat.get("PROPORTIONATE_DEDUCTION")
            explanation = f"Proportionate deduction of {ded_amt:,.2f} on {cat.lower()} is consistent with the room-rent proportionate clause."
        elif ("sub-limit" in low_reason or "sublimit" in low_reason) and active_sublimit:
            assessment = "ALIGNED_WITH_POLICY"
            relevant_clause = clause_by_cat.get("DISEASE_SUBLIMIT")
            explanation = f"Deduction reflects the applicable {active_sublimit['condition']} sub-limit of {active_sublimit['amount']:,.2f}."
        else:
            assessment, is_contestable = "INSUFFICIENTLY_EXPLAINED", True
            explanation = f"Deduction of {ded_amt:,.2f} on '{desc}' ('{reason or 'No reason stated'}') could not be verified against an explicit exclusion clause in the uploaded policy."

        if is_contestable:
            contestable_total += ded_amt

        evaluated.append({
            "deduction_id": ded["id"],
            "item_description": desc,
            "category": cat,
            "billed_amount": ded.get("billed_amount", 0.0),
            "deducted_amount": float(ded_amt),
            "approved_amount": ded.get("approved_amount", 0.0),
            "stated_reason": reason,
            "cited_clause_by_insurer": ded.get("cited_clause"),
            "source_page": ded.get("page_number", 1),
            "assessment": assessment,
            "is_contestable": is_contestable,
            "explanation": explanation,
            "recommended_action": recommended_action,
            "matched_policy_clause": {
                "clause_code": relevant_clause["clause_code"],
                "title": relevant_clause["title"],
                "page_number": relevant_clause["page_number"],
                "verbatim_excerpt": relevant_clause["verbatim_excerpt"],
            } if relevant_clause else None,
        })

    contestable_items = [e for e in evaluated if e["is_contestable"]]
    if not contestable_items and abs(float(variance)) <= 10.0:
        summary = f"The insurer's approved settlement ({actual_payout:,.2f}) aligns closely with the policy-grounded estimate ({estimated_payout:,.2f}). All stated deductions correspond to identifiable policy provisions."
    elif contestable_items:
        summary = (
            f"Variance of {variance:,.2f} observed between estimated payout ({estimated_payout:,.2f}) and insurer settlement ({actual_payout:,.2f}). "
            f"{len(contestable_items)} deduction(s) totalling {contestable_total:,.2f} warrant clarification, supporting documentation, or formal reassessment. "
            "Note: A discrepancy does not automatically imply improper conduct; insurers may hold tariff schedules or clinical notes not present in the uploaded files."
        )
    else:
        summary = f"A net variance of {variance:,.2f} exists between estimated ({estimated_payout:,.2f}) and actual settlement ({actual_payout:,.2f}). Request the detailed settlement calculation sheet from the insurer."

    return {
        "estimated_payout": float(estimated_payout),
        "actual_payout": float(actual_payout),
        "variance_amount": float(variance),
        "contestable_amount": float(contestable_total),
        "contestable_count": len(contestable_items),
        "discrepancies": evaluated,
        "summary_text": summary,
        "neutrality_disclaimer": "This verification compares uploaded documents using deterministic rules. Discrepancies highlight areas warranting clarification or reassessment and do not constitute a legal determination of insurer liability.",
    }
