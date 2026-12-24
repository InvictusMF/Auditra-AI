"""Pydantic schemas for Batch 2 audits, drafts, submissions, jobs, findings, decisions, and retakes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_serializer, field_validator

from auditra.schemas.admin import AuditEventDto, ChecklistRuleDto
from auditra.services.vision_boundary import BoundingRegion, QualityWarning
from auditra.vision.contracts import AllowedMediaType, ProcessingStatus, ProposedOutcome

AuditStatus = Literal[
    "assigned",
    "in_progress",
    "submitted",
    "in_review",
    "retake_requested",
    "resubmitted",
    "review_completed",
    "correction_open",
    "closed",
    "superseded",
]
DecisionType = Literal[
    "confirm_ai",
    "override_ai",
    "manual_decision",
    "accept_na",
    "reject_na",
    "request_retake",
]
FinalOutcome = Literal["pass", "fail", "not_applicable"]
RetakeStatus = Literal["open", "resubmitted", "resolved"]
NaRequestStatus = Literal["pending", "accepted", "rejected"]
SubmissionType = Literal["initial", "retake"]


def _ser_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    utc_value = (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )
    return utc_value.isoformat().replace("+00:00", "Z")


class CreateAuditAssignmentRequest(BaseModel):
    """Admin audit assignment payload."""

    outlet_id: str = Field(min_length=1, max_length=64)
    checklist_id: str = Field(min_length=1, max_length=64)
    checklist_version: str = Field(min_length=1, max_length=32)
    assigned_auditor_user_id: str = Field(min_length=1, max_length=64)
    due_at: datetime
    lifecycle_version: Literal["v2", "v3"] | None = None


class ReviseDeadlineRequest(BaseModel):
    """Admin audit deadline revision payload."""

    due_at: datetime
    reason: str = Field(min_length=1, max_length=1000)


class ReassignAuditorRequest(BaseModel):
    """Admin auditor reassignment payload."""

    assigned_auditor_user_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=1000)


class UploadedEvidenceB2Dto(BaseModel):
    """Batch 2 uploaded evidence DTO with SHA-256 and non-blocking quality warnings."""

    evidence_id: str
    audit_id: str
    rule_id: str
    uploaded_by: str
    media_type: AllowedMediaType
    byte_size: int
    private_url: str
    sha256_hex: str | None = None
    processing_status: ProcessingStatus | None = None
    quality_warnings: list[QualityWarning] = Field(default_factory=list)
    uploaded_at: datetime
    submission_id: str | None = None
    submission_version: int | None = None
    original_filename: str | None = None

    @field_serializer("uploaded_at")
    def _ser_up(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class DraftNaRequestItem(BaseModel):
    """N/A request entry inside dealer draft or review rule payload."""

    rule_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=1000)
    status: NaRequestStatus | None = None
    decision_reason: str | None = None


class SaveDraftRequest(BaseModel):
    """Dealer draft save payload."""

    rule_evidence_map: dict[str, list[str]] = Field(default_factory=dict)
    na_requests: list[DraftNaRequestItem] = Field(default_factory=list)


class DraftSubmissionDto(BaseModel):
    """Dealer draft state response."""

    audit_id: str
    submission_id: str | None = None
    submission_version: int | None = None
    rule_evidence_map: dict[str, list[str]]
    na_requests: list[DraftNaRequestItem]
    evidence_items: list[UploadedEvidenceB2Dto]
    updated_at: datetime | None = None

    @field_serializer("updated_at")
    def _ser_upd(self, value: datetime | None) -> str | None:
        return _ser_dt(value)


class SubmitAuditRequest(BaseModel):
    """Atomic submission / retake submission request."""

    idempotency_key: str = Field(min_length=1, max_length=128)
    submission_type: SubmissionType = "initial"


class SubmissionReceiptDto(BaseModel):
    """Atomic 202 Accepted submission receipt."""

    submission_id: str
    audit_id: str
    submission_version: int
    submission_type: SubmissionType
    status: str
    submitted_at: datetime
    analysis_job_ids: list[str]
    processing_status: ProcessingStatus | None = None

    @field_serializer("submitted_at")
    def _ser_sub(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class AnalysisJobDto(BaseModel):
    """Persisted analysis job status."""

    job_id: str
    submission_id: str
    submission_version: int
    audit_id: str
    rule_id: str
    job_purpose: str | None = None
    verification_mode: str | None = None
    proof_id: str | None = None
    privacy_disposition: str | None = None
    status: ProcessingStatus
    attempt_count: int
    max_attempts: int
    next_retry_at: datetime | None = None
    lease_expires_at: datetime | None = None
    error_code: str | None = None
    retryable: bool | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None

    @field_serializer("next_retry_at", "lease_expires_at", "created_at", "completed_at")
    def _ser_dates(self, value: datetime | None) -> str | None:
        return _ser_dt(value)


class ProposedFindingB2Dto(BaseModel):
    """Batch 2 advisory AI finding DTO."""

    finding_id: str
    job_id: str
    audit_id: str
    rule_id: str
    submission_id: str
    submission_version: int
    evidence_ids: list[str]
    processing_status: ProcessingStatus
    proposed_outcome: ProposedOutcome | None = None
    observation: str
    bounding_regions: list[BoundingRegion] = Field(default_factory=list)
    quality_warnings: list[QualityWarning] = Field(default_factory=list)
    advisory_only: Literal[True] = True
    model_name: str | None = None
    prompt_version: str | None = None
    completed_at: datetime | None = None

    @field_serializer("completed_at")
    def _ser_comp(self, value: datetime | None) -> str | None:
        return _ser_dt(value)


class HumanDecisionRequest(BaseModel):
    """Auditor rule decision / N/A resolution / retake request payload."""

    decision_type: DecisionType
    final_outcome: FinalOutcome | None = None
    reason: str = Field(default="", max_length=2000)
    linked_evidence_ids: list[str] = Field(default_factory=list)
    retake_due_at: datetime | None = None


class HumanDecisionDto(BaseModel):
    """Persisted human auditor decision DTO."""

    decision_id: str
    audit_id: str
    rule_id: str
    submission_id: str
    submission_version: int | None = None
    finding_id: str | None = None
    decision_type: DecisionType
    final_outcome: FinalOutcome | None = None
    reason: str | None = None
    linked_evidence_ids: list[str] = Field(default_factory=list)
    decided_by: str
    decided_by_name: str | None = None
    decided_at: datetime
    is_current: bool

    @field_serializer("decided_at")
    def _ser_dec(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class RetakeRequestDto(BaseModel):
    """Persisted retake request DTO."""

    retake_id: str
    audit_id: str
    rule_id: str
    submission_id: str
    requested_by: str
    requested_by_name: str | None = None
    reason: str
    retake_due_at: datetime
    status: RetakeStatus
    resolved_submission_id: str | None = None
    created_at: datetime

    @field_serializer("retake_due_at", "created_at")
    def _ser_dates(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class CorrectiveTaskSpecInput(BaseModel):
    """Explicit per-failure corrective task specification for v3 baseline approval."""

    rule_id: str = Field(min_length=1, max_length=64)
    owner_user_id: str = Field(min_length=1, max_length=64)
    instruction: str = Field(min_length=3, max_length=2000)
    proof_requirement: str = Field(min_length=3, max_length=1000)
    severity: Literal["critical", "major", "minor"]
    due_at: datetime

    @field_validator("rule_id", "owner_user_id", "instruction", "proof_requirement")
    @classmethod
    def _strip_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("due_at")
    @classmethod
    def _require_aware_datetime(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("due_at must include an explicit timezone offset (UTC/IST).")
        return value.astimezone(timezone.utc)


class CompleteReviewRequest(BaseModel):
    """Optional summary note and optional explicit per-failure task_specs when completing audit review."""

    summary_note: str | None = Field(default=None, max_length=2000)
    task_specs: list[CorrectiveTaskSpecInput] | None = None


class CompleteReviewResponse(BaseModel):
    """Completion receipt."""

    status: Literal["review_completed"] = "review_completed"


class AuditSummaryDto(BaseModel):
    """Paginated audit summary row with derived `is_overdue`."""

    audit_id: str
    outlet_id: str
    outlet_code: str | None = None
    outlet_name: str
    outlet_city: str | None = None
    checklist_id: str
    checklist_version: str
    checklist_title: str | None = None
    assigned_auditor_user_id: str | None = None
    assigned_auditor_name: str | None = None
    assigned_dealer_user_id: str | None = None
    assigned_dealer_name: str | None = None
    status: AuditStatus
    lifecycle_version: str = "v2"
    revision: int = 1
    due_at: datetime
    active_retake_due_at: datetime | None = None
    is_overdue: bool
    total_rules: int | None = None
    ready_rules: int | None = None
    has_open_retake: bool
    latest_submission_version: int | None = None
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None

    @field_serializer("due_at", "active_retake_due_at", "submitted_at", "reviewed_at")
    def _ser_dates(self, value: datetime | None) -> str | None:
        return _ser_dt(value)


class AuditDetailDto(AuditSummaryDto):
    """Detailed audit payload with frozen rule snapshots and role-redacted review summaries."""

    rules: list[ChecklistRuleDto]
    latest_submission: SubmissionReceiptDto | None = None
    retakes: list[RetakeRequestDto] = Field(default_factory=list)
    approved_outcomes: list[HumanDecisionDto] = Field(default_factory=list)
    summary_note: str | None = None


class AuditHistoryResponse(BaseModel):
    """Chronological immutable audit event list."""

    events: list[AuditEventDto]


class AuditorSubmissionVersionDto(BaseModel):
    """Submitted evidence package grouped by submission version."""

    submission_id: str
    submission_version: int
    submission_type: SubmissionType
    submitted_at: datetime
    evidence_items: list[UploadedEvidenceB2Dto]

    @field_serializer("submitted_at")
    def _ser_sub(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class AuditorReviewRuleDto(BaseModel):
    """Per-rule review workspace payload."""

    rule: ChecklistRuleDto
    current_submission_id: str | None = None
    current_submission_version: int | None = None
    current_evidence: list[UploadedEvidenceB2Dto]
    historical_evidence: list[UploadedEvidenceB2Dto]
    na_request: DraftNaRequestItem | None = None
    analysis_job: AnalysisJobDto | None = None
    finding: ProposedFindingB2Dto | None = None
    current_decision: HumanDecisionDto | None = None
    decision_history: list[HumanDecisionDto]
    retakes: list[RetakeRequestDto]


class AuditorReviewWorkspaceDto(BaseModel):
    """Full auditor (and read-only admin) review workspace payload."""

    audit: AuditDetailDto
    submissions: list[AuditorSubmissionVersionDto]
    rules: list[AuditorReviewRuleDto]
    can_complete_review: bool
    incomplete_reasons: list[str]
