"""Policy coverage analysis engine with strict source traceability & epistemic labeling."""
from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Optional


def _parse_date(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(val.strip(), fmt)
        except ValueError:
            continue
    return None


def _months_between(start: datetime, end: datetime) -> float:
    return (end - start).days / 30.4375


def _clause_ref(clause: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not clause:
        return {}
    return {
        "clause_id": clause["id"],
        "document_id": clause["document_id"],
        "clause_code": clause["clause_code"],
        "title": clause["title"],
        "page_number": clause["page_number"],
        "verbatim_excerpt": clause["verbatim_excerpt"],
    }


def analyze_policy_coverage(
    claim: Dict[str, Any],
    documents: List[Dict[str, Any]],
    clauses: List[Dict[str, Any]],
    bill_items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    clause_by_cat: Dict[str, List[Dict[str, Any]]] = {}
    for c in clauses:
        clause_by_cat.setdefault(c["category"], []).append(c)

    doc_types_present = {d["doc_type"] for d in documents}
    discharge_meta: Dict[str, Any] = {}
    bill_meta: Dict[str, Any] = {}
    for d in documents:
        ext = d.get("extracted") or {}
        if d["doc_type"] == "discharge_summary":
            discharge_meta.update(ext.get("metadata") or {})
        elif d["doc_type"] == "hospital_bill":
            bill_meta.update(ext.get("metadata") or {})

    si_clause = (clause_by_cat.get("SUM_INSURED") or [None])[0]
    room_clause = (clause_by_cat.get("ROOM_RENT_LIMIT") or [None])[0]
    prop_clause = (clause_by_cat.get("PROPORTIONATE_DEDUCTION") or [None])[0]
    icu_clause = (clause_by_cat.get("ICU_LIMIT") or [None])[0]
    ded_clause = (clause_by_cat.get("DEDUCTIBLE") or [None])[0]
    copay_clause = (clause_by_cat.get("COPAYMENT") or [None])[0]
    cons_rider_clause = (clause_by_cat.get("CONSUMABLES_RIDER") or [None])[0]
    excl_nonpay_clause = (clause_by_cat.get("EXCLUSION_NON_PAYABLE") or [None])[0]
    wp_spec_clause = (clause_by_cat.get("WAITING_PERIOD_SPECIFIC") or [None])[0]
    wp_init_clause = (clause_by_cat.get("WAITING_PERIOD_INITIAL") or [None])[0]
    sublimit_clauses = clause_by_cat.get("DISEASE_SUBLIMIT") or []

    missing_documents: List[Dict[str, str]] = []
    if "policy" not in doc_types_present:
        missing_documents.append({"doc_type": "policy", "severity": "HIGH", "reason": "Health insurance policy document is missing; coverage rules cannot be verified."})
    if "hospital_bill" not in doc_types_present:
        missing_documents.append({"doc_type": "hospital_bill", "severity": "HIGH", "reason": "Itemised hospital bill is required for expense-level analysis and claim estimation."})
    if "discharge_summary" not in doc_types_present:
        missing_documents.append({"doc_type": "discharge_summary", "severity": "MEDIUM", "reason": "Discharge summary is missing; diagnosis, medical necessity, and waiting period applicability require human verification."})
    if any(it["category"] == "IMPLANT" for it in bill_items) and "supporting_evidence" not in doc_types_present:
        missing_documents.append({"doc_type": "supporting_evidence", "severity": "MEDIUM", "reason": "Implant / IOL charge detected on bill; insurer typically requires the original implant invoice and barcode sticker."})

    admission_dt = _parse_date(claim.get("admission_date") or discharge_meta.get("admission_date"))
    inception_dt = _parse_date(claim.get("policy_inception_date"))
    diagnosis_text = (claim.get("diagnosis") or discharge_meta.get("diagnosis") or "").lower()
    waiting_period_findings: List[Dict[str, Any]] = []

    if wp_init_clause:
        req_days = wp_init_clause["structured_value"].get("waiting_days", 30)
        if admission_dt and inception_dt:
            elapsed_days = (admission_dt - inception_dt).days
            satisfied = elapsed_days >= req_days
            waiting_period_findings.append({
                "type": "INITIAL_WAITING_PERIOD",
                "required": f"{req_days} days",
                "elapsed": f"{elapsed_days} days",
                "status": "SATISFIED" if satisfied else "NOT_SATISFIED_REVIEW_EMERGENCY",
                "epistemic_status": "CONFIRMED" if satisfied else "NEEDS_HUMAN_REVIEW",
                "clause_reference": _clause_ref(wp_init_clause),
                "explanation": (
                    f"Policy was active for {elapsed_days} days before admission (exceeds {req_days}-day initial waiting period)."
                    if satisfied
                    else f"Admission occurred {elapsed_days} days after inception (< {req_days} days). Verify if accidental emergency exemption applies."
                ),
            })
        else:
            waiting_period_findings.append({
                "type": "INITIAL_WAITING_PERIOD",
                "required": f"{req_days} days",
                "elapsed": "Unknown",
                "status": "MISSING_DATES",
                "epistemic_status": "NEEDS_HUMAN_REVIEW",
                "clause_reference": _clause_ref(wp_init_clause),
                "explanation": "Policy inception date or admission date is missing; cannot verify initial waiting period.",
            })

    if wp_spec_clause:
        req_months = wp_spec_clause["structured_value"].get("waiting_months", 24)
        conditions = wp_spec_clause["structured_value"].get("covered_conditions", [])
        matched_cond = next((c for c in conditions if c in diagnosis_text), None)
        if matched_cond:
            if admission_dt and inception_dt:
                elapsed_months = round(_months_between(inception_dt, admission_dt), 1)
                satisfied = elapsed_months >= req_months
                waiting_period_findings.append({
                    "type": "SPECIFIC_ILLNESS_WAITING_PERIOD",
                    "condition": matched_cond,
                    "required": f"{req_months} months",
                    "elapsed": f"{elapsed_months} months",
                    "status": "SATISFIED" if satisfied else "POTENTIALLY_EXCLUDED_WAITING_PERIOD",
                    "epistemic_status": "CONFIRMED" if satisfied else "NEEDS_HUMAN_REVIEW",
                    "clause_reference": _clause_ref(wp_spec_clause),
                    "explanation": (
                        f"Condition '{matched_cond}' has a {req_months}-month waiting period; policy continuity is {elapsed_months} months (satisfied)."
                        if satisfied
                        else f"Condition '{matched_cond}' has a {req_months}-month waiting period, while elapsed coverage is {elapsed_months} months. Confirm prior portability/renewal history."
                    ),
                })
            else:
                waiting_period_findings.append({
                    "type": "SPECIFIC_ILLNESS_WAITING_PERIOD",
                    "condition": matched_cond,
                    "required": f"{req_months} months",
                    "elapsed": "Unknown",
                    "status": "MISSING_DATES",
                    "epistemic_status": "NEEDS_HUMAN_REVIEW",
                    "clause_reference": _clause_ref(wp_spec_clause),
                    "explanation": f"Diagnosis mentions '{matched_cond}', which carries a {req_months}-month waiting period, but policy inception/admission dates are missing.",
                })

    room_daily_cap = room_clause["structured_value"].get("daily_cap", 0.0) if room_clause else 0.0
    icu_daily_cap = icu_clause["structured_value"].get("daily_cap", 0.0) if icu_clause else 0.0
    exempt_from_prop = set((prop_clause["structured_value"].get("exempt_categories") or []) if prop_clause else [])
    prop_applies_to = set((prop_clause["structured_value"].get("applies_to") or ["SURGERY", "DOCTOR_FEE"]) if prop_clause else [])

    room_excess_ratio = 0.0
    actual_room_rate = 0.0
    room_items = [it for it in bill_items if it["category"] == "ROOM_RENT"]
    if room_items and room_daily_cap > 0:
        total_room_days = sum(max(1.0, float(it.get("quantity") or 1.0)) for it in room_items)
        total_room_billed = sum(float(it["billed_amount"]) for it in room_items)
        actual_room_rate = round(total_room_billed / total_room_days, 2)
        if actual_room_rate > room_daily_cap:
            room_excess_ratio = (actual_room_rate - room_daily_cap) / actual_room_rate

    active_sublimit = None
    for sc in sublimit_clauses:
        cond = sc["structured_value"].get("condition", "")
        if cond and cond.replace("_", " ") in diagnosis_text:
            active_sublimit = sc
            break

    item_analyses: List[Dict[str, Any]] = []
    confirmed_count = assumption_count = human_review_count = 0

    for it in bill_items:
        cat = it["category"]
        status = "COVERED"
        epistemic = "CONFIRMED"
        rationale = "Expense falls under standard inpatient hospitalisation coverage."
        clause_refs: List[Dict[str, Any]] = [_clause_ref(si_clause)] if si_clause else []
        notes: List[str] = []

        if cat in ("CONSUMABLES_NON_PAYABLE", "ADMIN_CHARGES"):
            status = "EXCLUDED"
            if excl_nonpay_clause:
                epistemic = "CONFIRMED"
                clause_refs = [_clause_ref(excl_nonpay_clause)]
                rationale = f"Classified as {cat.replace('_', ' ').lower()}, which is explicitly excluded under non-medical / administrative exclusions."
            else:
                epistemic = "ASSUMPTION"
                rationale = "Standard health insurance guidelines exclude non-medical toiletries and administrative fees, though no explicit exclusion clause was extracted from this policy."
        elif cat == "CONSUMABLES_SURGICAL":
            if cons_rider_clause:
                status, epistemic = "COVERED", "CONFIRMED"
                clause_refs = [_clause_ref(cons_rider_clause)]
                rationale = "Surgical consumables are explicitly covered under the policy's Surgical Consumables Rider."
            else:
                status, epistemic = "REQUIRES_REVIEW", "NEEDS_HUMAN_REVIEW"
                rationale = "Surgical consumables coverage depends on policy consumables annexure; verify if item is payable or excluded."
        elif cat == "ROOM_RENT":
            if room_clause:
                clause_refs = [_clause_ref(room_clause)]
                qty = max(1.0, float(it.get("quantity") or 1.0))
                rate = it["billed_amount"] / qty
                if room_daily_cap > 0 and rate > room_daily_cap:
                    status, epistemic = "PARTIALLY_COVERED", "CONFIRMED"
                    rationale = f"Billed room rate ({rate:,.2f}/day) exceeds policy room rent cap ({room_daily_cap:,.2f}/day). Room rent is admissible up to {room_daily_cap:,.2f}/day."
                else:
                    status, epistemic = "COVERED", "CONFIRMED"
                    rationale = f"Room rent ({rate:,.2f}/day) is within policy limit ({room_daily_cap:,.2f}/day)."
            else:
                epistemic = "ASSUMPTION"
                rationale = "No room rent sub-limit clause found in policy; assumed covered at actuals."
        elif cat == "ICU":
            if icu_clause and icu_daily_cap > 0:
                clause_refs = [_clause_ref(icu_clause)]
                qty = max(1.0, float(it.get("quantity") or 1.0))
                rate = it["billed_amount"] / qty
                status = "PARTIALLY_COVERED" if rate > icu_daily_cap else "COVERED"
                epistemic = "CONFIRMED"
                rationale = f"ICU rate ({rate:,.2f}/day) {'exceeds' if rate > icu_daily_cap else 'is within'} ICU cap ({icu_daily_cap:,.2f}/day)."
            else:
                epistemic = "ASSUMPTION"
                rationale = "No explicit ICU daily cap extracted; assumed covered at actuals."
        elif cat in ("SURGERY", "DOCTOR_FEE"):
            if room_excess_ratio > 0 and prop_clause and cat in prop_applies_to:
                status, epistemic = "PARTIALLY_COVERED", "CONFIRMED"
                clause_refs = [_clause_ref(room_clause), _clause_ref(prop_clause)]
                rationale = f"Subject to proportionate deduction ({room_excess_ratio * 100:.2f}%) because opted room rate ({actual_room_rate:,.2f}/day) exceeded eligible room rent limit ({room_daily_cap:,.2f}/day)."
            else:
                status = "COVERED"
                epistemic = "CONFIRMED" if si_clause else "ASSUMPTION"
                rationale = "Covered inpatient clinical/surgical charge."
        elif cat in ("PHARMACY", "DIAGNOSTICS", "IMPLANT"):
            if room_excess_ratio > 0 and prop_clause and cat in exempt_from_prop:
                status, epistemic = "COVERED", "CONFIRMED"
                clause_refs = [_clause_ref(prop_clause)]
                rationale = f"Explicitly EXEMPT from proportionate room-rent deduction under {prop_clause['clause_code']} (billed at MRP / standard diagnostic tariff)."
            elif cat == "IMPLANT" and "supporting_evidence" not in doc_types_present:
                status, epistemic = "REQUIRES_REVIEW", "NEEDS_HUMAN_REVIEW"
                rationale = "Implant is generally admissible up to policy limits, but requires original manufacturer invoice & barcode sticker for settlement."
            else:
                status = "COVERED"
                epistemic = "CONFIRMED" if si_clause else "ASSUMPTION"
                rationale = f"Standard inpatient {cat.lower()} expense covered under hospitalisation benefit."
        else:
            status, epistemic = "REQUIRES_REVIEW", "NEEDS_HUMAN_REVIEW"
            rationale = "Line item terminology could not be mapped conclusively to a policy benefit; human review advised."

        if active_sublimit and status in ("COVERED", "PARTIALLY_COVERED"):
            notes.append(f"Overall treatment subject to {active_sublimit['title']} cap of {active_sublimit['structured_value']['sublimit_amount']:,.2f} ({active_sublimit['clause_code']}).")

        if epistemic == "CONFIRMED":
            confirmed_count += 1
        elif epistemic == "ASSUMPTION":
            assumption_count += 1
        else:
            human_review_count += 1

        item_analyses.append({
            "bill_item_id": it["id"],
            "line_number": it["line_number"],
            "description": it["description"],
            "category": cat,
            "billed_amount": it["billed_amount"],
            "source_bill_page": it.get("page_number", 1),
            "coverage_status": status,
            "epistemic_status": epistemic,
            "rationale": rationale,
            "notes": notes,
            "policy_clauses": clause_refs,
        })

    is_network = bill_meta.get("is_network_hospital", True)
    copay_pct = 0.0
    copay_note = "No co-payment clause detected."
    if copay_clause:
        raw_pct = float(copay_clause["structured_value"].get("copay_percent", 0.0))
        waived = bool(copay_clause["structured_value"].get("waived_for_network", False))
        if waived and is_network:
            copay_pct = 0.0
            copay_note = f"{raw_pct:.0f}% co-payment is WAIVED because hospitalisation was at a Network hospital ({copay_clause['clause_code']})."
        else:
            copay_pct = raw_pct
            copay_note = f"{raw_pct:.0f}% co-payment applies ({copay_clause['clause_code']})."

    return {
        "policy_parameters": {
            "sum_insured": si_clause["structured_value"].get("sum_insured") if si_clause else None,
            "room_daily_cap": room_daily_cap,
            "actual_room_rate": actual_room_rate,
            "room_excess_ratio": round(room_excess_ratio, 6),
            "proportionate_exempt_categories": sorted(list(exempt_from_prop)),
            "icu_daily_cap": icu_daily_cap,
            "deductible_amount": ded_clause["structured_value"].get("deductible_amount", 0.0) if ded_clause else 0.0,
            "copay_percent": copay_pct,
            "copay_note": copay_note,
            "is_network_hospital": is_network,
            "active_sublimit": {
                "condition": active_sublimit["structured_value"]["condition"],
                "amount": active_sublimit["structured_value"]["sublimit_amount"],
                "clause": _clause_ref(active_sublimit),
            } if active_sublimit else None,
        },
        "waiting_periods": waiting_period_findings,
        "missing_documents": missing_documents,
        "item_analyses": item_analyses,
        "epistemic_summary": {
            "confirmed": confirmed_count,
            "assumptions": assumption_count,
            "needs_human_review": human_review_count,
        },
        "requires_human_review": human_review_count > 0 or bool(missing_documents) or any(
            w["epistemic_status"] == "NEEDS_HUMAN_REVIEW" for w in waiting_period_findings
        ),
    }
