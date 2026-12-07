"""Deterministic, reproducible financial claim estimation engine using Python Decimal."""
from __future__ import annotations
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
from typing import Any, Dict, List

TWO_DP = Decimal("0.01")


def _D(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else 0)).quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _money(value: Decimal) -> Decimal:
    return value.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def estimate_claim_settlement(
    bill_items: List[Dict[str, Any]],
    coverage_analysis: Dict[str, Any],
) -> Dict[str, Any]:
    params = coverage_analysis.get("policy_parameters") or {}
    item_map = {a["bill_item_id"]: a for a in coverage_analysis.get("item_analyses", [])}

    total_billed = _D(0)
    excluded_deduction = _D(0)
    excluded_details: List[Dict[str, Any]] = []
    room_excess_deduction = _D(0)
    proportionate_deduction = _D(0)
    proportionate_details: List[Dict[str, Any]] = []

    room_cap = _D(params.get("room_daily_cap") or 0)
    icu_cap = _D(params.get("icu_daily_cap") or 0)
    actual_room_rate = _D(params.get("actual_room_rate") or 0)
    exempt_cats = set(params.get("proportionate_exempt_categories") or [])

    excess_ratio = ((actual_room_rate - room_cap) / actual_room_rate) if (room_cap > 0 and actual_room_rate > room_cap) else Decimal("0")

    for it in bill_items:
        amt = _D(it["billed_amount"])
        total_billed += amt
        analysis = item_map.get(it["id"], {})
        cat = it["category"]
        status = analysis.get("coverage_status", "COVERED")

        if status == "EXCLUDED":
            excluded_deduction += amt
            excluded_details.append({"item": it["description"], "category": cat, "amount": float(amt), "reason": analysis.get("rationale", "Excluded under policy terms")})
            continue

        if cat == "ROOM_RENT" and room_cap > 0:
            qty = Decimal(str(max(1.0, float(it.get("quantity") or 1.0))))
            allowed = _money(qty * room_cap)
            if amt > allowed:
                diff = _money(amt - allowed)
                room_excess_deduction += diff
                proportionate_details.append({"item": it["description"], "formula": f"Billed {amt} - ({qty} days × {room_cap}/day cap = {allowed})", "deduction": float(diff)})
        elif cat == "ICU" and icu_cap > 0:
            qty = Decimal(str(max(1.0, float(it.get("quantity") or 1.0))))
            allowed = _money(qty * icu_cap)
            if amt > allowed:
                diff = _money(amt - allowed)
                room_excess_deduction += diff
                proportionate_details.append({"item": it["description"], "formula": f"ICU Billed {amt} - ({qty} days × {icu_cap}/day cap = {allowed})", "deduction": float(diff)})
        elif cat in ("SURGERY", "DOCTOR_FEE") and excess_ratio > 0 and cat not in exempt_cats:
            prop_cut = _money(amt * excess_ratio)
            proportionate_deduction += prop_cut
            proportionate_details.append({"item": it["description"], "formula": f"{amt} × ({actual_room_rate} - {room_cap}) / {actual_room_rate} = {prop_cut}", "deduction": float(prop_cut)})

    after_item_cuts = max(_D(0), _money(total_billed - excluded_deduction - room_excess_deduction - proportionate_deduction))

    sublimit_deduction = _D(0)
    active_sublimit = params.get("active_sublimit")
    if active_sublimit and active_sublimit.get("amount"):
        sub_cap = _D(active_sublimit["amount"])
        if after_item_cuts > sub_cap:
            sublimit_deduction = _money(after_item_cuts - sub_cap)
            admissible_amount = sub_cap
        else:
            admissible_amount = after_item_cuts
    else:
        admissible_amount = after_item_cuts

    deductible_cfg = _D(params.get("deductible_amount") or 0)
    deductible_applied = min(admissible_amount, deductible_cfg)
    after_deductible = _money(admissible_amount - deductible_applied)

    copay_pct = Decimal(str(params.get("copay_percent") or 0))
    copay_applied = _money(after_deductible * copay_pct / Decimal("100"))
    after_copay = _money(after_deductible - copay_applied)

    si_raw = params.get("sum_insured")
    si_cap_deduction = _D(0)
    if si_raw is not None and _D(si_raw) > 0:
        si_val = _D(si_raw)
        if after_copay > si_val:
            si_cap_deduction = _money(after_copay - si_val)
            insurer_payout = si_val
        else:
            insurer_payout = after_copay
    else:
        insurer_payout = after_copay

    customer_liability = _money(total_billed - insurer_payout)
    total_deductions = _money(total_billed - insurer_payout)

    steps = [
        {"step": 1, "label": "Total Hospital Billed Amount", "formula": f"Sum of {len(bill_items)} itemised hospital bill lines", "amount": float(total_billed), "running_payable": float(total_billed), "type": "BASE"},
        {"step": 2, "label": "Excluded / Non-Payable Items", "formula": f"{len(excluded_details)} non-medical / administrative items excluded", "amount": float(-excluded_deduction), "running_payable": float(_money(total_billed - excluded_deduction)), "type": "DEDUCTION", "details": excluded_details},
        {"step": 3, "label": "Room Rent / ICU Cap Excess", "formula": f"Room cap {room_cap}/day vs actual {actual_room_rate}/day" if room_excess_deduction > 0 else "Within room/ICU daily cap", "amount": float(-room_excess_deduction), "running_payable": float(_money(total_billed - excluded_deduction - room_excess_deduction)), "type": "DEDUCTION"},
        {"step": 4, "label": "Proportionate Deduction on Associated Charges", "formula": f"Ratio ({actual_room_rate} - {room_cap}) / {actual_room_rate} = {float(excess_ratio * 100):.2f}% applied to non-exempt clinical fees; exempt: {sorted(list(exempt_cats)) or ['None']}" if proportionate_deduction > 0 else "Not applicable", "amount": float(-proportionate_deduction), "running_payable": float(after_item_cuts), "type": "DEDUCTION", "details": proportionate_details},
        {"step": 5, "label": "Disease / Procedure Sub-limit Adjustment", "formula": f"Capped at {active_sublimit['amount']:,.2f} for {active_sublimit['condition']} ({active_sublimit['clause'].get('clause_code', '')})" if sublimit_deduction > 0 and active_sublimit else "No binding disease sub-limit excess", "amount": float(-sublimit_deduction), "running_payable": float(admissible_amount), "type": "SUBTOTAL"},
        {"step": 6, "label": "Policy Deductible", "formula": f"Fixed policy deductible of {deductible_cfg}" if deductible_applied > 0 else "No deductible applicable", "amount": float(-deductible_applied), "running_payable": float(after_deductible), "type": "DEDUCTION"},
        {"step": 7, "label": "Co-payment Share", "formula": params.get("copay_note", f"{copay_pct}% of {after_deductible}"), "amount": float(-copay_applied), "running_payable": float(after_copay), "type": "DEDUCTION"},
        {"step": 8, "label": "Sum Insured Cap Check", "formula": f"Capped at Sum Insured {si_raw}" if si_cap_deduction > 0 else f"Within Sum Insured ({si_raw or 'Unverified'})", "amount": float(-si_cap_deduction), "running_payable": float(insurer_payout), "type": "FINAL_INSURER"},
    ]

    fingerprint_payload = {
        "bill_amounts": [(it["line_number"], str(_D(it["billed_amount"])), it["category"]) for it in bill_items],
        "params": {
            "room_cap": str(room_cap), "icu_cap": str(icu_cap), "deductible": str(deductible_cfg),
            "copay_pct": str(copay_pct), "sublimit": str(active_sublimit["amount"]) if active_sublimit else None,
            "sum_insured": str(si_raw), "exempt": sorted(list(exempt_cats)),
        },
        "result": {
            "total_billed": str(total_billed), "admissible": str(admissible_amount),
            "insurer_payout": str(insurer_payout), "customer_liability": str(customer_liability),
        },
    }
    repro_hash = hashlib.sha256(json.dumps(fingerprint_payload, sort_keys=True).encode("utf-8")).hexdigest()

    return {
        "total_billed": float(total_billed),
        "admissible_amount": float(admissible_amount),
        "total_deductions": float(total_deductions),
        "estimated_insurer_payout": float(insurer_payout),
        "estimated_customer_liability": float(customer_liability),
        "breakdown_totals": {
            "excluded_non_payable": float(excluded_deduction),
            "room_icu_excess": float(room_excess_deduction),
            "proportionate_deduction": float(proportionate_deduction),
            "disease_sublimit_cut": float(sublimit_deduction),
            "deductible": float(deductible_applied),
            "copayment": float(copay_applied),
            "sum_insured_cap_cut": float(si_cap_deduction),
        },
        "calculation_steps": steps,
        "reproducibility_hash": repro_hash,
    }
