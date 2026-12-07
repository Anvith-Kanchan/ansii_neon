# ClaimLens — Health Insurance Claim Intelligence & Resolution Platform

ClaimLens is a full-stack, evidence-backed Health Insurance Claim Intelligence Platform that helps **Policyholders** and **Claims Reviewers** extract structured rules from health insurance policies and hospital bills, compute deterministic claim payout estimates, verify insurer settlements neutrally, and prepare IRDAI-aligned grievance & reconsideration letters.

## Key Capabilities

1. **Multi-Stage Document Intelligence Pipeline (`backend/services/document_intelligence.py`)**
   - Ingests Health Insurance Policies, Itemised Hospital Bills, Discharge Summaries, Insurer Settlement Statements, Deduction Letters, and Supporting Evidence (PDF / TXT).
   - Tracks page numbers, verbatim policy excerpts, SHA-256 checksums, extraction confidence, and automatic OCR / manual-review flags for low-text or scanned PDFs.
2. **Clause-Traceable Policy Coverage Analysis (`backend/services/coverage_engine.py`)**
   - Maps every bill line item to extracted policy clauses (Sum Insured, Room Rent & ICU limits, Proportionate Deduction & exemptions, Deductibles, Co-payment & network waivers, Surgical Consumables Riders, Disease Sub-limits, and Waiting Periods).
   - Labels every finding explicitly as `CONFIRMED`, `ASSUMPTION`, or `NEEDS_HUMAN_REVIEW`, and detects missing supporting documents.
3. **Deterministic Financial Claim Estimator (`backend/services/estimation_engine.py`)**
   - Uses Python `Decimal` arithmetic (zero LLM math) with an 8-step transparent waterfall and SHA-256 reproducibility hash.
4. **Neutral Settlement Verification Engine (`backend/services/settlement_verifier.py`)**
   - Audits insurer deductions line-by-line against policy provisions, categorizing each as `ALIGNED_WITH_POLICY`, `POTENTIALLY_CONTESTABLE`, `INSUFFICIENTLY_EXPLAINED`, `REQUIRES_DOCUMENTATION`, or `NEEDS_FURTHER_VERIFICATION`.
5. **Grievance & Reconsideration Letter Builder (`backend/services/grievance_engine.py`)**
   - Generates editable, clause-referenced reassessment letters with an evidence checklist and a 4-stage IRDAI escalation guide (Insurer GRO 15-day SLA → IRDAI Bima Bharosa / 155255 → Insurance Ombudsman up to ₹50 Lakh).
6. **Security, RBAC & Auditability (`backend/security.py`)**
   - PBKDF2-SHA256 password hashing, HMAC-SHA256 JWT tokens, strict Policyholder vs. Claims Reviewer RBAC isolation, automatic PII redaction (Aadhaar, PAN, phone, email), and compliance audit logs.
7. **Pluggable AI with Safe Fallback (`backend/services/llm_adapter.py`)**
   - Works 100% offline/deterministically by default (`LLM_PROVIDER=none`), with optional OpenAI or Gemini enrichment for ambiguous medical terminology and automatic deterministic fallback on timeout/error.

---

## Quick Start (Local)

### Option A — Instant Standalone Server (Zero ASGI Setup)
```bash
pip install pypdf reportlab
python run_standalone.py
```
Open **http://127.0.0.1:8000** in your browser.

### Option B — Full FastAPI + Uvicorn Server (with OpenAPI `/docs`)
```bash
pip install -r requirements.txt
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```
- Web App: **http://127.0.0.1:8000**
- Interactive API Docs (Swagger): **http://127.0.0.1:8000/docs**

### Option C — Docker Compose
```bash
docker compose up --build
```

---

## Preloaded Demo Accounts & Sample Cases

The database auto-seeds on first startup with **3 realistic end-to-end sample claims** built from 10 real PDFs located in `sample_data/pdfs/`:

| Role | Email | Password | Included Cases |
|---|---|---|---|
| **Policyholder** | `ananya.sharma@example.com` | `Password123!` | Case 1 (Apollo Appendectomy — ₹50,500 contestable variance + Grievance Draft), Case 3 (Dengue — ₹0 variance, aligned settlement) |
| **Policyholder** | `rajesh.verma@example.com` | `Password123!` | Case 2 (Cataract — ₹40,000 sub-limit, 10% co-pay, disputed waiting period + missing IOL sticker) |
| **Claims Reviewer** | `priya.reviewer@claimlens.io` | `Reviewer123!` | Full access to all 3 claims, Reviewer Decision Panel, and Compliance Audit Logs |

---

## Running Automated Tests

```bash
python -m unittest discover -s tests -v
```
