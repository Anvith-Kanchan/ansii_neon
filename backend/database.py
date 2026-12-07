"""Persistent SQLite storage layer with normalized 12-table schema and safe transactions."""
from __future__ import annotations
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from backend import config


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('policyholder', 'reviewer', 'admin')),
    password_hash TEXT NOT NULL,
    phone_masked TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    claim_number TEXT UNIQUE NOT NULL,
    policyholder_id TEXT NOT NULL REFERENCES users(id),
    patient_name TEXT NOT NULL,
    insurer_name TEXT NOT NULL,
    policy_number TEXT NOT NULL,
    hospital_name TEXT NOT NULL,
    diagnosis TEXT,
    admission_date TEXT,
    discharge_date TEXT,
    policy_inception_date TEXT,
    status TEXT NOT NULL DEFAULT 'DRAFT',
    total_billed REAL NOT NULL DEFAULT 0.0,
    estimated_insurer_payout REAL,
    estimated_customer_liability REAL,
    actual_insurer_payout REAL,
    discrepancy_amount REAL,
    discrepancy_count INTEGER NOT NULL DEFAULT 0,
    ai_mode TEXT NOT NULL DEFAULT 'deterministic',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    doc_type TEXT NOT NULL CHECK(doc_type IN (
        'policy', 'hospital_bill', 'discharge_summary', 'pre_auth',
        'claim_form', 'settlement_statement', 'deduction_letter', 'supporting_evidence'
    )),
    filename TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    content_type TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 1,
    extraction_status TEXT NOT NULL DEFAULT 'PENDING',
    extraction_confidence REAL NOT NULL DEFAULT 0.0,
    ocr_required INTEGER NOT NULL DEFAULT 0,
    raw_text_redacted TEXT,
    extracted_json TEXT,
    warnings_json TEXT,
    uploaded_by TEXT NOT NULL REFERENCES users(id),
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_clauses (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    clause_code TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    verbatim_excerpt TEXT NOT NULL,
    page_number INTEGER NOT NULL DEFAULT 1,
    structured_value_json TEXT NOT NULL,
    confidence TEXT NOT NULL DEFAULT 'CONFIRMED'
);

CREATE TABLE IF NOT EXISTS bill_items (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL,
    service_date TEXT,
    category TEXT NOT NULL,
    description TEXT NOT NULL,
    quantity REAL NOT NULL DEFAULT 1.0,
    unit_price REAL NOT NULL DEFAULT 0.0,
    billed_amount REAL NOT NULL,
    page_number INTEGER NOT NULL DEFAULT 1,
    raw_line TEXT
);

CREATE TABLE IF NOT EXISTS coverage_analyses (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    analysis_json TEXT NOT NULL,
    confirmed_count INTEGER NOT NULL DEFAULT 0,
    assumption_count INTEGER NOT NULL DEFAULT 0,
    human_review_count INTEGER NOT NULL DEFAULT 0,
    missing_docs_json TEXT NOT NULL DEFAULT '[]',
    ai_status TEXT NOT NULL DEFAULT 'deterministic',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claim_estimations (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    total_billed REAL NOT NULL,
    admissible_amount REAL NOT NULL,
    total_deductions REAL NOT NULL,
    estimated_insurer_payout REAL NOT NULL,
    estimated_customer_liability REAL NOT NULL,
    calculation_steps_json TEXT NOT NULL,
    reproducibility_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settlement_verifications (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    settlement_document_id TEXT REFERENCES documents(id),
    estimated_payout REAL NOT NULL,
    actual_payout REAL NOT NULL,
    variance_amount REAL NOT NULL,
    contestable_amount REAL NOT NULL DEFAULT 0.0,
    discrepancies_json TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS grievances (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'DRAFT',
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    letter_body TEXT NOT NULL,
    disputed_amount REAL NOT NULL DEFAULT 0.0,
    contested_items_json TEXT NOT NULL DEFAULT '[]',
    evidence_checklist_json TEXT NOT NULL DEFAULT '[]',
    next_steps_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS claim_events (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    actor_id TEXT REFERENCES users(id),
    actor_role TEXT,
    title TEXT NOT NULL,
    details TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviewer_decisions (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    reviewer_id TEXT NOT NULL REFERENCES users(id),
    decision TEXT NOT NULL CHECK(decision IN (
        'APPROVED', 'PARTIALLY_APPROVED', 'NEEDS_INFO',
        'REASSESSMENT_RECOMMENDED', 'UPHELD_INSURER_DECISION', 'ESCALATED_TO_GRO'
    )),
    recommended_payout REAL,
    rationale TEXT NOT NULL,
    checked_evidence_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    actor_id TEXT,
    actor_role TEXT,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT,
    details_redacted TEXT,
    created_at TEXT NOT NULL
);
"""


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session(db_path: Optional[Path] = None):
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Path] = None) -> None:
    with db_session(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    return dict(row)


def rows_to_list(rows: Iterable[sqlite3.Row]) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def loads(raw: Optional[str], default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default
