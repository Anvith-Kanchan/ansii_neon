"""End-to-end claim workflow orchestrator and persistent repository service."""
from __future__ import annotations
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend import config, database, security
from backend.services.coverage_engine import analyze_policy_coverage
from backend.services.document_intelligence import extract_document
from backend.services.estimation_engine import estimate_claim_settlement
from backend.services.grievance_engine import generate_grievance_draft
from backend.services.llm_adapter import LLMAdapter
from backend.services.settlement_verifier import verify_settlement


class ServiceError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class ClaimWorkflowService:
    def __init__(self, db_path: Optional[Path] = None, llm_adapter: Optional[LLMAdapter] = None):
        self.db_path = db_path or config.DB_PATH
        self.llm_adapter = llm_adapter or LLMAdapter()

    def register_user(self, email: str, full_name: str, password: str, role: str = "policyholder") -> Dict[str, Any]:
        email_norm = email.strip().lower()
        if role not in ("policyholder", "reviewer"):
            raise ServiceError("Role must be 'policyholder' or 'reviewer'", 400)
        user_id = f"usr_{uuid.uuid4().hex[:10]}"
        now = database.utc_now()
        with database.db_session(self.db_path) as conn:
            if conn.execute("SELECT id FROM users WHERE email = ?", (email_norm,)).fetchone():
                raise ServiceError("An account with this email already exists.", 409)
            conn.execute(
                "INSERT INTO users (id, email, full_name, role, password_hash, phone_masked, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, email_norm, full_name.strip(), role, security.hash_password(password), "XXX-XXXXX00", now),
            )
            user = database.row_to_dict(conn.execute("SELECT id, email, full_name, role, created_at FROM users WHERE id = ?", (user_id,)).fetchone())
        security.record_audit_log("USER_REGISTER", "user", user_id, user_id, role, f"Registered {email_norm}", self.db_path)
        return {"user": user, "access_token": security.create_access_token(user), "token_type": "bearer"}

    def authenticate_user(self, email: str, password: str) -> Dict[str, Any]:
        email_norm = email.strip().lower()
        with database.db_session(self.db_path) as conn:
            row = database.row_to_dict(conn.execute("SELECT * FROM users WHERE email = ?", (email_norm,)).fetchone())
        if not row or not security.verify_password(password, row["password_hash"]):
            raise ServiceError("Invalid email or password.", 401)
        user = {k: row[k] for k in ("id", "email", "full_name", "role", "created_at")}
        security.record_audit_log("USER_LOGIN", "user", user["id"], user["id"], user["role"], "User authenticated", self.db_path)
        return {"user": user, "access_token": security.create_access_token(user), "token_type": "bearer"}

    def create_claim(self, user: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
        claim_id = f"clm_{uuid.uuid4().hex[:10]}"
        claim_number = f"CLM-2026-{uuid.uuid4().hex[:6].upper()}"
        now = database.utc_now()
        user_id = user.get("sub") or user.get("id")
        with database.db_session(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO claims (
                    id, claim_number, policyholder_id, patient_name, insurer_name, policy_number,
                    hospital_name, diagnosis, admission_date, discharge_date, policy_inception_date,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SUBMITTED', ?, ?)
                """,
                (
                    claim_id, claim_number, user_id, payload["patient_name"].strip(), payload["insurer_name"].strip(),
                    payload["policy_number"].strip(), payload["hospital_name"].strip(), (payload.get("diagnosis") or "").strip(),
                    payload.get("admission_date"), payload.get("discharge_date"), payload.get("policy_inception_date"), now, now,
                ),
            )
            self._add_event(conn, claim_id, "CLAIM_CREATED", user_id, user.get("role"), "Claim dossier created", f"Created claim {claim_number} for {payload['patient_name']} at {payload['hospital_name']}.")
        security.record_audit_log("CLAIM_CREATE", "claim", claim_id, user_id, user.get("role"), f"Created {claim_number}", self.db_path)
        return self.get_claim_detail(user, claim_id)

    def list_claims(self, user: Dict[str, Any], status_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        role = user.get("role")
        user_id = user.get("sub") or user.get("id")
        with database.db_session(self.db_path) as conn:
            params: List[Any] = []
            clauses: List[str] = []
            if role == "policyholder":
                clauses.append("c.policyholder_id = ?")
                params.append(user_id)
            if status_filter:
                clauses.append("c.status = ?")
                params.append(status_filter)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            return database.rows_to_list(
                conn.execute(
                    f"""
                    SELECT c.*,
                           (SELECT COUNT(*) FROM documents d WHERE d.claim_id = c.id) AS document_count,
                           (SELECT COUNT(*) FROM grievances g WHERE g.claim_id = c.id) AS grievance_count
                    FROM claims c {where} ORDER BY c.updated_at DESC
                    """,
                    params,
                ).fetchall()
            )

    def get_dashboard_summary(self, user: Dict[str, Any]) -> Dict[str, Any]:
        claims = self.list_claims(user)
        return {
            "role": user.get("role"),
            "total_claims": len(claims),
            "total_submitted_amount": round(sum(float(c.get("total_billed") or 0) for c in claims), 2),
            "total_estimated_payout": round(sum(float(c.get("estimated_insurer_payout") or 0) for c in claims), 2),
            "total_actual_settlement": round(sum(float(c.get("actual_insurer_payout") or 0) for c in claims), 2),
            "total_contestable_discrepancy": round(sum(max(0.0, float(c.get("discrepancy_amount") or 0)) for c in claims), 2),
            "attention_count": sum(1 for c in claims if (c.get("discrepancy_count") or 0) > 0 or c.get("status") in ("DISCREPANCY_FLAGGED", "NEEDS_INFO", "GRIEVANCE_DRAFTED")),
            "claims": claims,
            "currency_symbol": config.CURRENCY_SYMBOL,
        }

    def _require_claim_access(self, conn, user: Dict[str, Any], claim_id: str) -> Dict[str, Any]:
        claim = database.row_to_dict(conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone())
        if not claim:
            raise ServiceError("Claim not found.", 404)
        if not security.can_access_claim(user, claim):
            raise ServiceError("Access denied: you do not have permission to view this claim.", 403)
        return claim

    def get_claim_detail(self, user: Dict[str, Any], claim_id: str) -> Dict[str, Any]:
        with database.db_session(self.db_path) as conn:
            claim = self._require_claim_access(conn, user, claim_id)
            docs = database.rows_to_list(conn.execute("SELECT * FROM documents WHERE claim_id = ? ORDER BY uploaded_at ASC", (claim_id,)).fetchall())
            for d in docs:
                d["extracted"] = database.loads(d.pop("extracted_json", None), {})
                d["warnings"] = database.loads(d.pop("warnings_json", None), [])
                d["ocr_required"] = bool(d["ocr_required"])

            clauses = database.rows_to_list(conn.execute("SELECT * FROM policy_clauses WHERE claim_id = ? ORDER BY page_number ASC, clause_code ASC", (claim_id,)).fetchall())
            for c in clauses:
                c["structured_value"] = database.loads(c.pop("structured_value_json", None), {})

            bill_items = database.rows_to_list(conn.execute("SELECT * FROM bill_items WHERE claim_id = ? ORDER BY line_number ASC", (claim_id,)).fetchall())
            cov_row = database.row_to_dict(conn.execute("SELECT * FROM coverage_analyses WHERE claim_id = ? ORDER BY created_at DESC LIMIT 1", (claim_id,)).fetchone())
            coverage = database.loads(cov_row["analysis_json"]) if cov_row else None

            est_row = database.row_to_dict(conn.execute("SELECT * FROM claim_estimations WHERE claim_id = ? ORDER BY created_at DESC LIMIT 1", (claim_id,)).fetchone())
            estimation = ({**est_row, "calculation_steps": database.loads(est_row.pop("calculation_steps_json", None), [])} if est_row else None)

            ver_row = database.row_to_dict(conn.execute("SELECT * FROM settlement_verifications WHERE claim_id = ? ORDER BY created_at DESC LIMIT 1", (claim_id,)).fetchone())
            verification = ({**ver_row, "discrepancies": database.loads(ver_row.pop("discrepancies_json", None), [])} if ver_row else None)

            grievances = database.rows_to_list(conn.execute("SELECT * FROM grievances WHERE claim_id = ? ORDER BY version DESC", (claim_id,)).fetchall())
            for g in grievances:
                g["contested_items"] = database.loads(g.pop("contested_items_json", None), [])
                g["evidence_checklist"] = database.loads(g.pop("evidence_checklist_json", None), [])
                g["next_steps"] = database.loads(g.pop("next_steps_json", None), [])

            events = database.rows_to_list(conn.execute("SELECT * FROM claim_events WHERE claim_id = ? ORDER BY created_at DESC", (claim_id,)).fetchall())
            for e in events:
                e["metadata"] = database.loads(e.pop("metadata_json", None), {})

            decisions = database.rows_to_list(
                conn.execute(
                    "SELECT rd.*, u.full_name AS reviewer_name, u.email AS reviewer_email FROM reviewer_decisions rd JOIN users u ON u.id = rd.reviewer_id WHERE rd.claim_id = ? ORDER BY rd.created_at DESC",
                    (claim_id,),
                ).fetchall()
            )
            for dec in decisions:
                dec["checked_evidence"] = database.loads(dec.pop("checked_evidence_json", None), [])

        return {
            "claim": claim, "documents": docs, "policy_clauses": clauses, "bill_items": bill_items,
            "coverage_analysis": coverage, "estimation": estimation, "settlement_verification": verification,
            "grievances": grievances, "timeline": events, "reviewer_decisions": decisions,
            "currency_symbol": config.CURRENCY_SYMBOL,
        }

    def upload_and_extract_document(
        self, user: Dict[str, Any], claim_id: str, doc_type: str, filename: str, content: bytes, content_type: str = "application/pdf",
    ) -> Dict[str, Any]:
        valid_types = {"policy", "hospital_bill", "discharge_summary", "pre_auth", "claim_form", "settlement_statement", "deduction_letter", "supporting_evidence"}
        if doc_type not in valid_types:
            raise ServiceError(f"Unsupported document type '{doc_type}'.", 400)
        if not content:
            raise ServiceError("Uploaded file is empty.", 400)
        if len(content) > config.MAX_UPLOAD_BYTES:
            raise ServiceError(f"File exceeds maximum allowed size ({config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB).", 413)

        user_id = user.get("sub") or user.get("id")
        doc_id = f"doc_{uuid.uuid4().hex[:10]}"
        safe_name = Path(filename).name.replace(" ", "_")
        storage_path = config.UPLOAD_DIR / f"{doc_id}_{safe_name}"
        storage_path.write_bytes(content)

        extracted = extract_document(doc_type, safe_name, content, doc_id, llm_adapter=self.llm_adapter)
        parsed = extracted["parsed"]
        now = database.utc_now()

        with database.db_session(self.db_path) as conn:
            claim = self._require_claim_access(conn, user, claim_id)
            conn.execute(
                """
                INSERT INTO documents (
                    id, claim_id, doc_type, filename, storage_path, content_type, file_size, sha256,
                    page_count, extraction_status, extraction_confidence, ocr_required, raw_text_redacted,
                    extracted_json, warnings_json, uploaded_by, uploaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc_id, claim_id, doc_type, safe_name, str(storage_path), content_type, len(content),
                    security.sha256_bytes(content), extracted["page_count"],
                    "NEEDS_REVIEW" if extracted["ocr_required"] else "EXTRACTED", extracted["confidence"],
                    1 if extracted["ocr_required"] else 0, extracted["raw_text_redacted"],
                    database.dumps(parsed), database.dumps(extracted["warnings"]), user_id, now,
                ),
            )
            if doc_type == "policy":
                conn.execute("DELETE FROM policy_clauses WHERE claim_id = ?", (claim_id,))
                for c in parsed.get("clauses", []):
                    conn.execute(
                        "INSERT INTO policy_clauses (id, claim_id, document_id, clause_code, category, title, verbatim_excerpt, page_number, structured_value_json, confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (c["id"], claim_id, doc_id, c["clause_code"], c["category"], c["title"], c["verbatim_excerpt"], c["page_number"], database.dumps(c["structured_value"]), c["confidence"]),
                    )
                inc_dt = (parsed.get("metadata") or {}).get("policy_inception_date")
                if inc_dt and not claim.get("policy_inception_date"):
                    conn.execute("UPDATE claims SET policy_inception_date = ?, updated_at = ? WHERE id = ?", (inc_dt, now, claim_id))
            elif doc_type == "hospital_bill":
                conn.execute("DELETE FROM bill_items WHERE claim_id = ?", (claim_id,))
                for it in parsed.get("bill_items", []):
                    conn.execute(
                        "INSERT INTO bill_items (id, claim_id, document_id, line_number, service_date, category, description, quantity, unit_price, billed_amount, page_number, raw_line) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (it["id"], claim_id, doc_id, it["line_number"], it["service_date"], it["category"], it["description"], it["quantity"], it["unit_price"], it["billed_amount"], it["page_number"], it["raw_line"]),
                    )
                conn.execute("UPDATE claims SET total_billed = ?, ai_mode = ?, updated_at = ? WHERE id = ?", ((parsed.get("metadata") or {}).get("total_billed", 0.0), extracted["ai_mode"], now, claim_id))
            elif doc_type == "discharge_summary":
                meta = parsed.get("metadata") or {}
                conn.execute(
                    "UPDATE claims SET diagnosis = COALESCE(NULLIF(?, ''), diagnosis), admission_date = COALESCE(?, admission_date), discharge_date = COALESCE(?, discharge_date), updated_at = ? WHERE id = ?",
                    (meta.get("diagnosis"), meta.get("admission_date"), meta.get("discharge_date"), now, claim_id),
                )
            self._add_event(conn, claim_id, "DOCUMENT_UPLOADED", user_id, user.get("role"), f"Uploaded {doc_type.replace('_', ' ').title()}", f"Ingested '{safe_name}' ({extracted['page_count']} page(s), confidence {int(extracted['confidence']*100)}%).", {"document_id": doc_id, "doc_type": doc_type, "warnings": extracted["warnings"]})

        security.record_audit_log("DOCUMENT_UPLOAD", "document", doc_id, user_id, user.get("role"), f"{doc_type}:{safe_name}", self.db_path)

        detail = self.get_claim_detail(user, claim_id)
        if detail["policy_clauses"] and detail["bill_items"]:
            self.run_analysis_and_estimation(user, claim_id)
        if doc_type in ("settlement_statement", "deduction_letter"):
            if self.get_claim_detail(user, claim_id)["estimation"]:
                self.run_settlement_verification(user, claim_id, doc_id)

        return {
            "document_id": doc_id,
            "extraction": {
                "page_count": extracted["page_count"], "confidence": extracted["confidence"],
                "ocr_required": extracted["ocr_required"], "ai_mode": extracted["ai_mode"],
                "warnings": extracted["warnings"], "parsed": parsed,
            },
            "claim_detail": self.get_claim_detail(user, claim_id),
        }

    def run_analysis_and_estimation(self, user: Dict[str, Any], claim_id: str) -> Dict[str, Any]:
        detail = self.get_claim_detail(user, claim_id)
        claim = detail["claim"]
        if not detail["bill_items"]:
            raise ServiceError("Cannot run coverage analysis without an extracted itemised hospital bill.", 400)

        coverage = analyze_policy_coverage(claim=claim, documents=detail["documents"], clauses=detail["policy_clauses"], bill_items=detail["bill_items"])
        estimation = estimate_claim_settlement(detail["bill_items"], coverage)
        now = database.utc_now()
        user_id = user.get("sub") or user.get("id")

        with database.db_session(self.db_path) as conn:
            self._require_claim_access(conn, user, claim_id)
            conn.execute(
                "INSERT INTO coverage_analyses (id, claim_id, analysis_json, confirmed_count, assumption_count, human_review_count, missing_docs_json, ai_status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"cov_{uuid.uuid4().hex[:10]}", claim_id, database.dumps(coverage), coverage["epistemic_summary"]["confirmed"], coverage["epistemic_summary"]["assumptions"], coverage["epistemic_summary"]["needs_human_review"], database.dumps(coverage["missing_documents"]), claim.get("ai_mode", "deterministic"), now),
            )
            conn.execute(
                "INSERT INTO claim_estimations (id, claim_id, total_billed, admissible_amount, total_deductions, estimated_insurer_payout, estimated_customer_liability, calculation_steps_json, reproducibility_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"est_{uuid.uuid4().hex[:10]}", claim_id, estimation["total_billed"], estimation["admissible_amount"], estimation["total_deductions"], estimation["estimated_insurer_payout"], estimation["estimated_customer_liability"], database.dumps(estimation["calculation_steps"]), estimation["reproducibility_hash"], now),
            )
            new_status = claim["status"] if claim["status"] in ("DISCREPANCY_FLAGGED", "GRIEVANCE_DRAFTED", "SETTLEMENT_VERIFIED") else ("NEEDS_INFO" if coverage["missing_documents"] else "ESTIMATED")
            conn.execute(
                "UPDATE claims SET total_billed = ?, estimated_insurer_payout = ?, estimated_customer_liability = ?, status = ?, updated_at = ? WHERE id = ?",
                (estimation["total_billed"], estimation["estimated_insurer_payout"], estimation["estimated_customer_liability"], new_status, now, claim_id),
            )
            self._add_event(conn, claim_id, "ANALYSIS_COMPLETED", user_id, user.get("role"), "Coverage analysis & deterministic estimate completed", f"Estimated insurer payout: {config.CURRENCY_SYMBOL}{estimation['estimated_insurer_payout']:,.2f}; customer liability: {config.CURRENCY_SYMBOL}{estimation['estimated_customer_liability']:,.2f} (Hash: {estimation['reproducibility_hash'][:12]}).")

        return {"coverage_analysis": coverage, "estimation": estimation}

    def run_settlement_verification(self, user: Dict[str, Any], claim_id: str, settlement_document_id: Optional[str] = None) -> Dict[str, Any]:
        detail = self.get_claim_detail(user, claim_id)
        if not detail["coverage_analysis"] or not detail["estimation"]:
            self.run_analysis_and_estimation(user, claim_id)
            detail = self.get_claim_detail(user, claim_id)

        settlement_doc = next((d for d in reversed(detail["documents"]) if (settlement_document_id and d["id"] == settlement_document_id) or (not settlement_document_id and d["doc_type"] in ("settlement_statement", "deduction_letter"))), None)
        if not settlement_doc:
            raise ServiceError("Please upload an insurer settlement statement or deduction letter first.", 400)

        fresh_est = estimate_claim_settlement(detail["bill_items"], detail["coverage_analysis"])
        result = verify_settlement(fresh_est, detail["coverage_analysis"], detail["policy_clauses"], settlement_doc["extracted"])
        now = database.utc_now()
        user_id = user.get("sub") or user.get("id")
        new_status = "DISCREPANCY_FLAGGED" if result["contestable_count"] > 0 else "SETTLEMENT_VERIFIED"

        with database.db_session(self.db_path) as conn:
            self._require_claim_access(conn, user, claim_id)
            conn.execute(
                "INSERT INTO settlement_verifications (id, claim_id, settlement_document_id, estimated_payout, actual_payout, variance_amount, contestable_amount, discrepancies_json, summary_text, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"ver_{uuid.uuid4().hex[:10]}", claim_id, settlement_doc["id"], result["estimated_payout"], result["actual_payout"], result["variance_amount"], result["contestable_amount"], database.dumps(result["discrepancies"]), result["summary_text"], now),
            )
            conn.execute(
                "UPDATE claims SET actual_insurer_payout = ?, discrepancy_amount = ?, discrepancy_count = ?, status = ?, updated_at = ? WHERE id = ?",
                (result["actual_payout"], result["contestable_amount"], result["contestable_count"], new_status, now, claim_id),
            )
            self._add_event(conn, claim_id, "SETTLEMENT_VERIFIED", user_id, user.get("role"), "Insurer settlement verified", result["summary_text"], {"contestable_count": result["contestable_count"], "contestable_amount": result["contestable_amount"]})

        return result

    def create_or_regenerate_grievance(self, user: Dict[str, Any], claim_id: str) -> Dict[str, Any]:
        detail = self.get_claim_detail(user, claim_id)
        if not detail["settlement_verification"]:
            raise ServiceError("Please verify an insurer settlement statement before preparing a grievance draft.", 400)

        draft = generate_grievance_draft(detail["claim"], detail["settlement_verification"], detail["documents"])
        now = database.utc_now()
        user_id = user.get("sub") or user.get("id")
        next_version = (detail["grievances"][0]["version"] + 1) if detail["grievances"] else 1
        grv_id = f"grv_{uuid.uuid4().hex[:10]}"

        with database.db_session(self.db_path) as conn:
            self._require_claim_access(conn, user, claim_id)
            conn.execute(
                "INSERT INTO grievances (id, claim_id, version, status, recipient, subject, letter_body, disputed_amount, contested_items_json, evidence_checklist_json, next_steps_json, created_by, created_at, updated_at) VALUES (?, ?, ?, 'DRAFT', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (grv_id, claim_id, next_version, draft["recipient"], draft["subject"], draft["letter_body"], draft["disputed_amount"], database.dumps(draft["contested_items"]), database.dumps(draft["evidence_checklist"]), database.dumps(draft["next_steps"]), user_id, now, now),
            )
            conn.execute("UPDATE claims SET status = 'GRIEVANCE_DRAFTED', updated_at = ? WHERE id = ?", (now, claim_id))
            self._add_event(conn, claim_id, "GRIEVANCE_DRAFTED", user_id, user.get("role"), f"Grievance draft v{next_version} prepared", f"Generated evidence-backed reassessment draft for disputed amount {config.CURRENCY_SYMBOL}{draft['disputed_amount']:,.2f}.")

        security.record_audit_log("GRIEVANCE_CREATE", "grievance", grv_id, user_id, user.get("role"), f"Claim {claim_id}", self.db_path)
        return self.get_grievance(user, claim_id, grv_id)

    def get_grievance(self, user: Dict[str, Any], claim_id: str, grievance_id: str) -> Dict[str, Any]:
        with database.db_session(self.db_path) as conn:
            self._require_claim_access(conn, user, claim_id)
            row = database.row_to_dict(conn.execute("SELECT * FROM grievances WHERE id = ? AND claim_id = ?", (grievance_id, claim_id)).fetchone())
            if not row:
                raise ServiceError("Grievance draft not found.", 404)
            row["contested_items"] = database.loads(row.pop("contested_items_json", None), [])
            row["evidence_checklist"] = database.loads(row.pop("evidence_checklist_json", None), [])
            row["next_steps"] = database.loads(row.pop("next_steps_json", None), [])
            return row

    def update_grievance(self, user: Dict[str, Any], claim_id: str, grievance_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        now = database.utc_now()
        user_id = user.get("sub") or user.get("id")
        with database.db_session(self.db_path) as conn:
            self._require_claim_access(conn, user, claim_id)
            row = database.row_to_dict(conn.execute("SELECT * FROM grievances WHERE id = ? AND claim_id = ?", (grievance_id, claim_id)).fetchone())
            if not row:
                raise ServiceError("Grievance draft not found.", 404)
            recipient = updates.get("recipient") or row["recipient"]
            subject = updates.get("subject") or row["subject"]
            body = updates.get("letter_body") or row["letter_body"]
            status = updates.get("status") or row["status"]
            conn.execute("UPDATE grievances SET recipient = ?, subject = ?, letter_body = ?, status = ?, updated_at = ? WHERE id = ?", (recipient, subject, body, status, now, grievance_id))
            if status == "SUBMITTED":
                conn.execute("UPDATE claims SET status = 'GRIEVANCE_SUBMITTED', updated_at = ? WHERE id = ?", (now, claim_id))
            self._add_event(conn, claim_id, "GRIEVANCE_UPDATED", user_id, user.get("role"), f"Grievance updated ({status})", f"Updated grievance draft v{row['version']} — Subject: {subject[:120]}")
        return self.get_grievance(user, claim_id, grievance_id)

    def log_communication(self, user: Dict[str, Any], claim_id: str, title: str, details: str, event_type: str = "INSURER_CORRESPONDENCE") -> Dict[str, Any]:
        user_id = user.get("sub") or user.get("id")
        with database.db_session(self.db_path) as conn:
            self._require_claim_access(conn, user, claim_id)
            return self._add_event(conn, claim_id, event_type, user_id, user.get("role"), title.strip(), details.strip())

    def record_reviewer_decision(self, user: Dict[str, Any], claim_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if user.get("role") not in ("reviewer", "admin"):
            raise ServiceError("Forbidden: Only Claims Reviewers can record formal claim review decisions.", 403)
        now = database.utc_now()
        user_id = user.get("sub") or user.get("id")
        dec_id = f"dec_{uuid.uuid4().hex[:10]}"
        decision = payload["decision"]
        status_map = {
            "APPROVED": "REVIEWER_APPROVED", "PARTIALLY_APPROVED": "REVIEWER_PARTIAL_APPROVAL",
            "NEEDS_INFO": "NEEDS_INFO", "REASSESSMENT_RECOMMENDED": "REASSESSMENT_RECOMMENDED",
            "UPHELD_INSURER_DECISION": "CLOSED_UPHELD", "ESCALATED_TO_GRO": "ESCALATED_TO_GRO",
        }
        with database.db_session(self.db_path) as conn:
            self._require_claim_access(conn, user, claim_id)
            conn.execute(
                "INSERT INTO reviewer_decisions (id, claim_id, reviewer_id, decision, recommended_payout, rationale, checked_evidence_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (dec_id, claim_id, user_id, decision, payload.get("recommended_payout"), payload["rationale"].strip(), database.dumps(payload.get("checked_evidence") or []), now),
            )
            conn.execute("UPDATE claims SET status = ?, updated_at = ? WHERE id = ?", (status_map.get(decision, "REVIEWED"), now, claim_id))
            self._add_event(conn, claim_id, "REVIEWER_DECISION", user_id, user.get("role"), f"Reviewer decision: {decision.replace('_', ' ').title()}", payload["rationale"].strip(), {"decision_id": dec_id, "recommended_payout": payload.get("recommended_payout")})
        security.record_audit_log("REVIEWER_DECISION", "claim", claim_id, user_id, user.get("role"), decision, self.db_path)
        return self.get_claim_detail(user, claim_id)

    def get_audit_logs(self, user: Dict[str, Any], limit: int = 50) -> List[Dict[str, Any]]:
        if user.get("role") not in ("reviewer", "admin"):
            raise ServiceError("Forbidden: Audit logs are restricted to Claims Reviewers.", 403)
        with database.db_session(self.db_path) as conn:
            return database.rows_to_list(conn.execute("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall())

    @staticmethod
    def _add_event(conn, claim_id: str, event_type: str, actor_id: Optional[str], actor_role: Optional[str], title: str, details: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ev_id = f"evt_{uuid.uuid4().hex[:10]}"
        now = database.utc_now()
        conn.execute(
            "INSERT INTO claim_events (id, claim_id, event_type, actor_id, actor_role, title, details, metadata_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ev_id, claim_id, event_type, actor_id, actor_role, title, details, database.dumps(metadata or {}), now),
        )
        return {"id": ev_id, "claim_id": claim_id, "event_type": event_type, "actor_id": actor_id, "actor_role": actor_role, "title": title, "details": details, "metadata": metadata or {}, "created_at": now}
