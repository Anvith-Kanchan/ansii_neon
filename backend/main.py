"""FastAPI production web application for ClaimLens Health Insurance Claim Intelligence Platform."""
from __future__ import annotations
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import config, database, schemas, security
from backend.seed_data import DEMO_CREDENTIALS, seed_demo_data
from backend.services.workflow_service import ClaimWorkflowService, ServiceError

app = FastAPI(
    title="ClaimLens — Health Insurance Claim Intelligence & Resolution Platform",
    description="End-to-end health insurance claim intelligence API with clause-traceable coverage analysis, reproducible Decimal estimation, neutral settlement verification, and IRDAI-aligned grievance drafting.",
    version="1.0.0",
)

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
service = ClaimWorkflowService()


@app.on_event("startup")
def on_startup() -> None:
    database.init_db()
    seed_demo_data(force=False)


@app.exception_handler(ServiceError)
async def service_error_handler(_, exc: ServiceError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


def get_current_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Bearer authentication token.")
    payload = security.decode_access_token(authorization.split(" ", 1)[1].strip())
    if not payload:
        raise HTTPException(status_code=401, detail="Authentication token is invalid or expired.")
    return payload


@app.get("/api/health", tags=["System"])
def health_check():
    return {
        "status": "ok", "service": "ClaimLens", "ai_provider": config.LLM_PROVIDER,
        "ai_enabled": service.llm_adapter.is_enabled(), "fallback_ready": True,
        "demo_accounts": [
            {"label": "Policyholder (Ananya Sharma)", "email": DEMO_CREDENTIALS["policyholder"]["email"], "password": DEMO_CREDENTIALS["policyholder"]["password"], "role": "policyholder"},
            {"label": "Policyholder (Rajesh Verma)", "email": DEMO_CREDENTIALS["policyholder_2"]["email"], "password": DEMO_CREDENTIALS["policyholder_2"]["password"], "role": "policyholder"},
            {"label": "Claims Reviewer (Priya Menon)", "email": DEMO_CREDENTIALS["reviewer"]["email"], "password": DEMO_CREDENTIALS["reviewer"]["password"], "role": "reviewer"},
        ],
    }


@app.post("/api/auth/register", tags=["Auth"])
def register(req: schemas.RegisterRequest):
    return service.register_user(req.email, req.full_name, req.password, req.role)


@app.post("/api/auth/login", tags=["Auth"])
def login(req: schemas.LoginRequest):
    return service.authenticate_user(req.email, req.password)


@app.get("/api/auth/me", tags=["Auth"])
def me(user: Dict[str, Any] = Depends(get_current_user)):
    return {"user": user}


@app.get("/api/dashboard", tags=["Dashboard"])
def dashboard(user: Dict[str, Any] = Depends(get_current_user)):
    return service.get_dashboard_summary(user)


@app.get("/api/claims", tags=["Claims"])
def list_claims(status: Optional[str] = None, user: Dict[str, Any] = Depends(get_current_user)):
    return {"claims": service.list_claims(user, status_filter=status)}


@app.post("/api/claims", status_code=201, tags=["Claims"])
def create_claim(req: schemas.ClaimCreateRequest, user: Dict[str, Any] = Depends(get_current_user)):
    return service.create_claim(user, req.model_dump())


@app.get("/api/claims/{claim_id}", tags=["Claims"])
def get_claim(claim_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    return service.get_claim_detail(user, claim_id)


@app.post("/api/claims/{claim_id}/documents", status_code=201, tags=["Document Intelligence"])
async def upload_document(claim_id: str, doc_type: str = Form(...), file: UploadFile = File(...), user: Dict[str, Any] = Depends(get_current_user)):
    content = await file.read()
    return service.upload_and_extract_document(user, claim_id, doc_type, file.filename or "document.pdf", content, file.content_type or "application/pdf")


@app.post("/api/claims/{claim_id}/analyze", tags=["Coverage & Estimation"])
def analyze_claim(claim_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    return service.run_analysis_and_estimation(user, claim_id)


@app.post("/api/claims/{claim_id}/verify-settlement", tags=["Settlement Verification"])
def verify_settlement(claim_id: str, settlement_document_id: Optional[str] = None, user: Dict[str, Any] = Depends(get_current_user)):
    return service.run_settlement_verification(user, claim_id, settlement_document_id)


@app.post("/api/claims/{claim_id}/grievances", status_code=201, tags=["Grievance & Resolution"])
def create_grievance(claim_id: str, user: Dict[str, Any] = Depends(get_current_user)):
    return service.create_or_regenerate_grievance(user, claim_id)


@app.put("/api/claims/{claim_id}/grievances/{grievance_id}", tags=["Grievance & Resolution"])
def update_grievance(claim_id: str, grievance_id: str, req: schemas.GrievanceUpdateRequest, user: Dict[str, Any] = Depends(get_current_user)):
    return service.update_grievance(user, claim_id, grievance_id, req.model_dump(exclude_none=True))


@app.post("/api/claims/{claim_id}/communications", status_code=201, tags=["Tracking & Communications"])
def add_communication(claim_id: str, req: schemas.CommunicationLogRequest, user: Dict[str, Any] = Depends(get_current_user)):
    return service.log_communication(user, claim_id, req.title, req.details, req.event_type)


@app.post("/api/claims/{claim_id}/reviewer-decision", status_code=201, tags=["Claims Reviewer"])
def submit_reviewer_decision(claim_id: str, req: schemas.ReviewerDecisionRequest, user: Dict[str, Any] = Depends(get_current_user)):
    return service.record_reviewer_decision(user, claim_id, req.model_dump())


@app.get("/api/audit-logs", tags=["Claims Reviewer"])
def list_audit_logs(limit: int = 50, user: Dict[str, Any] = Depends(get_current_user)):
    return {"audit_logs": service.get_audit_logs(user, limit=limit)}


@app.get("/api/sample-pdfs", tags=["Demo Samples"])
def list_sample_pdfs():
    return {"files": sorted(p.name for p in config.SAMPLE_PDF_DIR.glob("*.pdf"))}


@app.get("/api/sample-pdfs/{filename}", tags=["Demo Samples"])
def download_sample_pdf(filename: str):
    safe = config.SAMPLE_PDF_DIR / filename.replace("/", "").replace("..", "")
    if not safe.exists():
        raise HTTPException(status_code=404, detail="Sample PDF not found.")
    return FileResponse(str(safe), media_type="application/pdf", filename=safe.name)


if config.FRONTEND_DIR.exists():
    app.mount("/css", StaticFiles(directory=str(config.FRONTEND_DIR / "css")), name="css")
    app.mount("/js", StaticFiles(directory=str(config.FRONTEND_DIR / "js")), name="js")

    @app.get("/", include_in_schema=False)
    def serve_index():
        return FileResponse(str(config.FRONTEND_DIR / "index.html"))
