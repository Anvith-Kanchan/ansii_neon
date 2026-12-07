"""Pydantic v2 request and response validation schemas."""
from __future__ import annotations
from typing import List, Optional
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=4)


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3)
    full_name: str = Field(..., min_length=2)
    password: str = Field(..., min_length=6)
    role: str = Field(default="policyholder", pattern="^(policyholder|reviewer)$")


class ClaimCreateRequest(BaseModel):
    patient_name: str = Field(..., min_length=2, max_length=120)
    insurer_name: str = Field(..., min_length=2, max_length=120)
    policy_number: str = Field(..., min_length=3, max_length=80)
    hospital_name: str = Field(..., min_length=2, max_length=150)
    diagnosis: Optional[str] = Field(default="", max_length=250)
    admission_date: Optional[str] = None
    discharge_date: Optional[str] = None
    policy_inception_date: Optional[str] = None


class GrievanceUpdateRequest(BaseModel):
    recipient: Optional[str] = None
    subject: Optional[str] = None
    letter_body: Optional[str] = None
    status: Optional[str] = Field(default=None, pattern="^(DRAFT|READY_TO_SUBMIT|SUBMITTED|RESOLVED)$")


class ReviewerDecisionRequest(BaseModel):
    decision: str = Field(
        ...,
        pattern="^(APPROVED|PARTIALLY_APPROVED|NEEDS_INFO|REASSESSMENT_RECOMMENDED|UPHELD_INSURER_DECISION|ESCALATED_TO_GRO)$",
    )
    recommended_payout: Optional[float] = Field(default=None, ge=0)
    rationale: str = Field(..., min_length=10, max_length=4000)
    checked_evidence: List[str] = Field(default_factory=list)


class CommunicationLogRequest(BaseModel):
    title: str = Field(..., min_length=3, max_length=160)
    details: str = Field(..., min_length=5, max_length=3000)
    event_type: str = Field(default="INSURER_CORRESPONDENCE")
