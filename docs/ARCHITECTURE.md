# ClaimLens System Architecture

## 1. Layered Modular Design

```
frontend/ (Vanilla HTML/CSS/JS SPA — Role-Aware Policyholder & Reviewer Workspace)
   │  REST + Bearer JWT + Multipart Upload
   ▼
backend/main.py (FastAPI)  /  backend/standalone_server.py (Zero-dependency fallback)
   │
   ▼
backend/services/workflow_service.py (Orchestration, RBAC, Persistence, Timeline)
   ├── document_intelligence.py (Stage 1 PDF/TXT extraction + OCR check + Stage 2 parsing)
   ├── llm_adapter.py           (Optional grounded OpenAI/Gemini classifier + safe fallback)
   ├── coverage_engine.py       (Clause mapping, waiting periods, epistemic certainty labels)
   ├── estimation_engine.py     (Decimal-only 8-step waterfall + SHA-256 reproducibility hash)
   ├── settlement_verifier.py   (Neutral deduction audit against policy rules)
   └── grievance_engine.py      (Clause-referenced reassessment drafts + IRDAI workflow)
   │
   ▼
backend/database.py (Normalized 12-Table SQLite Schema with Foreign Keys & Transactions)
```

## 2. Database Schema (12 Tables)
- `users`: Policyholders, Claims Reviewers, Admins (PBKDF2-SHA256 hashes).
- `claims`: Claim metadata, financial totals, discrepancy counters, workflow status.
- `documents`: Uploaded files, SHA-256 checksums, OCR flags, redacted raw text, parsed JSON.
- `policy_clauses`: Extracted clauses with verbatim excerpts, page numbers, structured rule values.
- `bill_items`: Normalized hospital bill line items with categories, quantities, and page links.
- `coverage_analyses`: Epistemic summaries, missing documents, item-level coverage mappings.
- `claim_estimations`: Reproducible Decimal waterfall steps and SHA-256 hashes.
- `settlement_verifications`: Estimated vs. actual payouts, variance, line-by-line deduction assessments.
- `grievances`: Versioned editable reassessment drafts, checklists, and escalation steps.
- `claim_events`: Chronological timeline of uploads, analyses, communications, and decisions.
- `reviewer_decisions`: Formal reviewer audit outcomes with rationale and evidence list.
- `audit_logs`: PII-redacted security and compliance trail.

## 3. AI Guardrails & Determinism
- **No LLM arithmetic**: All financial math executes in `estimation_engine.py` via `decimal.Decimal`.
- **Source grounding**: Policy clauses store exact verbatim excerpts and page numbers.
- **Graceful degradation**: If `LLM_PROVIDER=none` or an external API fails/times out, the platform seamlessly uses deterministic rules and surfaces a clear UI indicator.
