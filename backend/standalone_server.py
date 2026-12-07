"""Zero-dependency HTTP server mirroring all FastAPI routes for instant local demo & live testing."""
from __future__ import annotations
import email.parser
import json
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from backend import config, database, security
from backend.seed_data import DEMO_CREDENTIALS, seed_demo_data
from backend.services.workflow_service import ClaimWorkflowService, ServiceError


def _parse_multipart(content_type: str, body: bytes) -> Tuple[Dict[str, str], Dict[str, Tuple[str, str, bytes]]]:
    fields: Dict[str, str] = {}
    files: Dict[str, Tuple[str, str, bytes]] = {}
    raw_msg = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    msg = email.parser.BytesParser().parsebytes(raw_msg)
    if msg.is_multipart():
        for part in msg.get_payload():
            cd = part.get("Content-Disposition", "")
            name_m = re.search(r'name="([^"]+)"', cd)
            if not name_m:
                continue
            name = name_m.group(1)
            fn_m = re.search(r'filename="([^"]*)"', cd)
            payload = part.get_payload(decode=True) or b""
            if fn_m:
                files[name] = (fn_m.group(1) or "upload.bin", part.get_content_type() or "application/octet-stream", payload)
            else:
                fields[name] = payload.decode("utf-8", errors="replace")
    return fields, files


def create_server(host: str = "127.0.0.1", port: int = 8000, db_path: Optional[Path] = None, auto_seed: bool = True) -> ThreadingHTTPServer:
    path = db_path or config.DB_PATH
    database.init_db(path)
    if auto_seed:
        seed_demo_data(path, force=False)
    svc = ClaimWorkflowService(db_path=path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, status: int, data: Any):
            raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, file_path: Path, media_type: Optional[str] = None):
            if not file_path.exists() or not file_path.is_file():
                return self._send_json(404, {"detail": "File not found"})
            data = file_path.read_bytes()
            ctype = media_type or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length", "0") or "0")
            return self.rfile.read(length) if length > 0 else b""

        def _read_json(self) -> Dict[str, Any]:
            raw = self._read_body()
            if not raw:
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except Exception:
                raise ServiceError("Invalid JSON request body.", 400)

        def _auth_user(self) -> Dict[str, Any]:
            auth = self.headers.get("Authorization", "")
            if not auth.lower().startswith("bearer "):
                raise ServiceError("Missing or invalid Bearer authentication token.", 401)
            payload = security.decode_access_token(auth.split(" ", 1)[1].strip())
            if not payload:
                raise ServiceError("Authentication token is invalid or expired.", 401)
            return payload

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.end_headers()

        def do_GET(self): self._dispatch("GET")
        def do_POST(self): self._dispatch("POST")
        def do_PUT(self): self._dispatch("PUT")

        def _dispatch(self, method: str):
            parsed = urlparse(self.path)
            p = parsed.path
            qs = parse_qs(parsed.query)
            try:
                if method == "GET" and p == "/":
                    return self._send_file(config.FRONTEND_DIR / "index.html", "text/html; charset=utf-8")
                if method == "GET" and (p.startswith("/css/") or p.startswith("/js/")):
                    return self._send_file(config.FRONTEND_DIR / p.lstrip("/"))
                if method == "GET" and p == "/api/health":
                    return self._send_json(200, {
                        "status": "ok", "service": "ClaimLens", "ai_provider": config.LLM_PROVIDER,
                        "ai_enabled": svc.llm_adapter.is_enabled(), "fallback_ready": True,
                        "demo_accounts": [
                            {"label": "Policyholder (Ananya Sharma)", "email": DEMO_CREDENTIALS["policyholder"]["email"], "password": DEMO_CREDENTIALS["policyholder"]["password"], "role": "policyholder"},
                            {"label": "Policyholder (Rajesh Verma)", "email": DEMO_CREDENTIALS["policyholder_2"]["email"], "password": DEMO_CREDENTIALS["policyholder_2"]["password"], "role": "policyholder"},
                            {"label": "Claims Reviewer (Priya Menon)", "email": DEMO_CREDENTIALS["reviewer"]["email"], "password": DEMO_CREDENTIALS["reviewer"]["password"], "role": "reviewer"},
                        ],
                    })
                if method == "GET" and p == "/api/sample-pdfs":
                    return self._send_json(200, {"files": sorted(f.name for f in config.SAMPLE_PDF_DIR.glob("*.pdf"))})
                if method == "GET" and p.startswith("/api/sample-pdfs/"):
                    fname = p.split("/api/sample-pdfs/", 1)[1].replace("/", "").replace("..", "")
                    return self._send_file(config.SAMPLE_PDF_DIR / fname, "application/pdf")
                if method == "POST" and p == "/api/auth/register":
                    body = self._read_json()
                    return self._send_json(200, svc.register_user(body["email"], body["full_name"], body["password"], body.get("role", "policyholder")))
                if method == "POST" and p == "/api/auth/login":
                    body = self._read_json()
                    return self._send_json(200, svc.authenticate_user(body["email"], body["password"]))
                if method == "GET" and p == "/api/auth/me":
                    return self._send_json(200, {"user": self._auth_user()})

                user = self._auth_user()
                if method == "GET" and p == "/api/dashboard":
                    return self._send_json(200, svc.get_dashboard_summary(user))
                if method == "GET" and p == "/api/claims":
                    return self._send_json(200, {"claims": svc.list_claims(user, status_filter=qs.get("status", [None])[0])})
                if method == "POST" and p == "/api/claims":
                    body = self._read_json()
                    for req_f in ("patient_name", "insurer_name", "policy_number", "hospital_name"):
                        if not body.get(req_f):
                            raise ServiceError(f"Missing required field: {req_f}", 422)
                    return self._send_json(201, svc.create_claim(user, body))
                if method == "GET" and p == "/api/audit-logs":
                    return self._send_json(200, {"audit_logs": svc.get_audit_logs(user, limit=int(qs.get("limit", ["50"])[0]))})

                m = re.match(r"^/api/claims/([^/]+)$", p)
                if m and method == "GET":
                    return self._send_json(200, svc.get_claim_detail(user, m.group(1)))
                m = re.match(r"^/api/claims/([^/]+)/documents$", p)
                if m and method == "POST":
                    fields, files = _parse_multipart(self.headers.get("Content-Type", ""), self._read_body())
                    if "file" not in files or "doc_type" not in fields:
                        raise ServiceError("Multipart upload requires 'doc_type' and 'file' fields.", 422)
                    fname, fctype, fbytes = files["file"]
                    return self._send_json(201, svc.upload_and_extract_document(user, m.group(1), fields["doc_type"], fname, fbytes, fctype))
                m = re.match(r"^/api/claims/([^/]+)/analyze$", p)
                if m and method == "POST":
                    return self._send_json(200, svc.run_analysis_and_estimation(user, m.group(1)))
                m = re.match(r"^/api/claims/([^/]+)/verify-settlement$", p)
                if m and method == "POST":
                    return self._send_json(200, svc.run_settlement_verification(user, m.group(1), qs.get("settlement_document_id", [None])[0]))
                m = re.match(r"^/api/claims/([^/]+)/grievances$", p)
                if m and method == "POST":
                    return self._send_json(201, svc.create_or_regenerate_grievance(user, m.group(1)))
                m = re.match(r"^/api/claims/([^/]+)/grievances/([^/]+)$", p)
                if m and method == "PUT":
                    return self._send_json(200, svc.update_grievance(user, m.group(1), m.group(2), self._read_json()))
                m = re.match(r"^/api/claims/([^/]+)/communications$", p)
                if m and method == "POST":
                    body = self._read_json()
                    return self._send_json(201, svc.log_communication(user, m.group(1), body["title"], body["details"], body.get("event_type", "INSURER_CORRESPONDENCE")))
                m = re.match(r"^/api/claims/([^/]+)/reviewer-decision$", p)
                if m and method == "POST":
                    return self._send_json(201, svc.record_reviewer_decision(user, m.group(1), self._read_json()))

                return self._send_json(404, {"detail": f"Route not found: {method} {p}"})
            except ServiceError as exc:
                return self._send_json(exc.status_code, {"detail": exc.message})
            except KeyError as exc:
                return self._send_json(422, {"detail": f"Missing field: {exc}"})
            except Exception as exc:
                return self._send_json(500, {"detail": f"Internal server error: {exc}"})

    return ThreadingHTTPServer((host, port), Handler)
