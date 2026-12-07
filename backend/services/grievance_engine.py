"""Evidence-backed grievance & reconsideration draft generator aligned with IRDAI escalation workflows."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Dict, List

from backend import config


def generate_grievance_draft(
    claim: Dict[str, Any],
    verification: Dict[str, Any],
    documents: List[Dict[str, Any]],
) -> Dict[str, Any]:
    sym = config.CURRENCY_SYMBOL
    contestable = [d for d in verification.get("discrepancies", []) if d.get("is_contestable")]
    disputed_total = round(sum(float(d["deducted_amount"]) for d in contestable), 2)
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    recipient = f"Grievance Redressal Officer (GRO) / Claims Reassessment Desk, {claim['insurer_name']}"
    subject = (
        f"Request for Claim Reassessment & Clarification — Claim {claim['claim_number']} "
        f"(Policy {claim['policy_number']}) — Disputed Amount: {sym}{disputed_total:,.2f}"
    )

    points_lines: List[str] = []
    evidence_checklist: List[Dict[str, Any]] = [
        {"item": "Copy of Health Insurance Policy Schedule & Policy Wordings", "required": True, "available": any(d["doc_type"] == "policy" for d in documents)},
        {"item": "Itemised Hospital Final Bill with payment receipts", "required": True, "available": any(d["doc_type"] == "hospital_bill" for d in documents)},
        {"item": "Hospital Discharge Summary", "required": True, "available": any(d["doc_type"] == "discharge_summary" for d in documents)},
        {"item": "Insurer Claim Settlement Statement / Deduction Letter", "required": True, "available": any(d["doc_type"] in ("settlement_statement", "deduction_letter") for d in documents)},
    ]

    for idx, item in enumerate(contestable, start=1):
        clause = item.get("matched_policy_clause")
        if clause:
            excerpt_clean = str(clause["verbatim_excerpt"]).replace('"', "'")
            clause_line = (
                f"   - Relevant Policy Provision: {clause['clause_code']} ({clause['title']}, Page {clause['page_number']}):\n"
                f'     "{excerpt_clean}"'
            )
        else:
            clause_line = "   - Relevant Policy Provision: No explicit exclusion clause supporting this deduction was identified in the uploaded policy."

        points_lines.append(
            f"{idx}. {item['item_description']} — Deducted Amount: {sym}{item['deducted_amount']:,.2f}\n"
            f"   - Assessment Category: {item['assessment'].replace('_', ' ').title()}\n"
            f"   - Insurer Stated Reason: {item['stated_reason'] or 'Not specified'}\n"
            f"   - Grounded Basis for Reassessment: {item['explanation']}\n"
            f"{clause_line}\n"
            f"   - Requested Resolution: {item['recommended_action']}"
        )

        if item["assessment"] == "REQUIRES_DOCUMENTATION":
            evidence_checklist.append({
                "item": f"Supporting Hospital Invoice / Barcode Sticker for: {item['item_description']}",
                "required": True,
                "available": any(d["doc_type"] == "supporting_evidence" for d in documents),
            })
        elif "waiting period" in (item.get("stated_reason") or "").lower():
            evidence_checklist.append({
                "item": "Continuous Prior Policy Renewal Certificates from Original Inception Date",
                "required": True,
                "available": False,
            })

    if not contestable:
        letter_body = (
            f"Date: {today_str}\n\n"
            f"To,\n{recipient}\n\n"
            f"Subject: Request for Detailed Settlement Calculation Sheet — Claim {claim['claim_number']}\n\n"
            f"Dear Sir/Madam,\n\n"
            f"With reference to Claim {claim['claim_number']} under Policy {claim['policy_number']} for patient "
            f"{claim['patient_name']} (Hospital: {claim['hospital_name']}), I kindly request the complete line-by-line "
            f"settlement worksheet for my records.\n\n"
            f"Sincerely,\n{claim['patient_name']}\n"
        )
    else:
        joined_points = "\n\n".join(points_lines)
        stay_info = (
            f" from {claim['admission_date']} to {claim['discharge_date']}"
            if claim.get("admission_date") and claim.get("discharge_date")
            else ""
        )
        letter_body = (
            f"Date: {today_str}\n\n"
            f"To,\n{recipient}\n\n"
            f"Subject: {subject}\n\n"
            f"Dear Sir/Madam,\n\n"
            f"I am writing to formally request a reassessment and line-by-line clarification regarding the claim settlement "
            f"issued for Claim No. {claim['claim_number']} under Policy No. {claim['policy_number']} for patient "
            f"{claim['patient_name']}, hospitalised at {claim['hospital_name']}{stay_info}.\n\n"
            f"Claim Financial Summary:\n"
            f"- Total Hospital Billed Amount: {sym}{claim.get('total_billed', 0):,.2f}\n"
            f"- Policy-Grounded Estimated Admissible Payout: {sym}{verification['estimated_payout']:,.2f}\n"
            f"- Actual Insurer Approved Amount: {sym}{verification['actual_payout']:,.2f}\n"
            f"- Total Amount Requested for Reassessment: {sym}{disputed_total:,.2f}\n\n"
            f"Specific Deductions Warranting Reassessment:\n\n"
            f"{joined_points}\n\n"
            f"Request:\n"
            f"I respectfully request that your team review the enclosed documents and policy clauses cited above, "
            f"either releasing the balance admissible amount of {sym}{disputed_total:,.2f} or providing a written, "
            f"clause-referenced calculation explaining each deduction within the 15-day GRO turnaround window.\n\n"
            f"Thank you for your prompt attention to this matter.\n\n"
            f"Sincerely,\n"
            f"{claim['patient_name']} (Policyholder)\n"
            f"Policy Number: {claim['policy_number']}\n"
            f"Claim Reference: {claim['claim_number']}"
        )

    next_steps = [
        {
            "step": 1,
            "stage": "Review Draft & Assemble Evidence Pack",
            "action": "Verify every cited amount and policy clause above, customize personal contact details, and attach any pending hospital invoices or prior renewal certificates.",
            "timeline": "Day 0",
        },
        {
            "step": 2,
            "stage": "Submit Written Grievance to Insurer GRO",
            "action": "Submit this signed letter and supporting PDFs to the insurer's Grievance Redressal Officer (GRO) via their official email/portal and preserve the dated acknowledgment number. Insurers have 15 days to resolve.",
            "timeline": "Day 1 - Day 15",
        },
        {
            "step": 3,
            "stage": "Escalate via IRDAI Bima Bharosa Portal (Free)",
            "action": "If unresolved after 15 days or unsatisfactory, file a free complaint at bimabharosa.irdai.gov.in (or call toll-free 155255) using your GRO reference token. Beware of unauthorized paid intermediaries.",
            "timeline": "Day 15+",
        },
        {
            "step": 4,
            "stage": "Approach the Insurance Ombudsman (Free, up to ₹50 Lakh)",
            "action": "If the insurer does not respond within 30 days or the resolution remains unsatisfactory, escalate to the jurisdictional Insurance Ombudsman (for eligible personal claims up to ₹50 lakh, provided no parallel court/consumer case is pending).",
            "timeline": "Day 30+ (within 1 year)",
        },
    ]

    return {
        "recipient": recipient,
        "subject": subject,
        "letter_body": letter_body,
        "disputed_amount": disputed_total,
        "contested_items": contestable,
        "evidence_checklist": evidence_checklist,
        "next_steps": next_steps,
    }
