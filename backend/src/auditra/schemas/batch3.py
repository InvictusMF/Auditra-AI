"""Pydantic DTOs and request/response contracts for Batch 3 lifecycle services."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_serializer


def _iso_z(value: datetime | None) -> str | None:
    if value is None:
        return None
    utc_val = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return utc_val.isoformat().replace("+00:00", "Z")


VerificationModeLiteral = Literal["visual_only", "mixed", "manual_only"]
AnswerTypeStatusLiteral = Literal["confirmed", "needs_human_confirmation"]
RuleOutcomeLiteral = Literal["pass", "fail", "not_applicable"]
ScoreGradeLiteral = Literal["Excellent", "Good", "Needs improvement", "Poor"]
UploadModeLiteral = Literal["direct_put", "local_multipart"]
PrivacyConsentDecisionLiteral = Literal["granted", "withdrawn"]
ReuseDispositionLiteral = Literal[
    "pending_review",
    "valid_shared_view",
    "valid_coincidental_similarity",
    "flag_reused_invalid",
]
CorrectiveTaskStatusLiteral = Literal["open", "in_progress", "awaiting_verification", "resolved"]
NotificationPriorityLiteral = Literal["critical", "high", "normal", "low"]
ReportStageLiteral = Literal["baseline", "interim", "final"]
ReportAudienceLiteral = Literal["internal", "dealer"]


# --- Checklist Importer & Management ---


class ChecklistImportIssueDto(BaseModel):
    row_number: int
    column: str | None = None
    code: str
    message: str


class ChecklistImportRulePreviewDto(BaseModel):
    rule_id: str
    source_group_id: str
    group_title: str
    source_focus_id: str
    focus_area_title: str
    source_question_id: str
    stable_key: str
    title: str
    category: str
    criterion: str
    required_view: str
    verification_mode: VerificationModeLiteral
    answer_type_status: AnswerTypeStatusLiteral
    weight: int
    severity: Literal["critical", "major", "minor"]
    na_eligible: bool
    reference_image_required: bool
    display_order: int
    retake_guidance: str | None = None
    subject_linkage: str | None = None


class ChecklistImportPreviewDto(BaseModel):
    valid: bool
    source_filename: str
    source_sha256: str
    source_fingerprint: str
    already_imported: bool
    existing_checklist_id: str | None = None
    existing_version: str | None = None
    group_count: int
    focus_area_count: int
    question_count: int
    confirmed_answer_type_count: int
    unresolved_answer_type_count: int
    row_errors: list[ChecklistImportIssueDto] = Field(default_factory=list)
    warnings: list[ChecklistImportIssueDto] = Field(default_factory=list)
    rules: list[ChecklistImportRulePreviewDto] = Field(default_factory=list)


class ChecklistImportResultDto(BaseModel):
    checklist_id: str
    version: str
    title: str
    status: str
    revision: int
    source_kind: str
    source_fingerprint: str
    group_count: int
    focus_area_count: int
    question_count: int
    unresolved_answer_type_count: int
    warnings: list[ChecklistImportIssueDto] = Field(default_factory=list)


class UpdateRuleAnswerTypeRequest(BaseModel):
    verification_mode: VerificationModeLiteral
    answer_type_status: AnswerTypeStatusLiteral = "confirmed"


class ReferenceApprovalRequest(BaseModel):
    reference_image_id: str = Field(min_length=1, max_length=64)


class ChecklistVersionDiffItemDto(BaseModel):
    rule_id: str
    change_type: Literal["added", "removed", "modified"]
    changed_fields: list[str] = Field(default_factory=list)


class ChecklistVersionDiffDto(BaseModel):
    checklist_id: str
    base_version: str
    target_version: str
    added_count: int
    removed_count: int
    modified_count: int
    items: list[ChecklistVersionDiffItemDto]


# --- Capture Plan, Privacy Consent & Staged Multi-Batch Uploads ---


class RequiredViewSlotDto(BaseModel):
    view_slot_id: str
    rule_id: str
    slot_label: str
    required_count: int = 1
    display_order: int
    reuse_group: str | None = None
    linked_evidence_ids: list[str] = Field(default_factory=list)


class CapturePlanRuleDto(BaseModel):
    rule_id: str
    title: str
    criterion: str
    required_view: str
    focus_area_title: str | None = None
    source_question_id: str | None = None
    verification_mode: VerificationModeLiteral
    weight: int
    severity: str
    view_slots: list[RequiredViewSlotDto] = Field(default_factory=list)


class CapturePlanDto(BaseModel):
    audit_id: str
    lifecycle_version: str
    revision: int
    consent_status: Literal["absent", "granted", "withdrawn"]
    upload_mode: UploadModeLiteral = "local_multipart"
    rules: list[CapturePlanRuleDto]


class RecordConsentRequest(BaseModel):
    decision: PrivacyConsentDecisionLiteral
    consent_version: str = Field(default="v1.0", min_length=1, max_length=32)
    note: str | None = Field(default=None, max_length=500)


class ConsentRecordDto(BaseModel):
    consent_id: str
    audit_id: str
    decision: PrivacyConsentDecisionLiteral
    consent_version: str
    audit_revision: int
    recorded_at: datetime

    @field_serializer("recorded_at")
    def _ser_ts(self, value: datetime) -> str:
        res = _iso_z(value)
        assert res is not None
        return res


class CreateUploadBatchRequest(BaseModel):
    purpose: Literal["submission", "correction_proof"] = "submission"


class UploadBatchDto(BaseModel):
    batch_id: str
    audit_id: str
    purpose: str
    status: str
    max_images: int = 20
    committed_count: int
    revision: int
    created_at: datetime
    intent_ids: list[str] = Field(default_factory=list)

    @field_serializer("created_at")
    def _ser_ts(self, value: datetime) -> str:
        res = _iso_z(value)
        assert res is not None
        return res


class CreateUploadIntentRequest(BaseModel):
    batch_id: str = Field(min_length=1, max_length=64)
    batch_revision: int = Field(ge=1)
    rule_id: str = Field(min_length=1, max_length=64)
    view_slot_id: str | None = Field(default=None, max_length=64)
    upload_mode: UploadModeLiteral = "local_multipart"
    declared_media_type: Literal["image/jpeg", "image/png"]
    declared_byte_size: int = Field(ge=1, le=10_485_760)
    declared_sha256_hex: str = Field(min_length=64, max_length=64)
    supersedes_intent_id: str | None = Field(default=None, max_length=64)


class UploadIntentDto(BaseModel):
    intent_id: str
    batch_id: str
    batch_revision: int
    audit_id: str
    rule_id: str
    view_slot_id: str | None = None
    upload_mode: UploadModeLiteral
    upload_url: str | None = None
    required_headers: dict[str, str] = Field(default_factory=dict)
    expires_at: datetime
    status: str
    finalized_evidence_id: str | None = None

    @field_serializer("expires_at")
    def _ser_exp(self, value: datetime) -> str:
        res = _iso_z(value)
        assert res is not None
        return res


class LinkEvidenceViewsRequest(BaseModel):
    rule_id: str = Field(min_length=1, max_length=64)
    view_slot_ids: list[str] = Field(min_length=1)


class SubmissionEvidenceLinkDto(BaseModel):
    link_id: str
    rule_id: str
    view_slot_id: str
    evidence_id: str


# --- Reuse Detection ---


class ReuseCandidateDto(BaseModel):
    candidate_id: str
    audit_id: str
    rule_id: str
    evidence_id: str
    matched_evidence_id: str
    same_outlet: bool
    method: str
    hamming_distance: int
    disposition: ReuseDispositionLiteral
    reviewed_by: str | None = None
    disposition_note: str | None = None


class ResolveReuseRequest(BaseModel):
    disposition: Literal["valid_shared_view", "valid_coincidental_similarity", "flag_reused_invalid"]
    disposition_note: str | None = Field(default=None, max_length=1000)


# --- Scoring, Baseline Approval & Simulation ---


class RationalScoreDto(BaseModel):
    total_scorable_weight_t: int
    exempt_weight: int
    passed_weight_p: int
    failed_weight_f: int
    verified_weight_v: int
    coverage_numerator: int
    coverage_score_display: str | None = None
    original_score_num: int
    original_score_den: int
    original_score_display: str | None = None
    original_grade: ScoreGradeLiteral | None = None
    current_score_num: int
    current_score_den: int
    current_score_display: str | None = None
    current_grade: ScoreGradeLiteral | None = None
    is_unscorable: bool = False


class TaskOwnerOptionDto(BaseModel):
    user_id: str
    full_name: str
    role: Literal["DEALER"]


class ApprovalPreviewItemDto(BaseModel):
    rule_id: str
    title: str
    weight: int
    severity: str
    final_outcome: RuleOutcomeLiteral | None = None
    evidence_ready: bool
    is_repeat_failure: bool = False


class ApprovalPreviewDto(BaseModel):
    audit_id: str
    lifecycle_version: str
    revision: int
    ready_for_approval: bool
    blocking_reasons: list[str] = Field(default_factory=list)
    score_preview: RationalScoreDto
    will_open_correction: bool
    open_task_count: int
    pending_weight: int = 0
    eligible_owners: list[TaskOwnerOptionDto] = Field(default_factory=list)
    items: list[ApprovalPreviewItemDto]


class MaskRegionDto(BaseModel):
    x_min: float = Field(ge=0.0, le=1.0)
    y_min: float = Field(ge=0.0, le=1.0)
    x_max: float = Field(ge=0.0, le=1.0)
    y_max: float = Field(ge=0.0, le=1.0)
    reason: str = Field(default="pii_redaction", min_length=1, max_length=200)


class PrivacyClearanceRequest(BaseModel):
    decision: Literal["clear_no_mask", "clear_with_masks", "withhold_manual"]
    mask_regions: list[MaskRegionDto] = Field(default_factory=list)
    reason: str = Field(default="", max_length=1000)


class PrivacyClearanceStatusDto(BaseModel):
    asset_type: Literal["evidence", "correction_proof", "reference_image"]
    asset_id: str
    audit_id: str | None = None
    media_url: str
    consent_status: Literal["absent", "granted", "withdrawn", "not_applicable"]
    privacy_disposition: str
    clearance_decision: str | None = None
    clearance_note: str | None = None
    cleared_by_user_id: str | None = None
    reviewer_role: str | None = None
    source_sha256_hex: str
    derived_sha256_hex: str | None = None
    exif_orientation: int | None = None
    width: int | None = None
    height: int | None = None
    masked_regions: list[MaskRegionDto] = Field(default_factory=list)
    created_at: datetime | None = None

    @field_serializer("created_at")
    def _ser_created(self, value: datetime | None) -> str | None:
        return _iso_z(value)


class BaselineApprovalReceiptDto(BaseModel):
    baseline_id: str | None = None
    audit_id: str
    status: str
    revision: int
    score: RationalScoreDto | None = None
    task_ids_created: list[str] = Field(default_factory=list)
    approved_at: datetime | None = None

    @field_serializer("approved_at")
    def _ser_app(self, value: datetime | None) -> str | None:
        return _iso_z(value)


class SupersedeAuditRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)
    new_due_at: datetime
    checklist_version: str | None = Field(default=None, max_length=32)


class SupersedeAuditResponseDto(BaseModel):
    superseded_audit_id: str
    superseded_revision: int
    replacement_audit_id: str
    replacement_status: str
    replacement_due_at: datetime

    @field_serializer("replacement_due_at")
    def _ser_due(self, value: datetime) -> str:
        res = _iso_z(value)
        assert res is not None
        return res


class SimulateScoreOverride(BaseModel):
    rule_id: str = Field(min_length=1, max_length=64)
    simulated_outcome: RuleOutcomeLiteral


class SimulateScoreRequest(BaseModel):
    overrides: list[SimulateScoreOverride] = Field(default_factory=list)
    mark_task_ids_verified: list[str] = Field(default_factory=list)


class SimulateScoreResponseDto(BaseModel):
    audit_id: str
    read_only: Literal[True] = True
    baseline_score: RationalScoreDto
    simulated_score: RationalScoreDto


# --- Corrective Tasks & Proof Verification ---


class ProofAttemptDto(BaseModel):
    proof_id: str
    task_id: str
    attempt_number: int
    submitted_by: str
    evidence_ids: list[str]
    note: str | None = None
    status: str
    submitted_at: datetime

    @field_serializer("submitted_at")
    def _ser_sub(self, value: datetime) -> str:
        res = _iso_z(value)
        assert res is not None
        return res


class ProofVerificationDecisionDto(BaseModel):
    decision_id: str
    proof_id: str
    task_id: str
    auditor_user_id: str
    decision: Literal["accept", "reject"]
    reason: str
    decided_at: datetime

    @field_serializer("decided_at")
    def _ser_dec(self, value: datetime) -> str:
        res = _iso_z(value)
        assert res is not None
        return res


class CorrectiveTaskDto(BaseModel):
    task_id: str
    audit_id: str
    baseline_id: str
    outlet_id: str
    rule_id: str
    owner_user_id: str
    issued_by: str
    revision: int
    status: CorrectiveTaskStatusLiteral
    weight_snapshot: int
    severity: str
    instruction: str
    proof_requirement: str
    due_at: datetime
    verified_credit_granted: bool
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    owner_eligible: bool = True
    eligible_dealer_user_id: str | None = None
    eligible_dealer_name: str | None = None
    proof_attempts: list[ProofAttemptDto] = Field(default_factory=list)
    decisions: list[ProofVerificationDecisionDto] = Field(default_factory=list)

    @field_serializer("due_at", "resolved_at", "created_at")
    def _ser_dts(self, value: datetime | None) -> str | None:
        return _iso_z(value)


class SubmitTaskProofRequest(BaseModel):
    evidence_ids: list[str] = Field(min_length=1, max_length=10)
    note: str | None = Field(default=None, max_length=1000)


class VerifyTaskProofRequest(BaseModel):
    proof_id: str = Field(min_length=1, max_length=64)
    decision: Literal["accept", "reject"]
    reason: str = Field(min_length=3, max_length=1000)


class ReassignTaskOwnerRequest(BaseModel):
    owner_user_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=3, max_length=1000)


class TaskDecisionReceiptDto(BaseModel):
    task: CorrectiveTaskDto
    audit_status: str
    audit_revision: int
    score: RationalScoreDto


# --- Notifications ---


class NotificationDto(BaseModel):
    notification_id: str
    recipient_user_id: str
    audit_id: str | None = None
    task_id: str | None = None
    event_type: str
    priority: NotificationPriorityLiteral
    title: str
    body: str
    payload: dict[str, Any] = Field(default_factory=dict)
    read_at: datetime | None = None
    created_at: datetime

    @field_serializer("read_at", "created_at")
    def _ser_dts(self, value: datetime | None) -> str | None:
        return _iso_z(value)


class NotificationsListDto(BaseModel):
    items: list[NotificationDto]
    total: int
    unread_count: int


# --- Reports ---


class GenerateReportRequest(BaseModel):
    stage: ReportStageLiteral
    audience: Literal["internal", "internal_auditor", "dealer"] = "internal_auditor"


class ReportSnapshotDto(BaseModel):
    report_id: str
    audit_id: str
    stage: ReportStageLiteral
    audience: Literal["internal_auditor", "dealer"]
    audit_revision: int
    status: str
    sha256_hex: str | None = None
    byte_size: int | None = None
    failure_code: str | None = None
    generated_at: datetime | None = None
    created_at: datetime
    download_url: str

    @field_serializer("generated_at", "created_at")
    def _ser_dts(self, value: datetime | None) -> str | None:
        return _iso_z(value)
