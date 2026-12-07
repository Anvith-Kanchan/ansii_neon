"""Generate 10 realistic sample insurance PDFs across 3 end-to-end cases."""
from __future__ import annotations
from pathlib import Path
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer


def _build_pdf(output_path: Path, title: str, subtitle: str, pages_content: list):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(output_path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("H1", parent=styles["Heading1"], fontSize=15, textColor=colors.HexColor("#0f3d56"), spaceAfter=4)
    sub = ParagraphStyle("Sub", parent=styles["Normal"], fontSize=9.5, textColor=colors.HexColor("#475569"), spaceAfter=10)
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=11.5, textColor=colors.HexColor("#0f766e"), spaceBefore=10, spaceAfter=4)
    body = ParagraphStyle("Body", parent=styles["Normal"], fontSize=9.5, leading=13.5, spaceAfter=4)
    mono = ParagraphStyle("Mono", parent=styles["Code"], fontSize=8.5, leading=12.5, spaceAfter=3)

    story = [Paragraph(title, h1), Paragraph(subtitle, sub)]
    for page_idx, elements in enumerate(pages_content):
        if page_idx > 0:
            story.append(PageBreak())
        for kind, data in elements:
            if kind == "h2": story.append(Paragraph(data, h2))
            elif kind == "p": story.append(Paragraph(data, body))
            elif kind == "mono": story.append(Paragraph(data, mono))
            elif kind == "spacer": story.append(Spacer(1, data * mm))
    doc.build(story)


def generate_all_sample_pdfs(output_dir: Path | None = None) -> list[Path]:
    out = output_dir or (Path(__file__).resolve().parent / "pdfs")
    out.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    p1 = out / "case1_policy_healthshield_gold.pdf"
    _build_pdf(p1, "Aegis General Insurance — HealthShield Gold Policy Wordings", "Policy No: HSG-2023-884120 | Policyholder: Ananya Sharma | Policy Inception Date: 2023-04-01", [
        [
            ("h2", "Policy Schedule Summary"),
            ("p", "Policy Number: HSG-2023-884120"),
            ("p", "Policy Inception Date: 2023-04-01 (Continuous Renewal Active)"),
            ("p", "Sum Insured: INR 500,000 per policy year"),
            ("p", "Insured Member: Ananya Sharma (Age 34) | Contact: +91-9845012345 | PAN: ABCDE1234F | Aadhaar: 2345 6789 4321"),
            ("h2", "Section 3: Hospitalisation Coverage & Sub-limits"),
            ("p", "Clause 3.1: Room Rent Limit is capped at 1% of Sum Insured (INR 5,000 per day) for normal inpatient rooms."),
            ("p", "Clause 3.2: Proportionate Deduction — If the insured opts for a room category higher than the eligible room rent limit, associated clinical charges (Surgeon Fee, OT Charges, Doctor Visits) shall be subject to proportionate deduction. However, Pharmacy, Medicines, Diagnostics, Laboratory tests, and Implants billed at MRP are explicitly EXEMPT and shall not be subject to proportionate deduction."),
            ("p", "Clause 3.3: ICU Charges are covered up to 2% of Sum Insured (INR 10,000 per day)."),
            ("h2", "Section 4: Deductibles & Co-payment"),
            ("p", "Clause 4.1: Annual Deductible: INR 0."),
            ("p", "Clause 4.2: Co-payment of 10% applies to non-network hospitals; co-payment is WAIVED for Network hospitals (0% at network hospitals)."),
        ],
        [
            ("h2", "Section 5: Active Add-on Riders"),
            ("p", "Clause 5.1: Surgical Consumables Rider (Active) — Surgical consumables, laparoscopic kits, sutures, staplers, and OT disposables required during inpatient surgery are covered up to Sum Insured."),
            ("h2", "Section 6: Standard Exclusions"),
            ("p", "Clause 6.1: Non-Payable Items — Toiletries, hygiene kits, visitor passes, gloves for personal care, and Administrative Charges (registration fee, MRD fee, admission file charges) are excluded and not payable."),
            ("h2", "Section 7: Waiting Periods"),
            ("p", "Clause 7.1: Initial Waiting Period of 30 days from policy inception applies except for accidental emergencies."),
            ("p", "Clause 7.2: Specific Illness Waiting Period of 24 months applies to cataract, hernia, piles, sinusitis, and joint replacement."),
            ("h2", "Section 8: Claims Transparency"),
            ("p", "Clause 8.4: Reasonable and Customary charges deductions must be supported by a written comparative tariff benchmark for comparable hospitals in the same city."),
        ],
    ])
    generated.append(p1)

    b1 = out / "case1_hospital_bill_apollo.pdf"
    _build_pdf(b1, "Apollo Multispecialty Hospital — Final Itemised Inpatient Bill", "Bill No: APH-2026-44109 | Patient: Ananya Sharma | Network Status: Network", [[
        ("p", "Hospital: Apollo Multispecialty Hospital, Bengaluru"),
        ("p", "Network Status: Network"),
        ("p", "Admission Date: 2026-08-10 | Discharge Date: 2026-08-14"),
        ("h2", "Itemised Hospital Charges"),
        ("mono", "2026-08-10 | Deluxe Single Room Rent (4 Days) | 4 | 8000 | 32000"),
        ("mono", "2026-08-11 | Surgeon Fee - Laparoscopic Appendectomy | 1 | 60000 | 60000"),
        ("mono", "2026-08-11 | Operation Theatre & Anaesthesia Charges | 1 | 24000 | 24000"),
        ("mono", "2026-08-12 | Visiting Physician & Consultant Rounds | 4 | 3000 | 12000"),
        ("mono", "2026-08-12 | Inpatient Pharmacy & IV Antibiotics | 1 | 28000 | 28000"),
        ("mono", "2026-08-10 | Diagnostics - USG Abdomen & Blood Lab Tests | 1 | 16000 | 16000"),
        ("mono", "2026-08-11 | Laparoscopic Surgical Consumables Kit & Sutures | 1 | 18000 | 18000"),
        ("mono", "2026-08-10 | Admission Registration Fee & MRD Charge | 1 | 1500 | 1500"),
        ("mono", "2026-08-10 | Patient Toiletries, Gloves & Hygiene Kit | 1 | 5000 | 5000"),
        ("spacer", 4),
        ("p", "<b>Grand Total Billed: INR 196,500.00</b>"),
    ]])
    generated.append(b1)

    d1 = out / "case1_discharge_summary.pdf"
    _build_pdf(d1, "Apollo Multispecialty Hospital — Clinical Discharge Summary", "UHID: APH99201 | Department of General & Laparoscopic Surgery", [[
        ("p", "Patient Name: Ananya Sharma"),
        ("p", "Date of Admission: 2026-08-10"),
        ("p", "Date of Discharge: 2026-08-14"),
        ("p", "Admission Type: Emergency Hospitalisation"),
        ("p", "Room Category: Deluxe Single Room"),
        ("p", "Final Diagnosis: Acute Appendicitis (ICD-10: K35.80)"),
        ("p", "Procedure Performed: Emergency Laparoscopic Appendectomy under General Anaesthesia"),
        ("p", "Pre-Existing Diseases: None reported"),
        ("h2", "Clinical Course"),
        ("p", "Patient presented with acute right iliac fossa pain and fever. Ultrasound confirmed acute appendicitis. Underwent uncomplicated laparoscopic appendectomy on 2026-08-11. Discharged in stable condition on 2026-08-14."),
    ]])
    generated.append(d1)

    s1 = out / "case1_settlement_statement.pdf"
    _build_pdf(s1, "Aegis General Insurance — Claim Settlement & Deduction Statement", "Settlement Ref: SET-2026-77312 | Policy No: HSG-2023-884120", [[
        ("p", "Settlement Ref: SET-2026-77312"),
        ("p", "Settlement Date: 2026-08-22"),
        ("p", "Claim Decision: Partially Approved"),
        ("p", "Total Claimed: INR 196,500.00"),
        ("p", "Total Deducted: INR 105,000.00"),
        ("p", "Approved Amount: INR 91,500.00"),
        ("h2", "Itemised Insurer Deductions"),
        ("mono", "Deluxe Single Room Rent (4 Days) | 32000 | 12000 | 20000 | Room rent cap exceeded (Clause 3.1: INR 5,000/day)"),
        ("mono", "Surgeon Fee, OT & Doctor Visits | 96000 | 36000 | 60000 | Proportionate deduction 37.5% applied (Clause 3.2)"),
        ("mono", "Admission Registration Fee & MRD Charge | 1500 | 1500 | 0 | Non-payable administrative charges excluded (Clause 6.1)"),
        ("mono", "Patient Toiletries, Gloves & Hygiene Kit | 5000 | 5000 | 0 | Non-medical toiletries excluded (Clause 6.1)"),
        ("mono", "Inpatient Pharmacy & IV Antibiotics | 28000 | 10500 | 17500 | Proportionate deduction 37.5% applied on pharmacy"),
        ("mono", "Diagnostics - USG Abdomen & Blood Lab Tests | 16000 | 6000 | 10000 | Proportionate deduction 37.5% applied on diagnostics"),
        ("mono", "Laparoscopic Surgical Consumables Kit & Sutures | 18000 | 18000 | 0 | Disallowed as non-payable surgical consumables"),
        ("mono", "Surgeon Fee - Laparoscopic Appendectomy | 60000 | 16000 | 44000 | Deducted as per Reasonable and Customary norms"),
    ]])
    generated.append(s1)

    p2 = out / "case2_policy_silvercare.pdf"
    _build_pdf(p2, "NovaHealth Assurance — SilverCare Senior Policy Document", "Policy No: NHA-2024-550912 | Policyholder: Rajesh Verma", [[
        ("p", "Policy Number: NHA-2024-550912"),
        ("p", "Policy Inception Date: 2024-06-01"),
        ("p", "Sum Insured: INR 400,000"),
        ("p", "Clause 3.1: Room Rent Limit is 1% of Sum Insured (INR 4,000 per day)."),
        ("p", "Clause 3.5: Disease Sub-limit — Cataract treatment is capped at INR 40,000 per eye including surgery and intraocular lens."),
        ("p", "Clause 4.2: Co-payment of 10% applies to all admissible claims for insured persons aged 60+."),
        ("p", "Clause 6.1: Non-Payable Administrative Charges and toiletries are excluded and not payable."),
        ("p", "Clause 7.2: Specific Illness Waiting Period of 24 months applies to cataract, hernia, and joint replacement from original policy inception date."),
    ]])
    generated.append(p2)

    b2 = out / "case2_hospital_bill_cataract.pdf"
    _build_pdf(b2, "Sankara Vision Eye Centre — Final Daycare Bill", "Bill No: SVE-2026-1094 | Patient: Rajesh Verma", [[
        ("p", "Hospital: Sankara Vision Eye Centre, Bengaluru"),
        ("p", "Network Status: Network"),
        ("h2", "Itemised Charges"),
        ("mono", "2026-09-12 | Cataract Phacoemulsification Surgery (Right Eye) | 1 | 30000 | 30000"),
        ("mono", "2026-09-12 | Foldable Intraocular Lens (IOL) Implant | 1 | 18000 | 18000"),
        ("mono", "2026-09-12 | Pre-op Biometry & Eye Diagnostics | 1 | 3000 | 3000"),
        ("mono", "2026-09-12 | Admission File & Registration Fee | 1 | 1000 | 1000"),
        ("p", "<b>Grand Total Billed: INR 52,000.00</b>"),
    ]])
    generated.append(b2)

    s2 = out / "case2_deduction_letter.pdf"
    _build_pdf(s2, "NovaHealth Assurance — Claim Deduction & Repudiation Letter", "Settlement Ref: NHA-DEC-2026-3302 | Policy No: NHA-2024-550912", [[
        ("p", "Settlement Ref: NHA-DEC-2026-3302"),
        ("p", "Settlement Date: 2026-09-20"),
        ("p", "Claim Decision: Rejected"),
        ("p", "Total Claimed: INR 52,000.00"),
        ("p", "Total Deducted: INR 52,000.00"),
        ("p", "Approved Amount: INR 0.00"),
        ("h2", "Itemised Reasons for Deduction / Rejection"),
        ("mono", "Cataract Phacoemulsification Surgery (Right Eye) | 30000 | 30000 | 0 | Rejected under 24-month specific illness waiting period (Clause 7.2)"),
        ("mono", "Foldable Intraocular Lens (IOL) Implant | 18000 | 18000 | 0 | Original implant invoice and barcode sticker not submitted / missing"),
        ("mono", "Pre-op Biometry & Eye Diagnostics | 3000 | 3000 | 0 | Disallowed as per policy terms"),
        ("mono", "Admission File & Registration Fee | 1000 | 1000 | 0 | Administrative charges excluded (Clause 6.1)"),
    ]])
    generated.append(s2)

    p3 = out / "case3_policy_basic_care.pdf"
    _build_pdf(p3, "Veritas Health Insurance — BasicCare Indemnity Policy", "Policy No: VHI-2025-119044 | Policyholder: Meera Nair", [[
        ("p", "Policy Number: VHI-2025-119044"),
        ("p", "Policy Inception Date: 2025-01-15"),
        ("p", "Sum Insured: INR 300,000"),
        ("p", "Clause 3.1: Room Rent Limit is capped at INR 4,000 per day."),
        ("p", "Clause 4.1: Per Claim Deductible: INR 5,000."),
        ("p", "Clause 6.1: Non-Payable Toiletries, personal hygiene kits, and Administrative Charges are excluded and not payable."),
        ("p", "Clause 7.1: Initial Waiting Period of 30 days from policy inception."),
    ]])
    generated.append(p3)

    b3 = out / "case3_hospital_bill_dengue.pdf"
    _build_pdf(b3, "Manipal City Hospital — Final Itemised Bill", "Bill No: MCH-2026-7780 | Patient: Meera Nair", [[
        ("p", "Hospital: Manipal City Hospital, Bengaluru"),
        ("p", "Network Status: Network"),
        ("h2", "Itemised Hospital Charges"),
        ("mono", "2026-10-02 | Semi-Private Room Rent (3 Days) | 3 | 3500 | 10500"),
        ("mono", "2026-10-02 | Physician Consultation & Daily Rounds | 3 | 2000 | 6000"),
        ("mono", "2026-10-02 | Dengue NS1 Antigen & Daily CBC Platelet Pathology | 1 | 8500 | 8500"),
        ("mono", "2026-10-03 | IV Fluids, Saline & Inpatient Pharmacy | 1 | 15000 | 15000"),
        ("mono", "2026-10-02 | Patient Toiletries & Hygiene Kit | 1 | 2500 | 2500"),
        ("mono", "2026-10-02 | Admission Registration Fee | 1 | 1000 | 1000"),
        ("p", "<b>Grand Total Billed: INR 43,500.00</b>"),
    ]])
    generated.append(b3)

    s3 = out / "case3_settlement_statement.pdf"
    _build_pdf(s3, "Veritas Health Insurance — Claim Settlement Statement", "Settlement Ref: VHI-SET-2026-8841 | Policy No: VHI-2025-119044", [[
        ("p", "Settlement Ref: VHI-SET-2026-8841"),
        ("p", "Settlement Date: 2026-10-10"),
        ("p", "Claim Decision: Settled"),
        ("p", "Total Claimed: INR 43,500.00"),
        ("p", "Total Deducted: INR 8,500.00"),
        ("p", "Approved Amount: INR 35,000.00"),
        ("h2", "Itemised Deductions"),
        ("mono", "Patient Toiletries & Hygiene Kit | 2500 | 2500 | 0 | Non-medical toiletries excluded (Clause 6.1)"),
        ("mono", "Admission Registration Fee | 1000 | 1000 | 0 | Administrative charges excluded (Clause 6.1)"),
        ("mono", "Policy Deductible Applied | 40000 | 5000 | 35000 | Per claim deductible applied (Clause 4.1)"),
    ]])
    generated.append(s3)

    return generated


if __name__ == "__main__":
    files = generate_all_sample_pdfs()
    print(f"Generated {len(files)} sample PDFs.")
