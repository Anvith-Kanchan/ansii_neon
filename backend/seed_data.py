"""Seed realistic demo users and 3 end-to-end sample claims using generated PDFs."""
from __future__ import annotations
from pathlib import Path
from typing import Dict, Any

from backend import config, database
from backend.services.workflow_service import ClaimWorkflowService
from sample_data.generate_sample_pdfs import generate_all_sample_pdfs

DEMO_CREDENTIALS = {
    "policyholder": {"email": "ananya.sharma@example.com", "password": "Password123!", "name": "Ananya Sharma"},
    "policyholder_2": {"email": "rajesh.verma@example.com", "password": "Password123!", "name": "Rajesh Verma"},
    "reviewer": {"email": "priya.reviewer@claimlens.io", "password": "Reviewer123!", "name": "Priya Menon (Senior Claims Reviewer)"},
}


def seed_demo_data(db_path: Path | None = None, force: bool = False) -> Dict[str, Any]:
    path = db_path or config.DB_PATH
    database.init_db(path)

    with database.db_session(path) as conn:
        if conn.execute("SELECT COUNT(*) AS c FROM claims").fetchone()["c"] > 0 and not force:
            return {"seeded": False, "message": "Database already contains claims."}

    pdf_dir = config.SAMPLE_PDF_DIR
    if not (pdf_dir / "case1_policy_healthshield_gold.pdf").exists():
        generate_all_sample_pdfs(pdf_dir)

    svc = ClaimWorkflowService(db_path=path)

    def ensure_user(email: str, name: str, password: str, role: str) -> Dict[str, Any]:
        try:
            return svc.register_user(email, name, password, role)["user"]
        except Exception:
            return svc.authenticate_user(email, password)["user"]

    u1 = ensure_user(DEMO_CREDENTIALS["policyholder"]["email"], DEMO_CREDENTIALS["policyholder"]["name"], DEMO_CREDENTIALS["policyholder"]["password"], "policyholder")
    u2 = ensure_user(DEMO_CREDENTIALS["policyholder_2"]["email"], DEMO_CREDENTIALS["policyholder_2"]["name"], DEMO_CREDENTIALS["policyholder_2"]["password"], "policyholder")
    rev = ensure_user(DEMO_CREDENTIALS["reviewer"]["email"], DEMO_CREDENTIALS["reviewer"]["name"], DEMO_CREDENTIALS["reviewer"]["password"], "reviewer")

    c1 = svc.create_claim(u1, {
        "patient_name": "Ananya Sharma", "insurer_name": "Aegis General Insurance", "policy_number": "HSG-2023-884120",
        "hospital_name": "Apollo Multispecialty Hospital, Bengaluru", "diagnosis": "Acute Appendicitis — Laparoscopic Appendectomy",
        "admission_date": "2026-08-10", "discharge_date": "2026-08-14", "policy_inception_date": "2023-04-01",
    })["claim"]["id"]
    for dt, fn in [("policy", "case1_policy_healthshield_gold.pdf"), ("hospital_bill", "case1_hospital_bill_apollo.pdf"), ("discharge_summary", "case1_discharge_summary.pdf"), ("settlement_statement", "case1_settlement_statement.pdf")]:
        svc.upload_and_extract_document(u1, c1, dt, fn, (pdf_dir / fn).read_bytes())
    svc.create_or_regenerate_grievance(u1, c1)

    c2 = svc.create_claim(u2, {
        "patient_name": "Rajesh Verma", "insurer_name": "NovaHealth Assurance", "policy_number": "NHA-2024-550912",
        "hospital_name": "Sankara Vision Eye Centre, Bengaluru", "diagnosis": "Senile Cataract (Right Eye)",
        "admission_date": "2026-09-12", "discharge_date": "2026-09-12", "policy_inception_date": "2024-06-01",
    })["claim"]["id"]
    for dt, fn in [("policy", "case2_policy_silvercare.pdf"), ("hospital_bill", "case2_hospital_bill_cataract.pdf"), ("deduction_letter", "case2_deduction_letter.pdf")]:
        svc.upload_and_extract_document(u2, c2, dt, fn, (pdf_dir / fn).read_bytes())

    c3 = svc.create_claim(u1, {
        "patient_name": "Meera Nair (Family Member)", "insurer_name": "Veritas Health Insurance", "policy_number": "VHI-2025-119044",
        "hospital_name": "Manipal City Hospital, Bengaluru", "diagnosis": "Acute Dengue Fever with Thrombocytopenia",
        "admission_date": "2026-10-02", "discharge_date": "2026-10-05", "policy_inception_date": "2025-01-15",
    })["claim"]["id"]
    for dt, fn in [("policy", "case3_policy_basic_care.pdf"), ("hospital_bill", "case3_hospital_bill_dengue.pdf"), ("settlement_statement", "case3_settlement_statement.pdf")]:
        svc.upload_and_extract_document(u1, c3, dt, fn, (pdf_dir / fn).read_bytes())
    svc.record_reviewer_decision(rev, c3, {
        "decision": "UPHELD_INSURER_DECISION", "recommended_payout": 35000.0,
        "rationale": "Verified all three deductions against policy clauses 4.1 (INR 5,000 deductible) and 6.1 (non-medical toiletries & registration fee). Insurer settlement of INR 35,000 matches deterministic estimate with zero variance.",
        "checked_evidence": ["case3_policy_basic_care.pdf", "case3_hospital_bill_dengue.pdf", "case3_settlement_statement.pdf"],
    })

    return {"seeded": True, "claim_ids": [c1, c2, c3], "users": [u1["email"], u2["email"], rev["email"]]}


if __name__ == "__main__":
    print(seed_demo_data(force=True))
