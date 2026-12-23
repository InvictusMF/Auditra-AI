"""Audit lifecycle state machine, derived overdue helper, event logging, and shared DTO builders."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import (
    Account,
    AnalysisFinding,
    AnalysisJob,
    Audit,
    AuditEvent,
    AuditRule,
    Evidence,
    HumanReviewDecision,
    RetakeRequest,
    Submission,
)
from auditra.schemas.admin import AuditEventDto, ChecklistRuleDto
from auditra.schemas.review import (
    AnalysisJobDto,
    AuditDetailDto,
    AuditSummaryDto,
    HumanDecisionDto,
    ProposedFindingB2Dto,
    RetakeRequestDto,
    SubmissionReceiptDto,
    UploadedEvidenceB2Dto,
)
from auditra.services.vision_boundary import BoundingRegion, QualityWarning
from auditra.vision.contracts import ProcessingStatus, ProposedOutcome

ALLOWED_AUDIT_TRANSITIONS: dict[str, frozenset[str]] = {
    "assigned": frozenset({"in_progress", "submitted", "superseded"}),
    "in_progress": frozenset({"submitted", "superseded"}),
    "submitted": frozenset({"in_review", "retake_requested", "review_completed", "correction_open", "closed", "superseded"}),
    "in_review": frozenset({"retake_requested", "review_completed", "correction_open", "closed", "superseded"}),
    "retake_requested": frozenset({"resubmitted", "superseded"}),
    "resubmitted": frozenset({"in_review", "retake_requested", "review_completed", "correction_open", "closed", "superseded"}),
    "review_completed": frozenset(),
    "correction_open": frozenset({"closed"}),
    "closed": frozenset(),
    "superseded": frozenset(),
}

_OVERDUE_ELIGIBLE_STATUSES = frozenset({"assigned", "in_progress", "retake_requested"})


def utc_now() -> datetime:
    """Return current UTC timestamp (monkeypatchable in time-boundary tests)."""
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_is_overdue(audit: Audit, *, now: datetime | None = None) -> bool:
    """Dynamically derive overdue flag without modifying `audit.status`."""
    if audit.status not in _OVERDUE_ELIGIBLE_STATUSES:
        return False
    ts = now or utc_now()
    effective_deadline = audit.active_retake_due_at or audit.due_at
    return ts > _as_utc(effective_deadline)


def transition_audit_status(audit: Audit, target_status: str) -> None:
    """Enforce allowed AuditStatus transitions or raise 409 INVALID_STATE_TRANSITION."""
    if audit.status == target_status:
        return
    allowed = ALLOWED_AUDIT_TRANSITIONS.get(audit.status, frozenset())
    if target_status not in allowed:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot transition audit from '{audit.status}' to '{target_status}'.",
        )
    audit.status = target_status


def record_audit_event(
    session: Session,
    *,
    audit_id: str,
    actor_user_id: str | None,
    actor_role: str,
    event_type: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> AuditEvent:
    """Append an immutable chronological audit event."""
    event = AuditEvent(
        event_id=f"evt_{uuid4().hex[:16]}",
        audit_id=audit_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type=event_type,
        summary=summary,
        payload=payload,
        created_at=created_at or datetime.now(timezone.utc),
    )
    session.add(event)
    session.flush()
    return event


def build_audit_event_dto(
    event: AuditEvent,
    *,
    actor_names: dict[str, str] | None = None,
) -> AuditEventDto:
    """Serialize an AuditEvent ORM row."""
    actor_name: str | None = None
    if event.actor_user_id and actor_names:
        actor_name = actor_names.get(event.actor_user_id)
    return AuditEventDto(
        event_id=event.event_id,
        audit_id=event.audit_id,
        actor_user_id=event.actor_user_id,
        actor_name=actor_name,
        actor_role=event.actor_role,
        event_type=event.event_type,
        summary=event.summary,
        payload=event.payload,
        created_at=event.created_at,
    )


def build_audit_rule_dto(audit_rule: AuditRule) -> ChecklistRuleDto:
    """Serialize a frozen AuditRule snapshot into ChecklistRuleDto."""
    cr = getattr(audit_rule, "checklist_rule", None)
    title = audit_rule.title_snapshot or (cr.title if cr is not None else audit_rule.rule_id)
    category = audit_rule.category_snapshot or (cr.category if cr is not None else "general")
    criterion = audit_rule.criterion_snapshot or (cr.criterion if cr is not None else "")
    required_view = audit_rule.required_view_snapshot or (cr.required_view if cr is not None else "")
    weight = audit_rule.weight_snapshot or (cr.weight if cr is not None else 1)
    severity = audit_rule.severity_snapshot or (cr.severity if cr is not None else "major")
    na_eligible = audit_rule.na_eligible_snapshot
    ref_required = audit_rule.reference_image_required_snapshot
    ref_id = audit_rule.reference_image_id_snapshot
    display_order = audit_rule.display_order_snapshot or (cr.display_order if cr is not None else 1)
    return ChecklistRuleDto(
        rule_id=audit_rule.rule_id,
        title=title,
        category=category,
        criterion=criterion,
        required_view=required_view,
        weight=weight,
        severity=severity,  # type: ignore[arg-type]
        na_eligible=na_eligible,
        reference_image_required=ref_required,
        reference_image_id=ref_id,
        reference_image_url=f"/api/v1/reference-images/{ref_id}/file" if ref_id else None,
        display_order=display_order,
        latest_evidence_id=audit_rule.latest_evidence_id,
        verification_mode=getattr(audit_rule, "verification_mode_snapshot", "visual_only") or "visual_only",
        source_question_id=getattr(audit_rule, "source_question_id_snapshot", None),
    )


def build_uploaded_evidence_dto(
    ev: Evidence,
    *,
    submission_id: str | None = None,
    submission_version: int | None = None,
    processing_status: str | None = None,
) -> UploadedEvidenceB2Dto:
    """Serialize an Evidence row into UploadedEvidenceB2Dto."""
    warnings: list[QualityWarning] = []
    for raw_w in ev.quality_warnings or []:
        try:
            warnings.append(QualityWarning.model_validate(raw_w))
        except Exception:
            continue
    return UploadedEvidenceB2Dto(
        evidence_id=ev.evidence_id,
        audit_id=ev.audit_id,
        rule_id=ev.rule_id,
        uploaded_by=ev.uploaded_by,
        media_type=ev.media_type,  # type: ignore[arg-type]
        byte_size=ev.byte_size,
        private_url=f"/api/v1/evidence/{ev.evidence_id}/file",
        sha256_hex=ev.sha256_hex,
        processing_status=ProcessingStatus(processing_status) if processing_status else None,
        quality_warnings=warnings,
        uploaded_at=ev.uploaded_at,
        submission_id=submission_id,
        submission_version=submission_version,
        original_filename=ev.original_filename,
    )


def build_submission_receipt_dto(
    sub: Submission,
    *,
    job_ids: list[str],
    processing_status: str | None = "pending",
) -> SubmissionReceiptDto:
    """Serialize a Submission into SubmissionReceiptDto."""
    return SubmissionReceiptDto(
        submission_id=sub.submission_id,
        audit_id=sub.audit_id,
        submission_version=sub.submission_version,
        submission_type=sub.submission_type,  # type: ignore[arg-type]
        status=sub.status,
        submitted_at=sub.submitted_at or sub.updated_at or sub.created_at,
        analysis_job_ids=job_ids,
        processing_status=ProcessingStatus(processing_status) if processing_status else None,
    )


def build_analysis_job_dto(job: AnalysisJob) -> AnalysisJobDto:
    """Serialize an AnalysisJob ORM row."""
    return AnalysisJobDto(
        job_id=job.job_id,
        submission_id=job.submission_id,
        submission_version=job.submission_version,
        audit_id=job.audit_id,
        rule_id=job.rule_id,
        job_purpose=getattr(job, "job_purpose", None),
        verification_mode=getattr(job, "verification_mode", None),
        proof_id=getattr(job, "proof_id", None),
        privacy_disposition=getattr(job, "privacy_disposition", None),
        status=ProcessingStatus(job.status),
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        next_retry_at=job.next_retry_at,
        lease_expires_at=job.lease_expires_at,
        error_code=job.error_code,
        retryable=job.retryable,
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


def build_finding_b2_dto(finding: AnalysisFinding) -> ProposedFindingB2Dto:
    """Serialize an AnalysisFinding ORM row into ProposedFindingB2Dto."""
    ev_ids = list(finding.evidence_ids or [])
    if not ev_ids and finding.evidence_id:
        ev_ids = [finding.evidence_id]
    regions: list[BoundingRegion] = []
    for raw_b in finding.bounding_regions or []:
        try:
            regions.append(BoundingRegion.model_validate(raw_b))
        except Exception:
            continue
    warnings: list[QualityWarning] = []
    for raw_w in finding.quality_warnings or []:
        try:
            warnings.append(QualityWarning.model_validate(raw_w))
        except Exception:
            continue
    return ProposedFindingB2Dto(
        finding_id=finding.finding_id,
        job_id=finding.job_id or f"job_legacy_{finding.finding_id}",
        audit_id=finding.audit_id,
        rule_id=finding.rule_id,
        submission_id=finding.submission_id or f"sub_legacy_{finding.audit_id}",
        submission_version=finding.submission_version or 1,
        evidence_ids=ev_ids,
        processing_status=ProcessingStatus(finding.processing_status),
        proposed_outcome=(
            ProposedOutcome(finding.proposed_outcome)
            if finding.proposed_outcome is not None
            else None
        ),
        observation=finding.observation,
        bounding_regions=regions,
        quality_warnings=warnings,
        advisory_only=True,
        model_name=finding.model_name,
        prompt_version=finding.prompt_version,
        completed_at=finding.completed_at,
    )


def build_human_decision_dto(
    decision: HumanReviewDecision,
    *,
    decided_by_name: str | None = None,
) -> HumanDecisionDto:
    """Serialize a HumanReviewDecision ORM row."""
    return HumanDecisionDto(
        decision_id=decision.decision_id,
        audit_id=decision.audit_id,
        rule_id=decision.rule_id,
        submission_id=decision.submission_id,
        submission_version=decision.submission_version,
        finding_id=decision.finding_id,
        decision_type=decision.decision_type,  # type: ignore[arg-type]
        final_outcome=decision.final_outcome,  # type: ignore[arg-type]
        reason=decision.reason,
        linked_evidence_ids=list(decision.linked_evidence_ids or []),
        decided_by=decision.decided_by,
        decided_by_name=decided_by_name,
        decided_at=decision.decided_at,
        is_current=decision.is_current,
    )


def build_retake_dto(
    retake: RetakeRequest,
    *,
    requested_by_name: str | None = None,
) -> RetakeRequestDto:
    """Serialize a RetakeRequest ORM row."""
    return RetakeRequestDto(
        retake_id=retake.retake_id,
        audit_id=retake.audit_id,
        rule_id=retake.rule_id,
        submission_id=retake.submission_id,
        requested_by=retake.requested_by,
        requested_by_name=requested_by_name,
        reason=retake.reason,
        retake_due_at=retake.retake_due_at,
        status=retake.status,  # type: ignore[arg-type]
        resolved_submission_id=retake.resolved_submission_id,
        created_at=retake.created_at,
    )


def _count_ready_rules(session: Session, audit: Audit) -> int:
    latest_draft = session.execute(
        select(Submission)
        .where(Submission.audit_id == audit.audit_id, Submission.status == "draft")
        .order_by(Submission.submission_version.desc())
    ).scalars().first()
    if latest_draft is not None:
        ev_map = latest_draft.rule_evidence_map or {}
        ready = 0
        for rule in audit.audit_rules:
            if ev_map.get(rule.rule_id):
                ready += 1
        return ready
    return sum(1 for r in audit.audit_rules if r.latest_evidence_id is not None)


def build_audit_summary_dto(session: Session, audit: Audit) -> AuditSummaryDto:
    """Serialize an Audit into AuditSummaryDto with derived `is_overdue`."""
    dealer_name: str | None = None
    dealer_id = audit.outlet.assigned_dealer_user_id if audit.outlet else None
    if dealer_id:
        dealer_acct = session.get(Account, dealer_id)
        if dealer_acct is not None:
            dealer_name = dealer_acct.full_name

    latest_sub = session.execute(
        select(Submission)
        .where(Submission.audit_id == audit.audit_id, Submission.status == "submitted")
        .order_by(Submission.submission_version.desc())
    ).scalars().first()

    open_retake = session.execute(
        select(RetakeRequest.retake_id)
        .where(RetakeRequest.audit_id == audit.audit_id, RetakeRequest.status == "open")
        .limit(1)
    ).scalar_one_or_none()

    total_rules = len(audit.audit_rules)
    ready_rules = _count_ready_rules(session, audit)

    return AuditSummaryDto(
        audit_id=audit.audit_id,
        outlet_id=audit.outlet_id,
        outlet_code=audit.outlet.code if audit.outlet else None,
        outlet_name=audit.outlet.name if audit.outlet else audit.outlet_id,
        outlet_city=audit.outlet.city if audit.outlet else None,
        checklist_id=audit.checklist_id,
        checklist_version=audit.checklist_version,
        checklist_title=audit.checklist.title if audit.checklist else None,
        assigned_auditor_user_id=audit.assigned_auditor_user_id,
        assigned_auditor_name=audit.assigned_auditor_display_name,
        assigned_dealer_user_id=dealer_id,
        assigned_dealer_name=dealer_name,
        status=audit.status,  # type: ignore[arg-type]
        lifecycle_version=getattr(audit, "lifecycle_version", "v2"),
        revision=getattr(audit, "revision", 1),
        due_at=audit.due_at,
        active_retake_due_at=audit.active_retake_due_at,
        is_overdue=compute_is_overdue(audit),
        total_rules=total_rules,
        ready_rules=ready_rules,
        has_open_retake=open_retake is not None or audit.status == "retake_requested",
        latest_submission_version=latest_sub.submission_version if latest_sub else None,
        submitted_at=audit.submitted_at or (latest_sub.submitted_at if latest_sub else None),
        reviewed_at=audit.reviewed_at,
    )


def build_audit_detail_dto(
    session: Session,
    audit: Audit,
    *,
    viewer_role: str | None = None,
) -> AuditDetailDto:
    """Serialize an Audit into AuditDetailDto, redacting unapproved review outcomes for DEALER."""
    summary = build_audit_summary_dto(session, audit)
    sorted_rules = sorted(
        audit.audit_rules,
        key=lambda item: (item.display_order_snapshot, item.rule_id),
    )

    latest_sub = session.execute(
        select(Submission)
        .where(Submission.audit_id == audit.audit_id, Submission.status == "submitted")
        .order_by(Submission.submission_version.desc())
    ).scalars().first()
    latest_sub_dto: SubmissionReceiptDto | None = None
    if latest_sub is not None:
        jobs = (
            session.execute(
                select(AnalysisJob).where(AnalysisJob.submission_id == latest_sub.submission_id)
            )
            .scalars()
            .all()
        )
        job_ids = [j.job_id for j in jobs]
        agg_status = "completed"
        if any(j.status in {"pending", "processing"} for j in jobs):
            agg_status = "pending"
        elif any(j.status == "provider_unavailable" for j in jobs):
            agg_status = "provider_unavailable"
        elif any(j.status == "failed" for j in jobs):
            agg_status = "failed"
        elif not jobs:
            agg_status = "completed"
        latest_sub_dto = build_submission_receipt_dto(
            latest_sub,
            job_ids=job_ids,
            processing_status=agg_status,
        )

    retake_rows = (
        session.execute(
            select(RetakeRequest)
            .where(RetakeRequest.audit_id == audit.audit_id)
            .order_by(RetakeRequest.created_at.desc())
        )
        .scalars()
        .all()
    )
    user_ids = {r.requested_by for r in retake_rows}
    approved_rows: list[HumanReviewDecision] = []
    expose_approved = audit.status in {"review_completed", "correction_open", "closed"}
    if expose_approved:
        approved_rows = (
            session.execute(
                select(HumanReviewDecision)
                .where(
                    HumanReviewDecision.audit_id == audit.audit_id,
                    HumanReviewDecision.is_current.is_(True),
                )
                .order_by(HumanReviewDecision.decided_at.asc())
            )
            .scalars()
            .all()
        )
        user_ids.update(d.decided_by for d in approved_rows)

    name_map: dict[str, str] = {}
    if user_ids:
        for acct in session.execute(select(Account).where(Account.user_id.in_(user_ids))).scalars():
            name_map[acct.user_id] = acct.full_name

    # Dealers only see approved human outcomes and summary note once baseline/review is completed.
    if viewer_role == "DEALER" and audit.status not in {"review_completed", "correction_open", "closed"}:
        expose_approved = False

    return AuditDetailDto(
        **summary.model_dump(),
        rules=[build_audit_rule_dto(r) for r in sorted_rules],
        latest_submission=latest_sub_dto,
        retakes=[
            build_retake_dto(r, requested_by_name=name_map.get(r.requested_by))
            for r in retake_rows
        ],
        approved_outcomes=(
            [
                build_human_decision_dto(d, decided_by_name=name_map.get(d.decided_by))
                for d in approved_rows
            ]
            if expose_approved
            else []
        ),
        summary_note=audit.summary_note if expose_approved else None,
    )
