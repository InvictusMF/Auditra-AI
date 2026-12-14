"""Response schemas matching the Batch 1 assigned-audit contract."""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, field_serializer


class CompanySummary(BaseModel):
    """Company summary nested inside an assigned audit response."""

    company_id: str
    name: str


class OutletSummary(BaseModel):
    """Outlet summary nested inside an assigned audit response."""

    outlet_id: str
    name: str
    city: str


class ChecklistSummary(BaseModel):
    """Checklist version summary nested inside an assigned audit response."""

    checklist_id: str
    version: str


class AuditorSummary(BaseModel):
    """Assigned auditor summary nested inside an assigned audit response."""

    user_id: str
    display_name: str


class AuditRuleResponse(BaseModel):
    """Rule entry returned in the assigned audit rules list."""

    rule_id: str
    title: str
    criterion: str
    required_view: str
    evidence_required: bool
    latest_evidence_id: str | None


class AssignedAuditResponse(BaseModel):
    """Batch 1 assigned audit response matching `assigned-audit.json`."""

    audit_id: str
    company: CompanySummary
    outlet: OutletSummary
    checklist: ChecklistSummary
    assigned_auditor: AuditorSummary
    status: str
    due_at: datetime
    rules: list[AuditRuleResponse]

    @field_serializer("due_at")
    def _serialize_due_at(self, value: datetime) -> str:
        utc_value = (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
        return utc_value.isoformat().replace("+00:00", "Z")
