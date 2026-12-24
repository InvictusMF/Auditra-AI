"""Notifications and job listing/retry API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_storage_backend,
    require_auditor_or_admin_mutation,
    require_csrf_and_origin,
)
from auditra.api.errors import ApiError
from auditra.models import AnalysisFinding, AnalysisJob, Audit, AuditRule, CorrectionProofAttempt, ReferenceImage, SubmissionEvidence
from auditra.schemas.batch3 import NotificationDto, NotificationsListDto
from auditra.schemas.review import AnalysisJobDto
from auditra.services.audit_lifecycle import build_analysis_job_dto
from auditra.services.authorization import authorize_audit_read
from auditra.services.batch3_common import resolve_caller_company_id
from auditra.services.notifications import (
    list_user_notifications,
    mark_notification_read,
    priority_for_event,
)

notifications_router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])
jobs_b3_router = APIRouter(prefix="/api/v1", tags=["jobs-batch3"])


def _to_notification_dto(n) -> NotificationDto:
    return NotificationDto(
        notification_id=n.notification_id,
        recipient_user_id=n.recipient_user_id,
        audit_id=n.audit_id,
        task_id=n.task_id,
        event_type=n.event_type,
        priority=priority_for_event(n.event_type),  # type: ignore[arg-type]
        title=n.title,
        body=n.message,
        payload={"deep_link": n.deep_link},
        read_at=n.read_at,
        created_at=n.created_at,
    )


@notifications_router.get("", response_model=NotificationsListDto)
def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> NotificationsListDto:
    """List recipient notifications sorted unread + priority-first."""
    company_id = resolve_caller_company_id(session, auth.account)
    items, total, unread = list_user_notifications(
        session,
        user_id=auth.account.user_id,
        company_id=company_id,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )
    return NotificationsListDto(
        items=[_to_notification_dto(n) for n in items],
        total=total,
        unread_count=unread,
    )


@notifications_router.get("/unread-count")
def get_unread_notification_count(
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> dict[str, int]:
    """Return unread notification count for caller."""
    company_id = resolve_caller_company_id(session, auth.account)
    items, _total, unread = list_user_notifications(
        session,
        user_id=auth.account.user_id,
        company_id=company_id,
        unread_only=True,
        limit=1,
        offset=0,
    )
    del items
    return {"unread_count": unread}


@notifications_router.post("/{notification_id}/read", response_model=NotificationDto)
def mark_read(
    notification_id: str,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
) -> NotificationDto:
    """Mark a notification read for the authenticated owner."""
    company_id = resolve_caller_company_id(session, auth.account)
    notif = mark_notification_read(
        session,
        notification_id=notification_id,
        user_id=auth.account.user_id,
        company_id=company_id,
    )
    session.commit()
    return _to_notification_dto(notif)


@jobs_b3_router.get("/audits/{audit_id}/jobs", response_model=list[AnalysisJobDto])
def list_audit_analysis_jobs(
    audit_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> list[AnalysisJobDto]:
    """List persisted analysis jobs for an authorized audit (AUDITOR/ADMIN)."""
    if auth.account.role == "DEALER":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Dealers cannot inspect internal analysis jobs.")
    authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    jobs = (
        session.execute(
            select(AnalysisJob)
            .where(AnalysisJob.audit_id == audit_id)
            .order_by(AnalysisJob.created_at.asc(), AnalysisJob.job_id.asc())
        )
        .scalars()
        .all()
    )
    return [build_analysis_job_dto(j) for j in jobs]


@jobs_b3_router.post("/jobs/{job_id}/retry", response_model=AnalysisJobDto)
def retry_failed_analysis_job(
    job_id: str,
    auth: AuthenticatedContext = Depends(require_auditor_or_admin_mutation),
    session: Session = Depends(get_db_session),
    storage=Depends(get_storage_backend),
) -> AnalysisJobDto:
    """Reset a failed/provider_unavailable or newly-cleared privacy-blocked job back to pending."""
    job = session.execute(
        select(AnalysisJob).where(AnalysisJob.job_id == job_id).with_for_update()
    ).scalar_one_or_none()
    if job is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Analysis job not found.")
    audit = session.get(Audit, job.audit_id)
    authorize_audit_read(session, audit_id=job.audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    if audit is None or audit.status in {"closed", "superseded", "review_completed"}:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            "Cannot retry analysis job on a closed, superseded, or completed audit.",
        )

    was_privacy_blocked = bool(job.privacy_disposition and job.privacy_disposition.startswith("blocked_"))
    if job.status not in {"failed", "provider_unavailable"} and not (
        job.status == "completed" and was_privacy_blocked
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot retry job in '{job.status}' status.",
        )
    if was_privacy_blocked:
        from auditra.services.privacy_pipeline import (
            get_audit_consent_status,
            resolve_job_privacy_disposition,
            verify_and_load_cleared_reference_derivation,
        )

        if get_audit_consent_status(session, audit_id=job.audit_id) != "granted":
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "PRIVACY_CONSENT_REQUIRED",
                f"Cannot retry job blocked by privacy policy ({job.privacy_disposition}) until active consent and clearance are recorded.",
            )
        ev_ids: list[str] = list(
            session.execute(
                select(SubmissionEvidence.evidence_id).where(
                    SubmissionEvidence.submission_id == job.submission_id,
                    SubmissionEvidence.rule_id == job.rule_id,
                )
            )
            .scalars()
            .all()
        )
        if job.proof_id:
            proof = session.get(CorrectionProofAttempt, job.proof_id)
            if proof is not None and proof.evidence_ids:
                ev_ids.extend(list(proof.evidence_ids))
        disp = resolve_job_privacy_disposition(
            session,
            audit_id=job.audit_id,
            evidence_ids=ev_ids,
            storage=storage,
        )
        if disp != "cleared":
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "PRIVACY_CLEARANCE_REQUIRED",
                f"Cannot retry job until all evidence assets are cleared locally ({disp}).",
            )
        audit_rule = session.get(AuditRule, (job.audit_id, job.rule_id))
        if audit_rule is not None and audit_rule.reference_image_id_snapshot:
            ref_row = session.get(ReferenceImage, audit_rule.reference_image_id_snapshot)
            if ref_row is not None:
                ref_disp, _ = verify_and_load_cleared_reference_derivation(
                    session,
                    reference_image=ref_row,
                    storage=storage,
                )
                if ref_disp != "cleared":
                    raise ApiError(
                        status.HTTP_409_CONFLICT,
                        "PRIVACY_CLEARANCE_REQUIRED",
                        f"Cannot retry job until template reference image is cleared ({ref_disp}).",
                    )
        # Clear only the system-blocked placeholder finding so the fresh worker run writes the advisory result.
        old_finding = session.execute(
            select(AnalysisFinding).where(AnalysisFinding.job_id == job.job_id)
        ).scalar_one_or_none()
        if old_finding is not None and old_finding.model_name is None:
            session.delete(old_finding)
            session.flush()
        job.privacy_disposition = "cleared"

    job.status = "pending"
    job.attempt_count = 0
    job.next_retry_at = None
    job.claim_token = None
    job.lease_expires_at = None
    job.error_code = None
    job.completed_at = None
    session.commit()
    return build_analysis_job_dto(job)
