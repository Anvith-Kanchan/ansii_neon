"""Multi-stage document ingestion & structured extraction pipeline."""
from __future__ import annotations
import io
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pypdf import PdfReader

from backend.security import redact_pii
from backend.services.llm_adapter import LLMAdapter


BILL_CATEGORIES = [
    "ROOM_RENT",
    "ICU",
    "SURGERY",
    "DOCTOR_FEE",
    "PHARMACY",
    "DIAGNOSTICS",
    "CONSUMABLES_SURGICAL",
    "CONSUMABLES_NON_PAYABLE",
    "IMPLANT",
    "ADMIN_CHARGES",
    "OTHER",
]

CATEGORY_KEYWORDS: List[Tuple[str, List[str]]] = [
    ("ICU", ["icu ", "intensive care", "ccu ", "nicu", "picu", "ventilator"]),
    ("ROOM_RENT", ["room rent", "ward charge", "deluxe room", "single room", "private room", "twin sharing", "bed charge", "nursing charge", "accommodation"]),
    ("IMPLANT", ["implant", "stent", "intraocular lens", "iol ", "pacemaker", "prosthesis", "mesh ", "orthopaedic plate", "titanium"]),
    ("CONSUMABLES_NON_PAYABLE", [
        "gloves", "cotton", "diaper", "toiletries", "thermometer", "admission kit", "visitor pass",
        "tissue", "hand sanitizer", "mask", "apron", "gown", "shoe cover", "baby food", "attendant",
        "non-medical", "non medical", "hygiene kit", "personal care", "bedpan", "urinal"
    ]),
    ("ADMIN_CHARGES", ["registration fee", "admission fee", "mrd charge", "medical record", "documentation fee", "file charge", "administrative", "service charge", "surcharge"]),
    ("CONSUMABLES_SURGICAL", ["surgical consumable", "suture", "stapler", "trocar", "catheter", "cannula", "iv set", "syringe", "ot consumable", "laparoscopic kit", "disposable surgical", "dressing kit"]),
    ("SURGERY", ["surgeon", "ot charge", "operation theatre", "anaesthetist", "anesthetist", "anesthesia", "anaesthesia", "surgery", "appendectomy", "cataract", "laparoscop", "procedure charge", "assistant surgeon"]),
    ("DOCTOR_FEE", ["consultation", "doctor visit", "physician", "specialist visit", "round fee", "intensivist", "consultant fee", "visiting doctor"]),
    ("PHARMACY", ["pharmacy", "medicine", "drug", "injection", "antibiotic", "tablet", "iv fluid", "saline", "paracetamol", "ceftriaxone", "analgesic", "pharma"]),
    ("DIAGNOSTICS", ["pathology", "lab ", "laboratory", "blood test", "cbc", "x-ray", "xray", "ultrasound", "usg", "ct scan", "mri", "ecg", "echo", "biopsy", "diagnostic", "radiology", "histopath", "dengue ns1", "platelet"]),
]


def _clean_amount(raw: str) -> float:
    cleaned = re.sub(r"[^0-9.]", "", raw.replace(",", ""))
    if not cleaned:
        return 0.0
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def classify_bill_description(description: str) -> Tuple[str, str]:
    low = f" {description.lower()} "
    for category, keywords in CATEGORY_KEYWORDS:
        for kw in keywords:
            if kw in low:
                return category, "CONFIRMED"
    return "OTHER", "NEEDS_HUMAN_REVIEW"


def extract_pages_from_bytes(filename: str, content: bytes) -> Dict[str, Any]:
    """Stage 1: Extract page-indexed text from PDF, TXT, CSV, or JSON with OCR check."""
    ext = Path(filename).suffix.lower()
    pages: List[Dict[str, Any]] = []
    warnings: List[str] = []
    ocr_required = False

    if ext == ".pdf":
        try:
            reader = PdfReader(io.BytesIO(content))
            for idx, page in enumerate(reader.pages, start=1):
                txt = (page.extract_text() or "").strip()
                if len(txt) < 40:
                    ocr_required = True
                    warnings.append(
                        f"Page {idx} has very low extractable text ({len(txt)} chars); likely scanned image. OCR or human verification recommended."
                    )
                pages.append({"page": idx, "text": txt})
        except Exception as exc:
            warnings.append(f"PDF text extraction encountered an error: {exc}")
            pages.append({"page": 1, "text": ""})
            ocr_required = True
    elif ext in (".txt", ".md", ".csv", ".json", ".log"):
        txt = content.decode("utf-8", errors="replace").strip()
        chunks = re.split(r"\f|---\s*PAGE\s*\d+\s*---", txt, flags=re.IGNORECASE)
        for idx, chunk in enumerate([c.strip() for c in chunks if c.strip()] or [txt], start=1):
            pages.append({"page": idx, "text": chunk})
    else:
        ocr_required = True
        warnings.append(f"Unsupported direct text format '{ext}'; OCR processing or manual review required.")
        pages.append({"page": 1, "text": ""})

    full_text = "\n\n".join(p["text"] for p in pages).strip()
    confidence = 0.92 if (full_text and not ocr_required) else (0.45 if full_text else 0.1)
    return {
        "pages": pages,
        "page_count": max(1, len(pages)),
        "full_text": full_text,
        "ocr_required": ocr_required,
        "confidence": confidence,
        "warnings": warnings,
    }


def _find_line_and_page(pages: List[Dict[str, Any]], pattern: re.Pattern) -> Optional[Tuple[re.Match, str, int]]:
    for p in pages:
        for line in p["text"].splitlines():
            m = pattern.search(line)
            if m:
                return m, line.strip(), p["page"]
    for p in pages:
        m = pattern.search(p["text"])
        if m:
            start = max(0, m.start() - 40)
            end = min(len(p["text"]), m.end() + 140)
            snippet = " ".join(p["text"][start:end].split())
            return m, snippet, p["page"]
    return None


def parse_policy_document(pages: List[Dict[str, Any]], document_id: str) -> Dict[str, Any]:
    clauses: List[Dict[str, Any]] = []
    metadata: Dict[str, Any] = {}
    warnings: List[str] = []

    def add_clause(code: str, category: str, title: str, excerpt: str, page: int, value: Dict[str, Any], confidence: str = "CONFIRMED"):
        clauses.append({
            "id": f"cls_{uuid.uuid4().hex[:10]}",
            "document_id": document_id,
            "clause_code": code,
            "category": category,
            "title": title,
            "verbatim_excerpt": excerpt[:600],
            "page_number": page,
            "structured_value": value,
            "confidence": confidence,
        })

    clause_block_re = re.compile(r"(?:Clause|Section|Article)\s+([0-9]+(?:\.[0-9]+)*)\s*[:\-–]\s*(.+)", re.IGNORECASE)

    def find_clause_code_near(page_text: str, excerpt: str, default_code: str) -> str:
        lines = page_text.splitlines()
        for idx, ln in enumerate(lines):
            if excerpt[:30].lower() in ln.lower():
                for back in range(idx, max(-1, idx - 3), -1):
                    cm = clause_block_re.search(lines[back])
                    if cm:
                        return f"Clause {cm.group(1)}"
        m = clause_block_re.search(excerpt)
        if m:
            return f"Clause {m.group(1)}"
        return default_code

    page_map = {p["page"]: p["text"] for p in pages}

    pol_no_res = _find_line_and_page(pages, re.compile(r"Policy\s*(?:No\.?|Number)\s*[:\-]\s*([A-Z0-9\-/]+)", re.IGNORECASE))
    if pol_no_res:
        metadata["policy_number"] = pol_no_res[0].group(1).strip()

    inc_res = _find_line_and_page(
        pages,
        re.compile(r"(?:Policy\s+Inception\s+Date|First\s+Enrollment\s+Date|Inception\s+Date)\s*[:\-]\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})", re.IGNORECASE),
    )
    if inc_res:
        metadata["policy_inception_date"] = inc_res[0].group(1).strip()

    si_res = _find_line_and_page(
        pages,
        re.compile(r"Sum\s+Insured\s*[:\-]?\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)", re.IGNORECASE),
    )
    if si_res:
        m, excerpt, pg = si_res
        si_val = _clean_amount(m.group(1))
        metadata["sum_insured"] = si_val
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Schedule-SI"), "SUM_INSURED", "Annual Sum Insured", excerpt, pg, {"sum_insured": si_val})
    else:
        warnings.append("Sum Insured not explicitly detected in policy document; manual confirmation required.")

    room_pct = _find_line_and_page(
        pages,
        re.compile(r"Room\s*Rent[^\n]{0,80}?(\d+(?:\.\d+)?)\s*%\s*(?:of\s*Sum\s*Insured)?(?:[^\n]{0,40}?(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+))?", re.IGNORECASE),
    )
    room_fixed = _find_line_and_page(
        pages,
        re.compile(r"Room\s*Rent[^\n]{0,60}?(?:capped\s+at|limit\s+of|up\s+to|maximum)\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+)\s*(?:per\s*day|/day)", re.IGNORECASE),
    )
    if room_pct:
        m, excerpt, pg = room_pct
        pct = float(m.group(1))
        daily_cap = _clean_amount(m.group(2)) if m.group(2) else (metadata.get("sum_insured", 0.0) * pct / 100.0)
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 3.1"), "ROOM_RENT_LIMIT", "Room Rent Sub-limit", excerpt, pg, {"percent_of_si": pct, "daily_cap": daily_cap})
    elif room_fixed:
        m, excerpt, pg = room_fixed
        daily_cap = _clean_amount(m.group(1))
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 3.1"), "ROOM_RENT_LIMIT", "Room Rent Daily Cap", excerpt, pg, {"daily_cap": daily_cap})

    prop_res = _find_line_and_page(pages, re.compile(r"proportionate\s+deduction[^\n]*", re.IGNORECASE))
    if prop_res:
        _, excerpt, pg = prop_res
        pg_text = page_map[pg]
        idx_pos = pg_text.lower().find("proportionate")
        context_block = " ".join(pg_text[max(0, idx_pos - 60): min(len(pg_text), idx_pos + 380)].split())
        exempt_categories: List[str] = []
        low_ctx = context_block.lower()
        if any(w in low_ctx for w in ["exempt", "not apply", "excluded from proportionate", "shall not be subject", "does not apply"]):
            if "pharmacy" in low_ctx or "medicine" in low_ctx or "drug" in low_ctx:
                exempt_categories.append("PHARMACY")
            if "diagnostic" in low_ctx or "lab" in low_ctx or "pathology" in low_ctx:
                exempt_categories.append("DIAGNOSTICS")
            if "implant" in low_ctx or "stent" in low_ctx or "prosthesis" in low_ctx:
                exempt_categories.append("IMPLANT")
            if "consumable" in low_ctx:
                exempt_categories.append("CONSUMABLES_SURGICAL")
        add_clause(
            find_clause_code_near(pg_text, excerpt, "Clause 3.2"),
            "PROPORTIONATE_DEDUCTION",
            "Proportionate Deduction & Exemptions",
            context_block,
            pg,
            {"applies_to": ["SURGERY", "DOCTOR_FEE"], "exempt_categories": exempt_categories},
        )

    icu_res = _find_line_and_page(
        pages,
        re.compile(r"ICU[^\n]{0,70}?(?:(\d+(?:\.\d+)?)\s*%|(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+)\s*(?:per\s*day|/day))", re.IGNORECASE),
    )
    if icu_res:
        m, excerpt, pg = icu_res
        pct = float(m.group(1)) if m.group(1) else None
        daily_cap = _clean_amount(m.group(2)) if m.group(2) else (metadata.get("sum_insured", 0.0) * (pct or 0.0) / 100.0)
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 3.3"), "ICU_LIMIT", "ICU Charges Limit", excerpt, pg, {"percent_of_si": pct, "daily_cap": daily_cap})

    ded_res = _find_line_and_page(
        pages,
        re.compile(r"(?:Annual\s+|Per\s+Claim\s+)?Deductible[^\n]{0,50}?(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+)", re.IGNORECASE),
    )
    if ded_res:
        m, excerpt, pg = ded_res
        val = _clean_amount(m.group(1))
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 4.1"), "DEDUCTIBLE", "Policy Deductible", excerpt, pg, {"deductible_amount": val})

    copay_res = _find_line_and_page(pages, re.compile(r"Co-?pay(?:ment)?[^\n]{0,90}?(\d+(?:\.\d+)?)\s*%", re.IGNORECASE))
    if copay_res:
        m, excerpt, pg = copay_res
        pct = float(m.group(1))
        pg_text = page_map[pg]
        pos = pg_text.lower().find(excerpt[:25].lower())
        ctx = " ".join(pg_text[max(0, pos): min(len(pg_text), pos + 260)].split()) if pos >= 0 else excerpt
        waived_network = bool(re.search(r"waived\s+(?:for|at)\s+network|0%\s+(?:for|at)\s+network|does\s+not\s+apply\s+(?:for|at)\s+network", ctx, re.IGNORECASE))
        add_clause(find_clause_code_near(pg_text, excerpt, "Clause 4.2"), "COPAYMENT", "Co-payment Provision", ctx, pg, {"copay_percent": pct, "waived_for_network": waived_network})

    cons_rider = _find_line_and_page(pages, re.compile(r"(?:Surgical\s+Consumables\s+(?:Cover|Rider)|Consumables\s+Shield)[^\n]{0,160}", re.IGNORECASE))
    if cons_rider:
        _, excerpt, pg = cons_rider
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 5.1"), "CONSUMABLES_RIDER", "Surgical Consumables Coverage Rider", excerpt, pg, {"covers_surgical_consumables": True})

    non_pay = _find_line_and_page(pages, re.compile(r"(?:Non-?Payable|Non-?Medical|Toiletries|Administrative\s+Charges)[^\n]{0,160}(?:excluded|not\s+covered|not\s+payable)", re.IGNORECASE))
    if non_pay:
        _, excerpt, pg = non_pay
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 6.1"), "EXCLUSION_NON_PAYABLE", "Non-Medical & Administrative Exclusions", excerpt, pg, {"excluded_categories": ["CONSUMABLES_NON_PAYABLE", "ADMIN_CHARGES"]})

    for disease, pat in [
        ("cataract", re.compile(r"Cataract[^\n]{0,80}?(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+)", re.IGNORECASE)),
        ("hernia", re.compile(r"Hernia[^\n]{0,80}?(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+)", re.IGNORECASE)),
        ("joint_replacement", re.compile(r"Joint\s+Replacement[^\n]{0,80}?(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+)", re.IGNORECASE)),
    ]:
        sub_res = _find_line_and_page(pages, pat)
        if sub_res:
            m, excerpt, pg = sub_res
            cap = _clean_amount(m.group(1))
            if cap > 0:
                add_clause(find_clause_code_near(page_map[pg], excerpt, f"Clause 3.5-{disease[:3].upper()}"), "DISEASE_SUBLIMIT", f"{disease.replace('_', ' ').title()} Sub-limit", excerpt, pg, {"condition": disease, "sublimit_amount": cap})

    wp_spec = _find_line_and_page(pages, re.compile(r"(?:Specific\s+(?:Disease|Illness)|Specified\s+Procedures)[^\n]{0,80}?(\d+)\s*(?:months|years)", re.IGNORECASE))
    if wp_spec:
        m, excerpt, pg = wp_spec
        num = int(m.group(1))
        months = num * 12 if "year" in excerpt.lower() and num <= 5 else num
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 7.2"), "WAITING_PERIOD_SPECIFIC", "Specific Illness Waiting Period", excerpt, pg, {"waiting_months": months, "covered_conditions": ["cataract", "hernia", "piles", "sinusitis", "joint replacement", "gall bladder stones"]})

    wp_init = _find_line_and_page(pages, re.compile(r"Initial\s+Waiting\s+Period[^\n]{0,60}?(\d+)\s*days", re.IGNORECASE))
    if wp_init:
        m, excerpt, pg = wp_init
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 7.1"), "WAITING_PERIOD_INITIAL", "Initial Waiting Period", excerpt, pg, {"waiting_days": int(m.group(1))})

    rc_res = _find_line_and_page(pages, re.compile(r"Reasonable\s+and\s+Customary[^\n]{0,200}", re.IGNORECASE))
    if rc_res:
        _, excerpt, pg = rc_res
        add_clause(find_clause_code_near(page_map[pg], excerpt, "Clause 8.4"), "REASONABLE_CUSTOMARY", "Reasonable & Customary Charges", excerpt, pg, {"requires_benchmark_justification": True})

    return {"doc_type": "policy", "metadata": metadata, "clauses": clauses, "warnings": warnings}


def parse_hospital_bill(
    pages: List[Dict[str, Any]],
    document_id: str,
    llm_adapter: Optional[LLMAdapter] = None,
) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    warnings: List[str] = []
    metadata: Dict[str, Any] = {}
    line_counter = 0

    hosp_res = _find_line_and_page(pages, re.compile(r"Hospital\s*[:\-]\s*(.+)", re.IGNORECASE))
    if hosp_res:
        metadata["hospital_name"] = hosp_res[0].group(1).strip()
    net_res = _find_line_and_page(pages, re.compile(r"Network\s+Status\s*[:\-]\s*(Network|Non-Network|Cashless)", re.IGNORECASE))
    if net_res:
        metadata["is_network_hospital"] = "non" not in net_res[0].group(1).lower()

    skip_words = (
        "total", "subtotal", "grand total", "net payable", "gross bill", "description",
        "particulars", "itemised", "itemized", "page ", "bill no", "invoice no", "patient",
        "hospital", "gstin", "uhid", "admission", "discharge", "policy", "network status", "amount"
    )

    pipe_re = re.compile(r"^\s*(?:(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\s*\|\s*)?([^|]+?)\s*\|\s*([0-9.]+)\s*\|\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*\|\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*$")
    table_re = re.compile(
        r"^\s*(?:\d+\s+)?(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})?\s*([A-Za-z][^0-9\n]{3,}?(?:\([^)]*\))?)\s+(\d+(?:\.\d+)?)\s+(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s+(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*$"
    )
    simple_re = re.compile(
        r"^\s*(?:\d+[.)]?\s+)?(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})?\s*([A-Za-z][A-Za-z0-9 &/().,\-]{3,}?)\s+(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*$"
    )

    for p in pages:
        for raw_line in p["text"].splitlines():
            line = raw_line.strip()
            if not line or len(line) < 6:
                continue
            low = line.lower()
            if any(low.startswith(sw) for sw in skip_words) or "grand total" in low or "total billed" in low:
                continue

            matched = None
            m = pipe_re.match(line)
            if m:
                svc_date, desc, qty_s, unit_s, amt_s = m.groups()
                matched = (svc_date, desc.strip(), float(qty_s), _clean_amount(unit_s), _clean_amount(amt_s))
            else:
                m2 = table_re.match(line)
                if m2:
                    svc_date, desc, qty_s, unit_s, amt_s = m2.groups()
                    qty, unit_p, amt = float(qty_s), _clean_amount(unit_s), _clean_amount(amt_s)
                    if amt > 0 and (abs(qty * unit_p - amt) <= max(2.0, amt * 0.05) or unit_p > 0):
                        matched = (svc_date, desc.strip(), qty, unit_p, amt)
                else:
                    m3 = simple_re.match(line)
                    if m3:
                        svc_date, desc, amt_s = m3.groups()
                        amt = _clean_amount(amt_s)
                        if amt >= 50 and not re.search(r"(?:no\.?|id|phone|date|age|policy|claim|uhid)", desc, re.IGNORECASE):
                            matched = (svc_date, desc.strip(), 1.0, amt, amt)

            if matched:
                svc_date, desc, qty, unit_p, amt = matched
                if amt <= 0:
                    continue
                line_counter += 1
                category, conf = classify_bill_description(desc)
                items.append({
                    "id": f"bil_{uuid.uuid4().hex[:10]}",
                    "document_id": document_id,
                    "line_number": line_counter,
                    "service_date": svc_date or "",
                    "category": category,
                    "description": desc,
                    "quantity": qty,
                    "unit_price": unit_p,
                    "billed_amount": amt,
                    "page_number": p["page"],
                    "raw_line": line[:300],
                    "classification_confidence": conf,
                })

    ai_mode = "deterministic"
    ambiguous = [it for it in items if it["category"] == "OTHER"]
    if ambiguous and llm_adapter:
        res = llm_adapter.classify_ambiguous_bill_items(ambiguous, BILL_CATEGORIES, "\n".join(p["text"] for p in pages))
        ai_mode = res["mode"]
        if res.get("warning"):
            warnings.append(res["warning"])
        for it in ambiguous:
            mapped = res.get("mappings", {}).get(it["id"])
            if mapped:
                it["category"] = mapped["category"]
                it["classification_confidence"] = "ASSUMPTION"

    total_billed = round(sum(it["billed_amount"] for it in items), 2)
    if not items:
        warnings.append("No itemised line items could be extracted automatically; manual entry or OCR review required.")

    return {
        "doc_type": "hospital_bill",
        "metadata": {**metadata, "total_billed": total_billed, "item_count": len(items)},
        "bill_items": items,
        "ai_mode": ai_mode,
        "warnings": warnings,
    }


def parse_discharge_summary(pages: List[Dict[str, Any]], document_id: str) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    warnings: List[str] = []
    patterns = {
        "patient_name": re.compile(r"Patient\s*Name\s*[:\-]\s*([^\n]+)", re.IGNORECASE),
        "admission_date": re.compile(r"(?:Date\s+of\s+Admission|Admission\s+Date|DOA)\s*[:\-]\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})", re.IGNORECASE),
        "discharge_date": re.compile(r"(?:Date\s+of\s+Discharge|Discharge\s+Date|DOD)\s*[:\-]\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})", re.IGNORECASE),
        "diagnosis": re.compile(r"(?:Final\s+Diagnosis|Primary\s+Diagnosis|Diagnosis)\s*[:\-]\s*([^\n]+)", re.IGNORECASE),
        "procedure": re.compile(r"(?:Procedure\s+Performed|Surgery\s+Performed|Procedure)\s*[:\-]\s*([^\n]+)", re.IGNORECASE),
        "room_category": re.compile(r"(?:Room\s+Category|Ward\s+Type|Room\s+Type)\s*[:\-]\s*([^\n]+)", re.IGNORECASE),
        "admission_type": re.compile(r"(?:Admission\s+Type|Hospitalisation\s+Type)\s*[:\-]\s*([^\n]+)", re.IGNORECASE),
        "ped_history": re.compile(r"(?:Pre-?Existing\s+(?:Diseases?|Conditions?)|Past\s+Medical\s+History)\s*[:\-]\s*([^\n]+)", re.IGNORECASE),
    }
    anchors: Dict[str, Dict[str, Any]] = {}
    for key, pat in patterns.items():
        res = _find_line_and_page(pages, pat)
        if res:
            m, excerpt, pg = res
            meta[key] = m.group(1).strip()
            anchors[key] = {"page": pg, "excerpt": excerpt, "document_id": document_id}
    if "diagnosis" not in meta:
        warnings.append("Primary diagnosis could not be conclusively extracted from discharge summary.")
    return {"doc_type": "discharge_summary", "metadata": meta, "anchors": anchors, "warnings": warnings}


def parse_settlement_document(pages: List[Dict[str, Any]], document_id: str) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    deductions: List[Dict[str, Any]] = []
    warnings: List[str] = []

    for key, pat in [
        ("settlement_ref", re.compile(r"(?:Settlement|Claim|CCN)\s*(?:Ref|No\.?|Number)\s*[:\-]\s*([A-Z0-9\-/]+)", re.IGNORECASE)),
        ("settlement_date", re.compile(r"(?:Settlement\s+Date|Letter\s+Date|Date)\s*[:\-]\s*(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})", re.IGNORECASE)),
        ("claimed_amount", re.compile(r"(?:Total\s+Claimed|Claimed\s+Amount|Billed\s+Amount)\s*[:\-]\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)", re.IGNORECASE)),
        ("approved_amount", re.compile(r"(?:Approved\s+Amount|Settled\s+Amount|Net\s+Approved|Payable\s+Amount)\s*[:\-]\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)", re.IGNORECASE)),
        ("total_deducted", re.compile(r"(?:Total\s+Deducted|Total\s+Disallowed|Deductions)\s*[:\-]\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)", re.IGNORECASE)),
        ("decision_status", re.compile(r"(?:Claim\s+Decision|Settlement\s+Status|Status)\s*[:\-]\s*(Partially\s+Approved|Approved|Rejected|Repudiated|Settled)", re.IGNORECASE)),
    ]:
        res = _find_line_and_page(pages, pat)
        if res:
            val = res[0].group(1).strip()
            meta[key] = _clean_amount(val) if key.endswith("_amount") or key == "total_deducted" else val

    pipe_ded_re = re.compile(
        r"^\s*([^|]+?)\s*\|\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*\|\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*\|\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*\|\s*(.+?)\s*$"
    )
    tag_ded_re = re.compile(
        r"^\s*(?:DEDUCTION|DISALLOWED)\s*[:\-]\s*([^|;]+?)(?:\||;)\s*(?:Billed\s*[:\-]?\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*(?:\||;)\s*)?(?:Deducted|Disallowed)\s*[:\-]?\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+(?:\.\d{1,2})?)\s*(?:\||;)\s*Reason\s*[:\-]?\s*(.+)$",
        re.IGNORECASE,
    )

    for p in pages:
        # Join PDF-wrapped continuation lines onto preceding pipe-delimited deduction rows
        raw_lines = [ln.strip() for ln in p["text"].splitlines() if ln.strip()]
        stitched_lines: List[str] = []
        for ln in raw_lines:
            if (
                stitched_lines
                and "|" in stitched_lines[-1]
                and "|" not in ln
                and not re.match(r"^(?:Total|Approved|Claim|Settlement|Itemised|Grand|Note|DEDUCTION|DISALLOWED)\b", ln, re.IGNORECASE)
            ):
                stitched_lines[-1] = f"{stitched_lines[-1]} {ln}"
            else:
                stitched_lines.append(ln)

        for line in stitched_lines:
            low = line.lower()
            if low.startswith("item") or low.startswith("head") or low.startswith("category"):
                continue

            m = pipe_ded_re.match(line)
            if m:
                item_desc, billed_s, ded_s, app_s, reason = m.groups()
                ded_amt = _clean_amount(ded_s)
                if ded_amt > 0:
                    cat, _ = classify_bill_description(item_desc)
                    clause_m = re.search(r"(Clause\s+[0-9.]+)", reason, re.IGNORECASE)
                    deductions.append({
                        "id": f"ded_{uuid.uuid4().hex[:8]}",
                        "document_id": document_id,
                        "page_number": p["page"],
                        "item_description": item_desc.strip(),
                        "category": cat,
                        "billed_amount": _clean_amount(billed_s),
                        "deducted_amount": ded_amt,
                        "approved_amount": _clean_amount(app_s),
                        "stated_reason": reason.strip(),
                        "cited_clause": clause_m.group(1) if clause_m else None,
                    })
                continue

            m2 = tag_ded_re.match(line)
            if m2:
                item_desc, billed_s, ded_s, reason = m2.groups()
                ded_amt = _clean_amount(ded_s)
                billed_amt = _clean_amount(billed_s) if billed_s else ded_amt
                if ded_amt > 0:
                    cat, _ = classify_bill_description(item_desc)
                    clause_m = re.search(r"(Clause\s+[0-9.]+)", reason, re.IGNORECASE)
                    deductions.append({
                        "id": f"ded_{uuid.uuid4().hex[:8]}",
                        "document_id": document_id,
                        "page_number": p["page"],
                        "item_description": item_desc.strip(),
                        "category": cat,
                        "billed_amount": billed_amt,
                        "deducted_amount": ded_amt,
                        "approved_amount": max(0.0, round(billed_amt - ded_amt, 2)),
                        "stated_reason": reason.strip(),
                        "cited_clause": clause_m.group(1) if clause_m else None,
                    })

    if "approved_amount" not in meta and "claimed_amount" in meta:
        ded_sum = round(sum(d["deducted_amount"] for d in deductions), 2)
        meta["approved_amount"] = max(0.0, round(meta["claimed_amount"] - ded_sum, 2))
        meta["total_deducted"] = ded_sum

    if not deductions and meta.get("total_deducted", 0) > 0:
        warnings.append("Total deduction detected, but individual deduction line items were not itemized in the insurer letter.")

    return {"doc_type": "settlement_statement", "metadata": meta, "deductions": deductions, "warnings": warnings}


def extract_document(
    doc_type: str,
    filename: str,
    content: bytes,
    document_id: str,
    llm_adapter: Optional[LLMAdapter] = None,
) -> Dict[str, Any]:
    stage1 = extract_pages_from_bytes(filename, content)
    pages = stage1["pages"]
    warnings = list(stage1["warnings"])
    ai_mode = "deterministic"

    if doc_type == "policy":
        parsed = parse_policy_document(pages, document_id)
    elif doc_type == "hospital_bill":
        parsed = parse_hospital_bill(pages, document_id, llm_adapter=llm_adapter)
        ai_mode = parsed.get("ai_mode", "deterministic")
    elif doc_type == "discharge_summary":
        parsed = parse_discharge_summary(pages, document_id)
    elif doc_type in ("settlement_statement", "deduction_letter"):
        parsed = parse_settlement_document(pages, document_id)
    else:
        ref_m = _find_line_and_page(pages, re.compile(r"(?:Ref(?:erence)?|Pre-?Auth|Invoice|Sticker)\s*(?:No\.?|Number|ID)\s*[:\-]\s*([A-Z0-9\-/]+)", re.IGNORECASE))
        amt_m = _find_line_and_page(pages, re.compile(r"(?:Approved|Pre-?Auth|Claimed)\s+Amount\s*[:\-]\s*(?:INR|Rs\.?|₹|\$)?\s*([0-9,]+)", re.IGNORECASE))
        parsed = {
            "doc_type": doc_type,
            "metadata": {
                "reference_number": ref_m[0].group(1).strip() if ref_m else None,
                "amount": _clean_amount(amt_m[0].group(1)) if amt_m else None,
                "text_length": len(stage1["full_text"]),
            },
            "warnings": [],
        }

    warnings.extend(parsed.get("warnings", []))
    return {
        "page_count": stage1["page_count"],
        "ocr_required": stage1["ocr_required"],
        "confidence": stage1["confidence"],
        "raw_text_redacted": redact_pii(stage1["full_text"]),
        "parsed": parsed,
        "ai_mode": ai_mode,
        "warnings": warnings,
    }
