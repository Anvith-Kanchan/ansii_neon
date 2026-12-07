"""Application configuration loaded from environment variables with safe defaults."""
from __future__ import annotations
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("CLAIMLENS_DATA_DIR", str(BASE_DIR / "data")))
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = Path(os.getenv("CLAIMLENS_DB_PATH", str(DATA_DIR / "claimlens.db")))
SAMPLE_PDF_DIR = BASE_DIR / "sample_data" / "pdfs"
FRONTEND_DIR = BASE_DIR / "frontend"

JWT_SECRET = os.getenv("CLAIMLENS_JWT_SECRET", "claimlens-dev-secret-change-in-production-9f8a7b6c")
JWT_EXPIRY_SECONDS = int(os.getenv("CLAIMLENS_JWT_EXPIRY", "86400"))
MAX_UPLOAD_BYTES = int(os.getenv("CLAIMLENS_MAX_UPLOAD_BYTES", str(15 * 1024 * 1024)))

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "none").strip().lower()  # none | openai | gemini
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "12.0"))

DEFAULT_CURRENCY = os.getenv("CLAIMLENS_CURRENCY", "INR")
CURRENCY_SYMBOL = "₹" if DEFAULT_CURRENCY == "INR" else "$"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
