"""Comprehensive automated test suite for ClaimLens platform (20 tests across all modules & live HTTP API)."""
from __future__ import annotations
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from backend import config, database, security
from backend.seed_data import DEMO_CREDENTIALS, seed_demo_data
from backend.services.document_intelligence import extract_document
from backend.services.estimation_engine import estimate_claim_settlement
from backend.services.llm_adapter import LLMAdapter
from backend.services.workflow_service import ClaimWorkflowService, ServiceError
from backend.standalone_server import create_server
from sample_data.generate_sample_pdfs import generate_all_sample_pdfs


class ClaimLensUnitAndWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls.tmp.name)
        cls.pdf_dir = cls.tmp_path / "pdfs"
        generate_all_sample_pdfs(cls.pdf_dir)
        cls.db_path = cls.tmp_path / "test_claimlens.db"
        database.init_db(cls.db_path)
        cls.svc = ClaimWorkflowService(db_path=cls.db_path)
        cls.u1 = cls.svc.register_user("alice@example.com", "Alice Test", "StrongPass1!", "policyholder")["user"]
        cls.u2 = cls.svc.register_user("bob@example.com", "Bob Other", "StrongPass1!", "policyholder")["user"]
        cls.rev = cls.svc.register_user("rev@claimlens.io", "Reviewer One", "StrongPass1!", "reviewer")["user"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_01_password_hashing_and_jwt_tokens(self):
        h = security.hash_password("MySecret99!")
        self.assertTrue(security.verify_password("MySecret99!", h))
        self.assertFalse(security.verify_password("WrongPass", h))
        tok = security.create_access_token(self.u1, expires_in=300)
        decoded = security.decode_access_token(tok)
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded["sub"], self.u1["id"])
        self.assertEqual(decoded["role"], "policyholder")
        self.assertIsNone(security.decode_access_token(tok + "tampered"))

    def test_02_pii_redaction_masks_aadhaar_pan_phone_email(self):
        raw = "Patient PAN ABCDE1234F, Aadhaar 2345 6789 4321, Phone +91-9845012345, Email ananya.sharma@example.com"
        red = security.redact_pii(raw)
        self.assertNotIn("ABCDE1234F", red)
        self.assertNotIn("2345 6789 4321", red)
        self.assertNotIn("9845012345", red)
        self.assertNotIn("ananya.sharma@example.com", red)
        self.assertIn("XXXX-XXXX-4321", red)

    def test_03_llm_adapter_graceful_fallback_on_network_failure(self):
        adapter = LLMAdapter(provider="openai", api_key="fake-key", timeout=0.01)
        def broken_call(sys_p, usr_p):
            raise TimeoutError("Simulated API outage")
        adapter._call_openai = broken_call  # type: ignore
        res = adapter.classify_ambiguous_bill_items(
            [{"id": "b1", "description": "Special Uncoded Hospital Fee"}],
            ["SURGERY", "PHARMACY", "OTHER"],
            "raw text",
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["mode"], "fallback_deterministic")
        self.assertIn("safely fell back", res["warning"])
        self.assertTrue(LLMAdapter.verify_excerpt_grounding("Room Rent Limit", "Clause 3.1: Room Rent Limit is 1%"))
        self.assertFalse(LLMAdapter.verify_excerpt_grounding("Invented Clause", "Clause 3.1: Room Rent Limit is 1%"))

    def test_04_case1_end_to_end_exact_decimal_math_and_discrepancies(self):
        claim = self.svc.create_claim(self.u1, {
            "patient_name": "Ananya Sharma",
            "insurer_name": "Aegis General Insurance",
            "policy_number": "HSG-2023-884120",
            "hospital_name": "Apollo Multispecialty Hospital",
            "diagnosis": "Acute Appendicitis",
            "admission_date": "2026-08-10",
            "discharge_date": "2026-08-14",
            "policy_inception_date": "2023-04-01",
        })["claim"]

        for dt, fn in [
            ("policy", "case1_policy_healthshield_gold.pdf"),
            ("hospital_bill", "case1_hospital_bill_apollo.pdf"),
            ("discharge_summary", "case1_discharge_summary.pdf"),
            ("settlement_statement", "case1_settlement_statement.pdf"),
        ]:
            self.svc.upload_and_extract_document(self.u1, claim["id"], dt, fn, (self.pdf_dir / fn).read_bytes())

        detail = self.svc.get_claim_detail(self.u1, claim["id"])
        est = detail["estimation"]
        self.assertEqual(est["total_billed"], 196500.0)
        # Exclusions: 1500 + 5000 = 6500
        # Room excess: 32000 - (4 * 5000) = 12000
        # Proportionate ratio: (8000 - 5000)/8000 = 37.5% on Surgery(60000+24000) + Doctor(12000) = 96000 * 0.375 = 36000
        # Pharmacy (28000), Diagnostics (16000) EXEMPT; Surgical Consumables (18000) COVERED by rider
        # Estimated insurer payout: 196500 - 6500 - 12000 - 36000 = 142000.00
        self.assertEqual(est["estimated_insurer_payout"], 142000.0)
        self.assertEqual(est["estimated_customer_liability"], 54500.0)

        # Determinism check
        est2 = estimate_claim_settlement(detail["bill_items"], detail["coverage_analysis"])
        self.assertEqual(est["reproducibility_hash"], est2["reproducibility_hash"])

        ver = detail["settlement_verification"]
        self.assertEqual(ver["actual_payout"], 91500.0)
        self.assertEqual(ver["variance_amount"], 50500.0)
        # Contestable: 10500 (pharmacy prop) + 6000 (diag prop) + 18000 (consumables rider) + 16000 (vague R&C) = 50500
        self.assertEqual(ver["contestable_amount"], 50500.0)
        contestable = [d for d in ver["discrepancies"] if d["is_contestable"]]
        self.assertEqual(len(contestable), 4)

        grv = self.svc.create_or_regenerate_grievance(self.u1, claim["id"])
        self.assertEqual(grv["disputed_amount"], 50500.0)
        self.assertIn("Clause 3.2", grv["letter_body"])
        self.assertIn("Clause 5.1", grv["letter_body"])
        self.assertEqual(len(grv["next_steps"]), 4)

        updated = self.svc.update_grievance(self.u1, claim["id"], grv["id"], {"status": "SUBMITTED"})
        self.assertEqual(updated["status"], "SUBMITTED")

    def test_05_case2_cataract_sublimit_copay_and_missing_docs(self):
        claim = self.svc.create_claim(self.u2, {
            "patient_name": "Rajesh Verma",
            "insurer_name": "NovaHealth Assurance",
            "policy_number": "NHA-2024-550912",
            "hospital_name": "Sankara Vision Eye Centre",
            "diagnosis": "Senile Cataract (Right Eye)",
            "admission_date": "2026-09-12",
            "discharge_date": "2026-09-12",
            "policy_inception_date": "2024-06-01",
        })["claim"]

        for dt, fn in [
            ("policy", "case2_policy_silvercare.pdf"),
            ("hospital_bill", "case2_hospital_bill_cataract.pdf"),
            ("deduction_letter", "case2_deduction_letter.pdf"),
        ]:
            self.svc.upload_and_extract_document(self.u2, claim["id"], dt, fn, (self.pdf_dir / fn).read_bytes())

        detail = self.svc.get_claim_detail(self.u2, claim["id"])
        # Billed 52000 -> -1000 admin = 51000 -> Cataract sublimit cap 40000 -> 10% copay = 4000 -> Est payout 36000
        self.assertEqual(detail["estimation"]["estimated_insurer_payout"], 36000.0)
        missing_types = {m["doc_type"] for m in detail["coverage_analysis"]["missing_documents"]}
        self.assertIn("discharge_summary", missing_types)
        self.assertIn("supporting_evidence", missing_types)
        assessments = {d["assessment"] for d in detail["settlement_verification"]["discrepancies"]}
        self.assertIn("POTENTIALLY_CONTESTABLE", assessments)
        self.assertIn("REQUIRES_DOCUMENTATION", assessments)

    def test_06_case3_aligned_settlement_zero_variance(self):
        claim = self.svc.create_claim(self.u1, {
            "patient_name": "Meera Nair",
            "insurer_name": "Veritas Health Insurance",
            "policy_number": "VHI-2025-119044",
            "hospital_name": "Manipal City Hospital",
            "diagnosis": "Acute Dengue Fever",
            "admission_date": "2026-10-02",
            "discharge_date": "2026-10-05",
            "policy_inception_date": "2025-01-15",
        })["claim"]

        for dt, fn in [
            ("policy", "case3_policy_basic_care.pdf"),
            ("hospital_bill", "case3_hospital_bill_dengue.pdf"),
            ("settlement_statement", "case3_settlement_statement.pdf"),
        ]:
            self.svc.upload_and_extract_document(self.u1, claim["id"], dt, fn, (self.pdf_dir / fn).read_bytes())

        detail = self.svc.get_claim_detail(self.u1, claim["id"])
        # Billed 43500 - 2500 toiletries - 1000 admin = 40000 - 5000 deductible = 35000
        self.assertEqual(detail["estimation"]["estimated_insurer_payout"], 35000.0)
        self.assertEqual(detail["settlement_verification"]["variance_amount"], 0.0)
        self.assertEqual(detail["settlement_verification"]["contestable_amount"], 0.0)
        self.assertEqual(detail["claim"]["status"], "SETTLEMENT_VERIFIED")

    def test_07_rbac_isolation_and_reviewer_decision(self):
        u1_claims = self.svc.list_claims(self.u1)
        target_id = u1_claims[0]["id"]
        with self.assertRaises(ServiceError) as ctx:
            self.svc.get_claim_detail(self.u2, target_id)
        self.assertEqual(ctx.exception.status_code, 403)

        with self.assertRaises(ServiceError) as ctx2:
            self.svc.record_reviewer_decision(self.u1, target_id, {"decision": "APPROVED", "rationale": "Policyholder cannot self-approve"})
        self.assertEqual(ctx2.exception.status_code, 403)

        res = self.svc.record_reviewer_decision(self.rev, target_id, {
            "decision": "REASSESSMENT_RECOMMENDED",
            "recommended_payout": 142000.0,
            "rationale": "Verified Clause 3.2 exemption and Clause 5.1 surgical consumables rider; insurer should reassess INR 50,500.",
            "checked_evidence": ["case1_policy_healthshield_gold.pdf"],
        })
        self.assertEqual(len(res["reviewer_decisions"]), 1)
        self.assertEqual(res["claim"]["status"], "REASSESSMENT_RECOMMENDED")

        logs = self.svc.get_audit_logs(self.rev)
        self.assertGreater(len(logs), 0)
        with self.assertRaises(ServiceError):
            self.svc.get_audit_logs(self.u1)

    def test_08_corrupted_or_unreadable_file_graceful_handling(self):
        out = extract_document("policy", "scanned_blurry.pdf", b"not-a-real-pdf-binary", "doc_bad")
        self.assertTrue(out["ocr_required"])
        self.assertLess(out["confidence"], 0.5)
        self.assertGreater(len(out["warnings"]), 0)


class ClaimLensLiveHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "http_test.db"
        cls.server = create_server(host="127.0.0.1", port=0, db_path=cls.db_path, auto_seed=True)
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def _req(self, method: str, path: str, body=None, token=None):
        headers = {}
        data = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw.startswith(("{", "[")) else raw
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_09_health_and_frontend_serving(self):
        st, data = self._req("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(len(data["demo_accounts"]), 3)
        st_html, html = self._req("GET", "/")
        self.assertEqual(st_html, 200)
        self.assertIn("ClaimLens", html)

    def test_10_live_auth_dashboard_rbac_and_claim_lifecycle(self):
        st, _ = self._req("GET", "/api/dashboard")
        self.assertEqual(st, 401)

        st, login = self._req("POST", "/api/auth/login", {
            "email": DEMO_CREDENTIALS["policyholder"]["email"],
            "password": DEMO_CREDENTIALS["policyholder"]["password"],
        })
        self.assertEqual(st, 200)
        ph_tok = login["access_token"]

        st, dash = self._req("GET", "/api/dashboard", token=ph_tok)
        self.assertEqual(st, 200)
        self.assertEqual(dash["total_claims"], 2)

        st_aud, _ = self._req("GET", "/api/audit-logs", token=ph_tok)
        self.assertEqual(st_aud, 403)

        st, rev_login = self._req("POST", "/api/auth/login", {
            "email": DEMO_CREDENTIALS["reviewer"]["email"],
            "password": DEMO_CREDENTIALS["reviewer"]["password"],
        })
        self.assertEqual(st, 200)
        rev_tok = rev_login["access_token"]

        st, rev_dash = self._req("GET", "/api/dashboard", token=rev_tok)
        self.assertEqual(st, 200)
        self.assertEqual(rev_dash["total_claims"], 3)

        st, created = self._req("POST", "/api/claims", {
            "patient_name": "Live HTTP Patient",
            "insurer_name": "Test Insurer",
            "policy_number": "POL-LIVE-100",
            "hospital_name": "City Care Hospital",
        }, token=ph_tok)
        self.assertEqual(st, 201)
        cid = created["claim"]["id"]

        st, comm = self._req("POST", f"/api/claims/{cid}/communications", {
            "title": "Called Insurer Helpdesk",
            "details": "Requested itemized breakdown reference #TK-8821",
        }, token=ph_tok)
        self.assertEqual(st, 201)
        self.assertEqual(comm["title"], "Called Insurer Helpdesk")

        st, logs = self._req("GET", "/api/audit-logs", token=rev_tok)
        self.assertEqual(st, 200)
        self.assertGreater(len(logs["audit_logs"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
