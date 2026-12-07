"""Authentication, RBAC authorization, PII redaction, and audit logging."""
from __future__ import annotations
import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from typing import Any, Dict, Optional

from backend import config, database


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt_hex = salt or os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return f"pbkdf2_sha256$120000${salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iterations_s, salt_hex, hash_hex = stored_hash.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations_s)
        )
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(user: Dict[str, Any], expires_in: int = config.JWT_EXPIRY_SECONDS) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    now = int(time.time())
    payload = {
        "sub": user["id"],
        "email": user["email"],
        "role": user["role"],
        "name": user["full_name"],
        "iat": now,
        "exp": now + expires_in,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(config.JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        h_b64, p_b64, s_b64 = parts
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(config.JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(s_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


AADHAAR_RE = re.compile(r"\b(\d{4})[\s-]?(\d{4})[\s-]?(\d{4})\b")
PAN_RE = re.compile(r"\b([A-Z]{5})(\d{4})([A-Z])\b")
PHONE_RE = re.compile(r"(?<!\d)(\+?91[\s-]?)?([6-9]\d{2})(\d{5})(\d{2})(?!\d)")
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]{2})[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def redact_pii(text: str) -> str:
    """Mask sensitive personal identifiers (Aadhaar, PAN, phone, email) for safe storage/logs."""
    if not text:
        return ""
    out = AADHAAR_RE.sub(r"XXXX-XXXX-\3", text)
    out = PAN_RE.sub(r"XXXXX\2X", out)
    out = PHONE_RE.sub(r"\1XXX-XXXXX\4", out)
    out = EMAIL_RE.sub(r"\1***\2", out)
    return out


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def can_access_claim(user: Dict[str, Any], claim: Dict[str, Any]) -> bool:
    role = user.get("role")
    if role in ("reviewer", "admin"):
        return True
    return claim.get("policyholder_id") == user.get("sub") or claim.get("policyholder_id") == user.get("id")


def record_audit_log(
    action: str,
    resource_type: str,
    resource_id: Optional[str] = None,
    actor_id: Optional[str] = None,
    actor_role: Optional[str] = None,
    details: str = "",
    db_path=None,
) -> None:
    with database.db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (id, actor_id, actor_role, action, resource_type, resource_id, details_redacted, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"aud_{uuid.uuid4().hex[:12]}",
                actor_id,
                actor_role,
                action,
                resource_type,
                resource_id,
                redact_pii(details)[:1000],
                database.utc_now(),
            ),
        )
