"""Pydantic schemas for Batch 2 administrative accounts, outlets, checklists, and audit management."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, field_serializer

from auditra.schemas.auth import AccountRole, AuthAccountDto

T = TypeVar("T")

OutletStatus = Literal["active", "archived"]
ChecklistStatus = Literal["draft", "published"]
RuleSeverity = Literal["critical", "major", "minor"]


def _ser_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    utc_value = (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )
    return utc_value.isoformat().replace("+00:00", "Z")


class PaginatedResponse(BaseModel, Generic[T]):
    """Standard Batch 2 pagination envelope."""

    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


class AuditEventDto(BaseModel):
    """Chronological immutable audit event."""

    event_id: str
    audit_id: str
    actor_user_id: str | None = None
    actor_name: str | None = None
    actor_role: str
    event_type: str
    summary: str | None = None
    payload: dict[str, Any] | None = None
    created_at: datetime

    @field_serializer("created_at")
    def _ser_created(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class AdminOverviewResponse(BaseModel):
    """Operational counts and recent activity for ADMIN overview."""

    total_outlets: int
    total_assigned_audits: int
    pending_submissions: int
    awaiting_review: int
    overdue_audits: int
    recent_activity: list[AuditEventDto]


class CreateAccountRequest(BaseModel):
    """Admin account provisioning request."""

    email: str = Field(min_length=3, max_length=320)
    full_name: str = Field(min_length=1, max_length=255)
    role: AccountRole
    outlet_id: str | None = Field(default=None, max_length=64)


class UpdateAccountRequest(BaseModel):
    """Admin account update request."""

    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    outlet_id: str | None = Field(default=None, max_length=64)


class ProvisionedAccountResponse(BaseModel):
    """Admin account creation response with one-time activation link."""

    account: AuthAccountDto
    activation_url: str
    expires_at: datetime

    @field_serializer("expires_at")
    def _ser_exp(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class ReissueActivationResponse(BaseModel):
    """Reissued one-time activation link response."""

    activation_url: str
    expires_at: datetime

    @field_serializer("expires_at")
    def _ser_exp(self, value: datetime) -> str:
        res = _ser_dt(value)
        assert res is not None
        return res


class OutletDto(BaseModel):
    """Outlet DTO aligned with `contracts/batch-2/examples/outlet.json`."""

    outlet_id: str
    company_id: str
    code: str
    name: str
    city: str | None = None
    region: str | None = None
    status: OutletStatus
    assigned_dealer_user_id: str | None = None
    assigned_dealer_name: str | None = None
    assigned_dealer_email: str | None = None
    active_audit_count: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_serializer("created_at", "updated_at")
    def _ser_dates(self, value: datetime | None) -> str | None:
        return _ser_dt(value)


class CreateOutletRequest(BaseModel):
    """Admin outlet creation request."""

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    assigned_dealer_user_id: str | None = Field(default=None, max_length=64)
    dealer_user_id: str | None = Field(default=None, max_length=64)


class UpdateOutletRequest(BaseModel):
    """Admin outlet update request."""

    code: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    city: str | None = Field(default=None, max_length=128)
    region: str | None = Field(default=None, max_length=128)
    assigned_dealer_user_id: str | None = Field(default=None, max_length=64)
    dealer_user_id: str | None = Field(default=None, max_length=64)


class ArchiveOutletRequest(BaseModel):
    """Optional reason when archiving an outlet."""

    reason: str | None = Field(default=None, max_length=500)


class ChecklistRuleDto(BaseModel):
    """Checklist or frozen audit rule representation."""

    rule_id: str
    title: str
    category: str
    criterion: str
    required_view: str
    weight: int
    severity: RuleSeverity
    na_eligible: bool
    reference_image_required: bool
    reference_image_id: str | None = None
    reference_image_url: str | None = None
    display_order: int
    latest_evidence_id: str | None = None
    verification_mode: str = "visual_only"
    answer_type_status: str = "confirmed"
    source_question_id: str | None = None
    stable_key: str | None = None
    focus_area_id: str | None = None
    retake_guidance: str | None = None
    subject_linkage: str | None = None
    reference_approved_by: str | None = None
    reference_approved_at: datetime | None = None

    @field_serializer("reference_approved_at")
    def _ser_ref_approved(self, value: datetime | None) -> str | None:
        return _ser_dt(value)


class ChecklistVersionDto(BaseModel):
    """Specific checklist version with ordered rules."""

    checklist_id: str
    version: str
    title: str
    description: str | None = None
    status: ChecklistStatus
    revision: int = 1
    source_kind: str = "manual"
    source_fingerprint: str | None = None
    published_at: datetime | None = None
    created_by: str | None = None
    created_at: datetime | None = None
    rules: list[ChecklistRuleDto]

    @field_serializer("published_at", "created_at")
    def _ser_dates(self, value: datetime | None) -> str | None:
        return _ser_dt(value)


class ChecklistDto(BaseModel):
    """Checklist summary grouping all versions."""

    checklist_id: str
    title: str
    description: str | None = None
    latest_version: str | None = None
    versions: list[ChecklistVersionDto]


class CreateChecklistDraftRequest(BaseModel):
    """Create a new draft checklist or draft version."""

    checklist_id: str | None = Field(default=None, min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)


class UpdateChecklistDraftRequest(BaseModel):
    """Update draft checklist version metadata."""

    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)


class CreateChecklistRuleRequest(BaseModel):
    """Create a draft checklist rule."""

    rule_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    category: str = Field(min_length=1, max_length=64)
    criterion: str = Field(min_length=1, max_length=2000)
    required_view: str = Field(min_length=1, max_length=1000)
    weight: int = Field(ge=1, le=100)
    severity: RuleSeverity
    na_eligible: bool = False
    reference_image_required: bool = False
    reference_image_id: str | None = Field(default=None, max_length=64)
    display_order: int = Field(ge=1, le=1000)


class UpdateChecklistRuleRequest(BaseModel):
    """Update fields on a draft checklist rule."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    criterion: str | None = Field(default=None, min_length=1, max_length=2000)
    required_view: str | None = Field(default=None, min_length=1, max_length=1000)
    weight: int | None = Field(default=None, ge=1, le=100)
    severity: RuleSeverity | None = None
    na_eligible: bool | None = None
    reference_image_required: bool | None = None
    reference_image_id: str | None = Field(default=None, max_length=64)
    display_order: int | None = Field(default=None, ge=1, le=1000)


class ReorderChecklistRulesRequest(BaseModel):
    """Ordered list of rule IDs for a draft checklist version."""

    rule_ids: list[str] = Field(min_length=1)


class CloneChecklistVersionRequest(BaseModel):
    """Clone an existing checklist version into a new draft."""

    new_version: str = Field(min_length=1, max_length=32)


class ReferenceImageUploadResponse(BaseModel):
    """Uploaded private reference image receipt."""

    reference_image_id: str
    media_type: str
    byte_size: int
    sha256_hex: str
    private_url: str
