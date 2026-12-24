"""Audit management, lifecycle, dealer drafts, evidence uploads, atomic submissions, and finding endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_analysis_dispatcher,
    get_authenticated_context,
    get_db_session,
    get_legacy_or_session_context,
    get_request_settings,
    get_storage_backend,
    require_admin_mutation,
    require_csrf_and_origin,
)
from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.models import (
    Account,
    AnalysisFinding,
    AnalysisJob,
    Audit,
    AuditEvent,
    AuditRule,
    Checklist,
    Evidence,
    FocusArea,
    NaRequest,
    Outlet,
    ReferenceImage,
    RequiredViewSlot,
    RetakeRequest,
    Submission,
    SubmissionEvidence,
    SubmissionEvidenceLink,
    UploadIntent,
)
from auditra.services.batch3_common import (
    parse_strong_if_match,
    set_etag_header,
    verify_revision_precondition,
)
from auditra.services.notifications import emit_notification
from auditra.services.privacy_pipeline import resolve_job_privacy_disposition
from auditra.schemas.admin import PaginatedResponse
from auditra.schemas.evidence import UploadedEvidenceResponse
from auditra.schemas.review import (
    AuditDetailDto,
    AuditHistoryResponse,
    AuditStatus,
    AuditSummaryDto,
    CreateAuditAssignmentRequest,
    DraftNaRequestItem,
    DraftSubmissionDto,
    ProposedFindingB2Dto,
    ReassignAuditorRequest,
    ReviseDeadlineRequest,
    SaveDraftRequest,
    SubmissionReceiptDto,
    SubmitAuditRequest,
    UploadedEvidenceB2Dto,
)
from auditra.services.analysis import AnalysisDispatcher
from auditra.services.audit_lifecycle import (
    build_audit_detail_dto,
    build_audit_event_dto,
    build_audit_summary_dto,
    build_finding_b2_dto,
    build_submission_receipt_dto,
    build_uploaded_evidence_dto,
    compute_is_overdue,
    record_audit_event,
    transition_audit_status,
)
from auditra.services.auth import validate_trusted_origin, verify_csrf_token
from auditra.services.authorization import (
    authorize_audit_read,
    authorize_evidence_upload,
    authorize_finding_read,
)
from auditra.services.image_validation import (
    ImageValidationError,
    read_bounded_bytes,
    validate_image_bytes,
)
from auditra.services.storage import StorageBackend, StorageError
from auditra.services.vision_boundary import (
    QualityAssessorProtocol,
    build_default_quality_assessor,
)
from auditra.vision.contracts import (
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
)
from auditra.vision.quality import UnreadableImageError

router = APIRouter(prefix="/api/v1/audits", tags=["audits"])
logger = logging.getLogger(__name__)

PENDING_FINDING_OBSERVATION = "Evidence accepted; analysis is pending."
_MULTIPART_HEADER_MARGIN_BYTES = 64 * 1024
_B2_UPLOAD_MEDIA_TYPES = frozenset({"image/jpeg", "image/png"})
_DEALER_EDITABLE_STATUSES = frozenset({"assigned", "in_progress", "retake_requested"})


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_quality_assessor(
    request: Request,
    settings: Settings,
) -> QualityAssessorProtocol:
    assessor = getattr(request.app.state, "quality_assessor", None)
    if assessor is not None:
        return assessor
    return build_default_quality_assessor(settings)


def _require_dealer_context(auth: AuthenticatedContext) -> None:
    if auth.account.role != "DEALER":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the assigned outlet dealer may perform this action.",
        )


def _verify_dealer_lock_ownership(
    session: Session,
    *,
    locked_audit: Audit,
    user_id: str,
) -> None:
    """Revalidate active account and outlet dealer ownership under PostgreSQL row locks."""
    fresh_account = session.execute(
        select(Account)
        .where(Account.user_id == user_id)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if fresh_account is None or fresh_account.status != "active":
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            "UNAUTHENTICATED",
            "Authenticated account is no longer active.",
        )
    locked_outlet = session.execute(
        select(Outlet)
        .where(Outlet.outlet_id == locked_audit.outlet_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if (
        locked_outlet is None
        or fresh_account.role != "DEALER"
        or locked_outlet.assigned_dealer_user_id != user_id
    ):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the currently assigned outlet dealer may perform this action.",
        )


def _get_or_create_active_draft(
    session: Session,
    *,
    audit: Audit,
    create_if_missing: bool,
) -> Submission | None:
    draft = (
        session.execute(
            select(Submission)
            .where(Submission.audit_id == audit.audit_id, Submission.status == "draft")
            .order_by(Submission.submission_version.desc())
            .execution_options(populate_existing=True)
        )
        .scalars()
        .first()
    )
    if draft is not None or not create_if_missing:
        return draft

    max_ver = (
        session.scalar(
            select(func.coalesce(func.max(Submission.submission_version), 0)).where(
                Submission.audit_id == audit.audit_id
            )
        )
        or 0
    )
    sub_type = "retake" if audit.status == "retake_requested" else "initial"
    draft = Submission(
        submission_id=f"sub_{uuid4().hex[:12]}",
        audit_id=audit.audit_id,
        submission_version=max_ver + 1,
        submission_type=sub_type,
        status="draft",
        rule_evidence_map={},
        submitted_by=None,
        submitted_at=None,
        idempotency_key=None,
    )
    session.add(draft)
    session.flush()
    return draft


def _build_draft_dto(
    session: Session,
    *,
    audit: Audit,
    draft: Submission | None,
) -> DraftSubmissionDto:
    if draft is None:
        max_ver = (
            session.scalar(
                select(func.coalesce(func.max(Submission.submission_version), 0)).where(
                    Submission.audit_id == audit.audit_id
                )
            )
            or 0
        )
        all_evidence = (
            session.execute(
                select(Evidence)
                .where(Evidence.audit_id == audit.audit_id)
                .order_by(Evidence.uploaded_at.desc())
            )
            .scalars()
            .all()
        )
        return DraftSubmissionDto(
            audit_id=audit.audit_id,
            submission_id=None,
            submission_version=max_ver + 1,
            rule_evidence_map={},
            na_requests=[],
            evidence_items=[build_uploaded_evidence_dto(ev) for ev in all_evidence],
            updated_at=None,
        )

    ev_map: dict[str, list[str]] = {}
    for rid, ids in (draft.rule_evidence_map or {}).items():
        if isinstance(ids, list):
            ev_map[rid] = [str(item) for item in ids if item]

    all_evidence = (
        session.execute(
            select(Evidence)
            .where(Evidence.audit_id == audit.audit_id)
            .order_by(Evidence.uploaded_at.desc())
        )
        .scalars()
        .all()
    )
    na_rows = (
        session.execute(
            select(NaRequest)
            .where(NaRequest.submission_id == draft.submission_id)
            .order_by(NaRequest.rule_id.asc())
        )
        .scalars()
        .all()
    )
    na_items = [
        DraftNaRequestItem(
            rule_id=nr.rule_id,
            reason=nr.reason,
            status=nr.status,  # type: ignore[arg-type]
            decision_reason=nr.decision_reason,
        )
        for nr in na_rows
    ]
    return DraftSubmissionDto(
        audit_id=audit.audit_id,
        submission_id=draft.submission_id,
        submission_version=draft.submission_version,
        rule_evidence_map=ev_map,
        na_requests=na_items,
        evidence_items=[
            build_uploaded_evidence_dto(
                ev,
                submission_id=draft.submission_id,
                submission_version=draft.submission_version,
            )
            for ev in all_evidence
        ],
        updated_at=draft.updated_at,
    )


@router.get("", response_model=PaginatedResponse[AuditSummaryDto])
def list_audits(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    audit_status: AuditStatus | None = Query(default=None, alias="status"),
    outlet_id: str | None = Query(default=None, max_length=64),
    auditor_id: str | None = Query(default=None, max_length=64),
    overdue_only: bool | None = Query(default=None),
    due_after: datetime | None = Query(default=None),
    due_before: datetime | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[AuditSummaryDto]:
    """List role-scoped audits with filtering and pagination."""
    stmt = (
        select(Audit)
        .join(Outlet, Outlet.outlet_id == Audit.outlet_id)
        .options(
            joinedload(Audit.outlet),
            joinedload(Audit.checklist),
            joinedload(Audit.audit_rules),
        )
    )
    if auth.account.role == "AUDITOR":
        stmt = stmt.where(Audit.assigned_auditor_user_id == auth.account.user_id)
    elif auth.account.role == "DEALER":
        stmt = stmt.where(Outlet.assigned_dealer_user_id == auth.account.user_id)
    elif auth.account.role != "ADMIN":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Access denied.")

    if audit_status is not None:
        stmt = stmt.where(Audit.status == audit_status)
    if outlet_id and outlet_id.strip():
        stmt = stmt.where(Audit.outlet_id == outlet_id.strip())
    if auditor_id and auditor_id.strip():
        stmt = stmt.where(Audit.assigned_auditor_user_id == auditor_id.strip())
    if due_after is not None:
        stmt = stmt.where(Audit.due_at >= _as_utc(due_after))
    if due_before is not None:
        stmt = stmt.where(Audit.due_at <= _as_utc(due_before))
    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Audit.audit_id).like(pattern),
                func.lower(Outlet.name).like(pattern),
                func.lower(Outlet.code).like(pattern),
                func.lower(Outlet.city).like(pattern),
            )
        )

    rows = (
        session.execute(stmt.order_by(Audit.due_at.asc(), Audit.created_at.desc()))
        .unique()
        .scalars()
        .all()
    )
    now = datetime.now(timezone.utc)
    if overdue_only is True:
        rows = [row for row in rows if compute_is_overdue(row, now=now)]
    elif overdue_only is False:
        rows = [row for row in rows if not compute_is_overdue(row, now=now)]

    total = len(rows)
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    start = (page - 1) * page_size
    page_rows = rows[start : start + page_size]

    return PaginatedResponse[AuditSummaryDto](
        items=[build_audit_summary_dto(session, row) for row in page_rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("", response_model=AuditDetailDto, status_code=status.HTTP_201_CREATED)
def create_audit_assignment(
    payload: CreateAuditAssignmentRequest,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> AuditDetailDto:
    """Assign a new audit with frozen checklist-rule snapshots (ADMIN only)."""
    outlet = session.get(Outlet, payload.outlet_id.strip())
    if outlet is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Outlet not found.")
    if outlet.status != "active":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Cannot assign an audit to an archived outlet.",
        )

    checklist = (
        session.execute(
            select(Checklist)
            .options(joinedload(Checklist.rules))
            .where(
                Checklist.checklist_id == payload.checklist_id.strip(),
                Checklist.version == payload.checklist_version.strip(),
            )
        )
        .unique()
        .scalar_one_or_none()
    )
    if checklist is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Checklist version not found.",
        )
    if checklist.status != "published":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Only published checklist versions can be assigned to an audit.",
        )
    if not checklist.rules:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CHECKLIST_VALIDATION_FAILED",
            "Checklist version has no rules.",
        )

    auditor = session.get(Account, payload.assigned_auditor_user_id.strip())
    if auditor is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Assigned auditor account was not found.",
        )
    if auditor.role != "AUDITOR":
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Assigned user must have AUDITOR role.",
        )
    if auditor.status != "active":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Assigned auditor account must be active.",
        )
    if (
        outlet.assigned_dealer_user_id is not None
        and auditor.user_id == outlet.assigned_dealer_user_id
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Assigned auditor must be distinct from the outlet's assigned dealer.",
        )

    due_at = _as_utc(payload.due_at)
    if due_at <= datetime.now(timezone.utc):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Audit due_at deadline must be in the future.",
        )

    focus_areas_map = {
        f.focus_area_id: f.title
        for f in session.execute(
            select(FocusArea).where(
                FocusArea.checklist_id == checklist.checklist_id,
                FocusArea.checklist_version == checklist.version,
            )
        ).scalars()
    }
    ref_ids = {cr.reference_image_id for cr in checklist.rules if cr.reference_image_id}
    ref_sha_map: dict[str, str] = {}
    if ref_ids:
        for ref in session.execute(
            select(ReferenceImage).where(ReferenceImage.reference_image_id.in_(ref_ids))
        ).scalars():
            ref_sha_map[ref.reference_image_id] = ref.sha256_hex

    lifecycle_ver = payload.lifecycle_version or (
        "v3" if checklist.source_kind == "imported" else "v2"
    )
    audit_id = f"aud_{uuid4().hex[:12]}"
    audit = Audit(
        audit_id=audit_id,
        company_id=outlet.company_id,
        outlet_id=outlet.outlet_id,
        checklist_id=checklist.checklist_id,
        checklist_version=checklist.version,
        assigned_auditor_user_id=auditor.user_id,
        assigned_auditor_display_name=auditor.full_name,
        status="assigned",
        lifecycle_version=lifecycle_ver,
        revision=1,
        due_at=due_at,
    )
    session.add(audit)
    session.flush()

    for cr in sorted(checklist.rules, key=lambda r: (r.display_order, r.rule_id)):
        session.add(
            AuditRule(
                audit_id=audit_id,
                rule_id=cr.rule_id,
                checklist_id=checklist.checklist_id,
                checklist_version=checklist.version,
                title_snapshot=cr.title,
                category_snapshot=cr.category,
                criterion_snapshot=cr.criterion,
                required_view_snapshot=cr.required_view,
                evidence_required_snapshot=cr.evidence_required,
                weight_snapshot=cr.weight,
                severity_snapshot=cr.severity,
                na_eligible_snapshot=cr.na_eligible,
                reference_image_required_snapshot=cr.reference_image_required,
                reference_image_id_snapshot=cr.reference_image_id,
                display_order_snapshot=cr.display_order,
                focus_area_title_snapshot=focus_areas_map.get(cr.focus_area_id) if cr.focus_area_id else None,
                source_question_id_snapshot=cr.source_question_id,
                verification_mode_snapshot=cr.verification_mode,
                reference_sha256_snapshot=ref_sha_map.get(cr.reference_image_id) if cr.reference_image_id else None,
                rule_fingerprint=cr.rule_fingerprint or "",
                latest_evidence_id=None,
                last_upload_sequence=0,
            )
        )

    record_audit_event(
        session,
        audit_id=audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type="audit_assigned",
        summary=f"Assigned audit {audit_id} for outlet {outlet.code}.",
        payload={
            "outlet_id": outlet.outlet_id,
            "checklist_id": checklist.checklist_id,
            "checklist_version": checklist.version,
            "assigned_auditor_user_id": auditor.user_id,
            "due_at": due_at.isoformat().replace("+00:00", "Z"),
        },
    )
    session.commit()

    loaded = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    return build_audit_detail_dto(session, loaded, viewer_role=auth.account.role)


@router.get("/{audit_id}", response_model=AuditDetailDto)
def get_assigned_audit(
    audit_id: str,
    auth: AuthenticatedContext = Depends(get_legacy_or_session_context),
    session: Session = Depends(get_db_session),
) -> AuditDetailDto:
    """Retrieve a persisted audit and its frozen rules (redacted for DEALER prior to completion)."""
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=None if auth.is_legacy_override else auth.account.role,
    )
    viewer_role = auth.account.role if not auth.is_legacy_override else (
        "DEALER" if auth.account.user_id == audit.outlet.assigned_dealer_user_id else "AUDITOR"
    )
    return build_audit_detail_dto(session, audit, viewer_role=viewer_role)


@router.patch("/{audit_id}/deadline", response_model=AuditDetailDto)
def revise_audit_deadline(
    audit_id: str,
    payload: ReviseDeadlineRequest,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> AuditDetailDto:
    """Revise an audit's due date with mandatory reason and immutable event preservation."""
    reason = payload.reason.strip()
    if not reason:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Deadline revision reason is required.",
        )

    audit = session.execute(
        select(Audit)
        .where(Audit.audit_id == audit_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if audit is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit not found.")
    if audit.status in {"review_completed", "closed", "superseded"}:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot revise deadline while audit is in '{audit.status}' status.",
        )

    previous_due = _as_utc(audit.due_at)
    new_due = _as_utc(payload.due_at)
    if new_due <= datetime.now(timezone.utc):
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Revised deadline must be in the future.",
        )
    was_overdue = compute_is_overdue(audit)

    audit.due_at = new_due
    audit.deadline_revision = (getattr(audit, "deadline_revision", 1) or 1) + 1
    record_audit_event(
        session,
        audit_id=audit.audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type="deadline_revised",
        summary=f"Revised audit deadline ({reason}).",
        payload={
            "previous_due_at": previous_due.isoformat().replace("+00:00", "Z"),
            "new_due_at": new_due.isoformat().replace("+00:00", "Z"),
            "was_overdue_before_revision": was_overdue,
            "reason": reason,
        },
    )
    session.commit()

    loaded = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    return build_audit_detail_dto(session, loaded, viewer_role=auth.account.role)


@router.post("/{audit_id}/reassign-auditor", response_model=AuditDetailDto)
def reassign_auditor(
    audit_id: str,
    payload: ReassignAuditorRequest,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> AuditDetailDto:
    """Reassign an audit to another active AUDITOR, immediately revoking prior auditor access."""
    reason = payload.reason.strip()
    if not reason:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Reassignment reason is required.",
        )

    audit = session.execute(
        select(Audit)
        .where(Audit.audit_id == audit_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if audit is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit not found.")
    if audit.status in {"review_completed", "closed", "superseded"}:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot reassign auditor after audit is '{audit.status}'.",
        )

    new_auditor = session.get(Account, payload.assigned_auditor_user_id.strip())
    if new_auditor is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Target auditor account not found.",
        )
    if new_auditor.role != "AUDITOR":
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Assigned user must have AUDITOR role.",
        )
    if new_auditor.status != "active":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Target auditor account must be active.",
        )
    if (
        audit.outlet.assigned_dealer_user_id is not None
        and new_auditor.user_id == audit.outlet.assigned_dealer_user_id
    ):
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Assigned auditor must be distinct from the outlet dealer.",
        )

    previous_auditor_id = audit.assigned_auditor_user_id
    previous_auditor_name = audit.assigned_auditor_display_name
    audit.assigned_auditor_user_id = new_auditor.user_id
    audit.assigned_auditor_display_name = new_auditor.full_name

    record_audit_event(
        session,
        audit_id=audit.audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type="auditor_reassigned",
        summary=f"Reassigned auditor to {new_auditor.full_name}.",
        payload={
            "previous_auditor_user_id": previous_auditor_id,
            "previous_auditor_name": previous_auditor_name,
            "new_auditor_user_id": new_auditor.user_id,
            "new_auditor_name": new_auditor.full_name,
            "reason": reason,
        },
    )
    session.commit()

    loaded = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    return build_audit_detail_dto(session, loaded, viewer_role=auth.account.role)


@router.get("/{audit_id}/history", response_model=AuditHistoryResponse)
def get_audit_history(
    audit_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> AuditHistoryResponse:
    """Return chronological immutable audit trail events (redacting restricted AI notes from DEALER)."""
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    events = (
        session.execute(
            select(AuditEvent)
            .where(AuditEvent.audit_id == audit_id)
            .order_by(AuditEvent.created_at.asc(), AuditEvent.event_id.asc())
        )
        .scalars()
        .all()
    )
    actor_ids = {ev.actor_user_id for ev in events if ev.actor_user_id}
    actor_names: dict[str, str] = {}
    if actor_ids:
        for acct in session.execute(select(Account).where(Account.user_id.in_(actor_ids))).scalars():
            actor_names[acct.user_id] = acct.full_name

    is_dealer_before_complete = (
        auth.account.role == "DEALER"
        and audit.status not in {"review_completed", "correction_open", "closed"}
    )
    dtos = []
    for ev in events:
        if is_dealer_before_complete and ev.event_type in {
            "human_decision_recorded",
            "na_decision_recorded",
        }:
            continue
        dto = build_audit_event_dto(ev, actor_names=actor_names)
        if auth.account.role == "DEALER" and dto.payload:
            # Redact internal diagnostic/provider traces from dealer timeline payloads
            dto.payload = {
                k: v
                for k, v in dto.payload.items()
                if k not in {"analysis_job_ids", "internal_note", "trace_id", "model_name", "prompt_version", "finding_id"}
            }
        dtos.append(dto)
    return AuditHistoryResponse(events=dtos)


@router.get("/{audit_id}/draft", response_model=DraftSubmissionDto)
def get_dealer_draft(
    audit_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> DraftSubmissionDto:
    """Load the assigned dealer's saved draft state."""
    _require_dealer_context(auth)
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    draft = (
        session.execute(
            select(Submission)
            .where(Submission.audit_id == audit.audit_id, Submission.status == "draft")
            .order_by(Submission.submission_version.desc())
            .execution_options(populate_existing=True)
        )
        .scalars()
        .first()
    )
    return _build_draft_dto(session, audit=audit, draft=draft)


@router.put("/{audit_id}/draft", response_model=DraftSubmissionDto)
def save_dealer_draft(
    audit_id: str,
    payload: SaveDraftRequest,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> DraftSubmissionDto:
    """Persist dealer draft rule->evidence mapping and eligible N/A requests."""
    _require_dealer_context(auth)
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    if audit.status not in _DEALER_EDITABLE_STATUSES:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Drafts cannot be modified while audit is in '{audit.status}' status.",
        )

    locked_audit = session.execute(
        select(Audit)
        .where(Audit.audit_id == audit_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    _verify_dealer_lock_ownership(session, locked_audit=locked_audit, user_id=auth.account.user_id)
    if locked_audit.status not in _DEALER_EDITABLE_STATUSES:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Drafts cannot be modified while audit is in '{locked_audit.status}' status.",
        )

    rule_map = {r.rule_id: r for r in audit.audit_rules}
    cleaned_map: dict[str, list[str]] = {}
    unique_evidence_ids: set[str] = set()

    for rule_id, ev_ids in payload.rule_evidence_map.items():
        if rule_id not in rule_map:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                f"Rule '{rule_id}' does not belong to this audit.",
            )
        deduped: list[str] = []
        for eid in ev_ids:
            cleaned_eid = eid.strip()
            if not cleaned_eid:
                continue
            if cleaned_eid not in deduped:
                deduped.append(cleaned_eid)
            unique_evidence_ids.add(cleaned_eid)
        if deduped:
            cleaned_map[rule_id] = deduped

    if locked_audit.lifecycle_version == "v2" and len(unique_evidence_ids) > settings.max_images_per_submission:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "SUBMISSION_IMAGE_LIMIT_EXCEEDED",
            f"A submission may include at most {settings.max_images_per_submission} unique images.",
        )

    if unique_evidence_ids:
        found_ev = {
            ev.evidence_id
            for ev in session.execute(
                select(Evidence).where(
                    Evidence.audit_id == audit_id,
                    Evidence.evidence_id.in_(unique_evidence_ids),
                )
            ).scalars()
        }
        if found_ev != unique_evidence_ids:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "Referenced evidence does not belong to this audit.",
            )

    seen_na_rules: set[str] = set()
    cleaned_na: list[tuple[str, str]] = []
    for item in payload.na_requests:
        rid = item.rule_id.strip()
        if rid not in rule_map:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                f"Rule '{rid}' does not belong to this audit.",
            )
        if not rule_map[rid].na_eligible_snapshot:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                f"Rule '{rid}' is not eligible for N/A requests.",
            )
        reason_text = item.reason.strip()
        if not reason_text:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                f"N/A request for '{rid}' requires a non-empty reason.",
            )
        if rid not in seen_na_rules:
            seen_na_rules.add(rid)
            cleaned_na.append((rid, reason_text))

    draft = _get_or_create_active_draft(session, audit=locked_audit, create_if_missing=True)
    assert draft is not None
    draft.rule_evidence_map = cleaned_map

    existing_na = {
        nr.rule_id: nr
        for nr in session.execute(
            select(NaRequest).where(NaRequest.submission_id == draft.submission_id)
        ).scalars()
    }
    for rid, existing_row in existing_na.items():
        if rid not in seen_na_rules:
            session.delete(existing_row)
    for rid, reason_text in cleaned_na:
        if rid in existing_na:
            existing_na[rid].reason = reason_text
            existing_na[rid].status = "pending"
            existing_na[rid].decided_by = None
            existing_na[rid].decision_reason = None
            existing_na[rid].decided_at = None
        else:
            session.add(
                NaRequest(
                    na_request_id=f"na_{uuid4().hex[:14]}",
                    audit_id=audit_id,
                    rule_id=rid,
                    submission_id=draft.submission_id,
                    reason=reason_text,
                    status="pending",
                    requested_by=auth.account.user_id,
                )
            )

    if locked_audit.status == "assigned":
        transition_audit_status(locked_audit, "in_progress")

    session.commit()
    session.refresh(draft)
    return _build_draft_dto(session, audit=audit, draft=draft)


@router.post(
    "/{audit_id}/evidence",
    response_model=UploadedEvidenceB2Dto,
    status_code=status.HTTP_201_CREATED,
)
def upload_dealer_draft_evidence(
    audit_id: str,
    request: Request,
    file: UploadFile = File(...),
    rule_id: str = Form(...),
    replace_evidence_id: str | None = Form(default=None),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
    storage: StorageBackend = Depends(get_storage_backend),
) -> UploadedEvidenceB2Dto:
    """Validate and privately store a Batch 2 JPEG/PNG draft image, preserving prior evidence."""
    _require_dealer_context(auth)
    cleaned_rule_id = rule_id.strip()
    try:
        audit, _audit_rule = authorize_evidence_upload(
            session,
            audit_id=audit_id,
            rule_id=cleaned_rule_id,
            user_id=auth.account.user_id,
            user_role=auth.account.role,
        )
        if audit.status not in _DEALER_EDITABLE_STATUSES:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "INVALID_STATE_TRANSITION",
                f"Evidence cannot be uploaded while audit is in '{audit.status}' status.",
            )

        draft_snapshot = _get_or_create_active_draft(session, audit=audit, create_if_missing=False)
        current_unique_ids: set[str] = set()
        if draft_snapshot is not None:
            for ids in (draft_snapshot.rule_evidence_map or {}).values():
                if isinstance(ids, list):
                    current_unique_ids.update(str(i) for i in ids if i)
        if replace_evidence_id and replace_evidence_id.strip() in current_unique_ids:
            current_unique_ids.discard(replace_evidence_id.strip())
        if len(current_unique_ids) >= settings.max_images_per_submission:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "SUBMISSION_IMAGE_LIMIT_EXCEEDED",
                f"Maximum {settings.max_images_per_submission} unique images per submission reached.",
            )

        session.rollback()

        raw_content_length = request.headers.get("content-length")
        if raw_content_length is not None:
            try:
                content_length = int(raw_content_length)
            except ValueError:
                content_length = None
            if (
                content_length is not None
                and content_length > settings.max_upload_bytes + _MULTIPART_HEADER_MARGIN_BYTES
            ):
                raise ApiError(
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    "PAYLOAD_TOO_LARGE",
                    f"Uploaded image exceeds the {settings.max_upload_bytes} byte limit.",
                )

        try:
            raw_bytes = read_bounded_bytes(file.file, settings.max_upload_bytes)
            validated = validate_image_bytes(
                raw_bytes,
                declared_media_type=file.content_type,
                max_upload_bytes=settings.max_upload_bytes,
                max_image_pixels=settings.max_image_pixels,
                allowed_media_types=_B2_UPLOAD_MEDIA_TYPES,  # type: ignore[arg-type]
            )
        except ImageValidationError as exc:
            code = "PAYLOAD_TOO_LARGE" if exc.status_code == 413 else (
                "UNSUPPORTED_MEDIA_TYPE" if exc.status_code == 415 else "INVALID_IMAGE"
            )
            raise ApiError(exc.status_code, code, exc.detail) from exc
        original_filename = file.filename
    finally:
        file.file.close()

    assessor = _get_quality_assessor(request, settings)
    try:
        warnings = assessor(validated.image_bytes, validated.media_type)
    except UnreadableImageError as exc:
        raise ApiError(status.HTTP_400_BAD_REQUEST, "INVALID_IMAGE", str(exc)) from exc
    warnings_json = [w.model_dump(mode="json") for w in warnings]

    evidence_id = f"ev_{uuid4().hex[:16]}"
    storage_key = f"{evidence_id}{validated.extension}"
    try:
        storage.put_bytes(
            storage_key,
            validated.image_bytes,
            content_type=validated.media_type,
            expected_sha256=validated.sha256_hex,
        )
    except StorageError as exc:
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "STORAGE_UNAVAILABLE",
            "Unable to store uploaded evidence.",
        ) from exc

    uploaded_at = datetime.now(timezone.utc)
    try:
        locked_audit = session.execute(
            select(Audit).where(Audit.audit_id == audit_id).with_for_update()
        ).scalar_one()
        _verify_dealer_lock_ownership(session, locked_audit=locked_audit, user_id=auth.account.user_id)
        if locked_audit.status not in _DEALER_EDITABLE_STATUSES:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "INVALID_STATE_TRANSITION",
                f"Evidence cannot be uploaded while audit is in '{locked_audit.status}' status.",
            )
        locked_rule = session.execute(
            select(AuditRule)
            .where(AuditRule.audit_id == audit_id, AuditRule.rule_id == cleaned_rule_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if locked_rule is None:
            raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit rule not found.")

        draft = _get_or_create_active_draft(
            session, audit=locked_audit, create_if_missing=True
        )
        assert draft is not None

        existing_map = dict(draft.rule_evidence_map or {})
        rule_list = [str(x) for x in existing_map.get(cleaned_rule_id, []) if x]
        if replace_evidence_id:
            rep = replace_evidence_id.strip()
            rule_list = [x for x in rule_list if x != rep]
        unique_after = set()
        for rid_key, r_list in existing_map.items():
            if rid_key == cleaned_rule_id:
                continue
            if isinstance(r_list, list):
                unique_after.update(str(x) for x in r_list if x)
        unique_after.update(rule_list)
        if len(unique_after) >= settings.max_images_per_submission:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "SUBMISSION_IMAGE_LIMIT_EXCEEDED",
                f"Maximum {settings.max_images_per_submission} unique images per submission reached.",
            )

        next_sequence = locked_rule.last_upload_sequence + 1
        locked_rule.last_upload_sequence = next_sequence
        evidence = Evidence(
            evidence_id=evidence_id,
            audit_id=audit_id,
            rule_id=cleaned_rule_id,
            uploaded_by=auth.account.user_id,
            media_type=validated.media_type,
            byte_size=validated.byte_size,
            storage_key=storage_key,
            sha256_hex=validated.sha256_hex,
            upload_sequence=next_sequence,
            original_filename=original_filename[:255] if original_filename else None,
            quality_warnings=warnings_json,
            uploaded_at=uploaded_at,
        )
        session.add(evidence)
        session.flush()

        rule_list.append(evidence_id)
        existing_map[cleaned_rule_id] = rule_list
        draft.rule_evidence_map = existing_map
        locked_rule.latest_evidence_id = evidence_id

        if locked_audit.status == "assigned":
            transition_audit_status(locked_audit, "in_progress")

        session.commit()
    except ApiError:
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise
    except SQLAlchemyError as exc:
        logger.warning("Failed to persist Batch 2 evidence metadata (%s)", type(exc).__name__)
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SERVICE_UNAVAILABLE",
            "Failed to persist evidence metadata.",
        ) from exc

    return build_uploaded_evidence_dto(
        evidence,
        submission_id=draft.submission_id,
        submission_version=draft.submission_version,
        processing_status="pending",
    )


@router.post(
    "/{audit_id}/submissions",
    response_model=SubmissionReceiptDto,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_dealer_audit(
    audit_id: str,
    payload: SubmitAuditRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key_hdr: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
) -> SubmissionReceiptDto:
    """Atomically finalize a dealer draft or retake submission and enqueue durable analysis jobs."""
    _require_dealer_context(auth)
    idem_key = (idempotency_key_hdr or payload.idempotency_key or "").strip()
    if not idem_key:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "idempotency_key is required.",
        )

    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )

    locked_audit = session.execute(
        select(Audit)
        .where(Audit.audit_id == audit_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    _verify_dealer_lock_ownership(session, locked_audit=locked_audit, user_id=auth.account.user_id)

    existing_idem = session.execute(
        select(Submission).where(
            Submission.audit_id == audit_id,
            Submission.idempotency_key == idem_key,
        )
    ).scalar_one_or_none()
    if existing_idem is not None:
        if existing_idem.submission_type != payload.submission_type:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "CONFLICT",
                "idempotency_key was already used for a different submission_type.",
            )
        jobs = (
            session.execute(
                select(AnalysisJob.job_id)
                .where(AnalysisJob.submission_id == existing_idem.submission_id)
                .order_by(AnalysisJob.job_id.asc())
            )
            .scalars()
            .all()
        )
        response.headers["X-Idempotent-Replay"] = "true"
        set_etag_header(response, locked_audit.revision)
        return build_submission_receipt_dto(
            existing_idem,
            job_ids=list(jobs),
            processing_status="pending" if jobs else "completed",
        )

    if locked_audit.lifecycle_version == "v3":
        expected_rev = parse_strong_if_match(if_match)
        verify_revision_precondition(expected_rev, locked_audit.revision, resource="audit")
        now_check = datetime.now(timezone.utc)
        open_intents = (
            session.execute(
                select(UploadIntent).where(
                    UploadIntent.audit_id == audit_id,
                    UploadIntent.status == "issued",
                    UploadIntent.expires_at > now_check,
                )
            )
            .scalars()
            .all()
        )
        if open_intents:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "OPEN_UPLOAD_INTENTS_REMAIN",
                "All open upload intents must be finalized or expired before submission.",
                details={"open_intent_ids": [i.intent_id for i in open_intents]},
            )

    if payload.submission_type == "initial" and locked_audit.status not in {
        "assigned",
        "in_progress",
    }:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot submit initial audit from '{locked_audit.status}' status.",
        )
    if payload.submission_type == "retake" and locked_audit.status != "retake_requested":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Cannot submit retake from '{locked_audit.status}' status.",
        )

    draft = _get_or_create_active_draft(session, audit=locked_audit, create_if_missing=False)
    if draft is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "SUBMISSION_INCOMPLETE",
            "Upload evidence or save a draft before submitting.",
        )

    ev_map: dict[str, list[str]] = {
        rid: [str(eid) for eid in eids if eid]
        for rid, eids in (draft.rule_evidence_map or {}).items()
        if isinstance(eids, list)
    }
    links_for_draft = (
        session.execute(
            select(SubmissionEvidenceLink).where(SubmissionEvidenceLink.submission_id == draft.submission_id)
        )
        .scalars()
        .all()
    )
    for lk in links_for_draft:
        ev_map.setdefault(lk.rule_id, [])
        if lk.evidence_id not in ev_map[lk.rule_id]:
            ev_map[lk.rule_id].append(lk.evidence_id)

    na_by_rule = {
        nr.rule_id: nr
        for nr in session.execute(
            select(NaRequest).where(NaRequest.submission_id == draft.submission_id)
        ).scalars()
    }

    open_retakes = (
        session.execute(
            select(RetakeRequest).where(
                RetakeRequest.audit_id == audit_id,
                RetakeRequest.status == "open",
            )
        )
        .scalars()
        .all()
    )
    if payload.submission_type == "retake":
        if not open_retakes:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "CONFLICT",
                "No open retake requests exist for this audit.",
            )
        required_rule_ids = {rt.rule_id for rt in open_retakes}
    else:
        required_rule_ids = {
            r.rule_id for r in audit.audit_rules if r.evidence_required_snapshot
        }

    all_unique_eids: set[str] = set()
    for eids in ev_map.values():
        all_unique_eids.update(eids)
    if locked_audit.lifecycle_version == "v2" and len(all_unique_eids) > settings.max_images_per_submission:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "SUBMISSION_IMAGE_LIMIT_EXCEEDED",
            f"A submission may include at most {settings.max_images_per_submission} unique images.",
        )

    if all_unique_eids:
        valid_eids = {
            ev.evidence_id
            for ev in session.execute(
                select(Evidence).where(
                    Evidence.audit_id == audit_id,
                    Evidence.evidence_id.in_(all_unique_eids),
                )
            ).scalars()
        }
        if valid_eids != all_unique_eids:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "VALIDATION_ERROR",
                "Draft references invalid or cross-audit evidence.",
            )

    rule_lookup = {r.rule_id: r for r in audit.audit_rules}
    linked_evidence_by_slot: dict[str, set[str]] = {}
    for lk in links_for_draft:
        if lk.evidence_id in all_unique_eids:
            linked_evidence_by_slot.setdefault(lk.view_slot_id, set()).add(lk.evidence_id)

    req_slots_by_rule: dict[str, list[tuple[str, int]]] = {}
    if locked_audit.lifecycle_version == "v3":
        for sl in session.execute(
            select(RequiredViewSlot).where(
                RequiredViewSlot.checklist_id == locked_audit.checklist_id,
                RequiredViewSlot.checklist_version == locked_audit.checklist_version,
                RequiredViewSlot.required_count >= 1,
            )
        ).scalars():
            req_slots_by_rule.setdefault(sl.rule_id, []).append((sl.view_slot_id, sl.required_count))

    missing_rules: list[str] = []
    for rid in sorted(required_rule_ids):
        has_ev = bool(ev_map.get(rid))
        na_req = na_by_rule.get(rid)
        has_valid_na = na_req is not None and rule_lookup[rid].na_eligible_snapshot and na_req.status != "rejected"
        if has_valid_na:
            continue
        if not has_ev:
            missing_rules.append(rid)
            continue
        slot_reqs = req_slots_by_rule.get(rid, [])
        if any(len(linked_evidence_by_slot.get(slot_id, set())) < req_cnt for slot_id, req_cnt in slot_reqs):
            missing_rules.append(rid)

    if missing_rules:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "SUBMISSION_INCOMPLETE",
            f"Missing required evidence, view slots, or N/A justification for rules: {', '.join(missing_rules)}.",
        )

    now = datetime.now(timezone.utc)
    draft.submission_type = payload.submission_type
    draft.status = "submitted"
    draft.submitted_by = auth.account.user_id
    draft.submitted_at = now
    draft.idempotency_key = idem_key

    job_ids: list[str] = []
    rules_for_manifest = (
        required_rule_ids
        if payload.submission_type == "retake"
        else {r.rule_id for r in audit.audit_rules}
    )

    job_purpose = "retake_review" if payload.submission_type == "retake" else "initial_review"
    for rid in sorted(rules_for_manifest):
        eids = ev_map.get(rid, [])
        na_req = na_by_rule.get(rid)
        if eids:
            for eid in eids:
                session.add(
                    SubmissionEvidence(
                        submission_id=draft.submission_id,
                        rule_id=rid,
                        evidence_id=eid,
                        audit_id=audit_id,
                    )
                )
            ver_mode = rule_lookup[rid].verification_mode_snapshot if rid in rule_lookup else "visual_only"
            priv_disp = (
                resolve_job_privacy_disposition(session, audit_id=audit_id, evidence_ids=eids)
                if locked_audit.lifecycle_version == "v3"
                else None
            )
            job_id = f"job_{uuid4().hex[:16]}"
            session.add(
                AnalysisJob(
                    job_id=job_id,
                    submission_id=draft.submission_id,
                    submission_version=draft.submission_version,
                    audit_id=audit_id,
                    rule_id=rid,
                    job_purpose=job_purpose,
                    verification_mode=ver_mode,
                    privacy_disposition=priv_disp,
                    status=ProcessingStatus.PENDING.value,
                    attempt_count=0,
                    max_attempts=settings.worker_max_attempts,
                )
            )
            job_ids.append(job_id)
        elif na_req is None:
            continue

    if payload.submission_type == "retake":
        for rt in open_retakes:
            rt.status = "resubmitted"
            rt.resolved_submission_id = draft.submission_id
        transition_audit_status(locked_audit, "resubmitted")
        locked_audit.active_retake_due_at = None
    else:
        transition_audit_status(locked_audit, "submitted")
    locked_audit.submitted_at = now
    locked_audit.revision += 1

    if locked_audit.lifecycle_version == "v3":
        emit_notification(
            session,
            recipient_user_id=locked_audit.assigned_auditor_user_id,
            company_id=locked_audit.company_id,
            audit_id=audit_id,
            event_type="submission_ready_for_review",
            priority="high",
            title=f"Submission v{draft.submission_version} Ready for Review",
            body=f"Dealer submitted package v{draft.submission_version} for audit {audit_id}.",
            dedupe_key=f"sub:{draft.submission_id}:auditor_ready",
            created_at=now,
        )

    record_audit_event(
        session,
        audit_id=audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type=(
            "retake_submitted" if payload.submission_type == "retake" else "submission_created"
        ),
        summary=f"Submitted {payload.submission_type} package v{draft.submission_version}.",
        payload={
            "submission_id": draft.submission_id,
            "submission_version": draft.submission_version,
            "submission_type": payload.submission_type,
            "analysis_job_ids": job_ids,
        },
        created_at=now,
    )

    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Concurrent submission conflict detected.",
        ) from exc

    set_etag_header(response, locked_audit.revision)
    return build_submission_receipt_dto(
        draft,
        job_ids=job_ids,
        processing_status="pending" if job_ids else "completed",
    )


@router.post(
    "/{audit_id}/rules/{rule_id}/evidence",
    response_model=UploadedEvidenceResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_rule_evidence(
    audit_id: str,
    rule_id: str,
    request: Request,
    file: UploadFile = File(...),
    auth: AuthenticatedContext = Depends(get_legacy_or_session_context),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
    storage: StorageBackend = Depends(get_storage_backend),
    dispatcher: AnalysisDispatcher = Depends(get_analysis_dispatcher),
) -> UploadedEvidenceResponse:
    """Batch 1 compatible rule-level upload endpoint (enforces CSRF/Origin on session requests)."""
    if not auth.is_legacy_override:
        validate_trusted_origin(request, settings)
        if auth.auth_session is None or not verify_csrf_token(
            presented_token=request.headers.get("x-csrf-token"),
            session=auth.auth_session,
            session_secret=settings.session_secret,
        ):
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "CSRF_INVALID",
                "Missing or invalid CSRF verification token.",
            )

    try:
        authorize_evidence_upload(
            session,
            audit_id=audit_id,
            rule_id=rule_id,
            user_id=auth.account.user_id,
            user_role=None if auth.is_legacy_override else auth.account.role,
        )
        session.rollback()

        raw_content_length = request.headers.get("content-length")
        if raw_content_length is not None:
            try:
                content_length = int(raw_content_length)
            except ValueError:
                content_length = None
            if (
                content_length is not None
                and content_length > settings.max_upload_bytes + _MULTIPART_HEADER_MARGIN_BYTES
            ):
                raise ApiError(
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    "PAYLOAD_TOO_LARGE",
                    f"Uploaded image exceeds the {settings.max_upload_bytes} byte limit.",
                )

        try:
            raw_bytes = read_bounded_bytes(file.file, settings.max_upload_bytes)
            validated = validate_image_bytes(
                raw_bytes,
                declared_media_type=file.content_type,
                max_upload_bytes=settings.max_upload_bytes,
                max_image_pixels=settings.max_image_pixels,
            )
        except ImageValidationError as exc:
            code = "PAYLOAD_TOO_LARGE" if exc.status_code == 413 else (
                "UNSUPPORTED_MEDIA_TYPE" if exc.status_code == 415 else "INVALID_IMAGE"
            )
            raise ApiError(exc.status_code, code, exc.detail) from exc
    finally:
        file.file.close()

    evidence_id = f"ev_{uuid4().hex[:16]}"
    finding_id = f"fnd_{uuid4().hex[:16]}"
    storage_key = f"{evidence_id}{validated.extension}"

    try:
        storage.put_bytes(
            storage_key,
            validated.image_bytes,
            content_type=validated.media_type,
            expected_sha256=validated.sha256_hex,
        )
    except StorageError as exc:
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "STORAGE_UNAVAILABLE",
            "Unable to store uploaded evidence.",
        ) from exc

    uploaded_at = datetime.now(timezone.utc)
    try:
        locked_rule = session.execute(
            select(AuditRule)
            .where(AuditRule.audit_id == audit_id, AuditRule.rule_id == rule_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if locked_rule is None:
            raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit rule not found.")

        next_sequence = locked_rule.last_upload_sequence + 1
        locked_rule.last_upload_sequence = next_sequence

        evidence = Evidence(
            evidence_id=evidence_id,
            audit_id=audit_id,
            rule_id=rule_id,
            uploaded_by=auth.account.user_id,
            media_type=validated.media_type,
            byte_size=validated.byte_size,
            storage_key=storage_key,
            sha256_hex=validated.sha256_hex,
            upload_sequence=next_sequence,
            uploaded_at=uploaded_at,
        )
        session.add(evidence)
        session.flush()

        locked_rule.latest_evidence_id = evidence_id

        pending_finding = AnalysisFinding(
            finding_id=finding_id,
            evidence_id=evidence_id,
            audit_id=audit_id,
            rule_id=rule_id,
            evidence_ids=[evidence_id],
            processing_status=ProcessingStatus.PENDING.value,
            proposed_outcome=None,
            observation=PENDING_FINDING_OBSERVATION,
            advisory_only=True,
        )
        session.add(pending_finding)
        session.flush()
    except ApiError:
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise
    except SQLAlchemyError as exc:
        logger.warning("Database flush failed during evidence upload (%s)", type(exc).__name__)
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SERVICE_UNAVAILABLE",
            "Failed to persist evidence metadata.",
        ) from exc

    try:
        session.commit()
    except IntegrityError as exc:
        logger.warning("Database integrity check failed on commit (%s)", type(exc).__name__)
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SERVICE_UNAVAILABLE",
            "Failed to persist evidence metadata.",
        ) from exc
    except SQLAlchemyError as exc:
        logger.warning("Database commit failed during evidence upload (%s)", type(exc).__name__)
        try:
            session.rollback()
        except SQLAlchemyError:
            pass
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SERVICE_UNAVAILABLE",
            "Failed to finalize evidence persistence.",
        ) from exc

    if settings.analysis_auto_dispatch:
        dispatcher.notify(evidence_id)

    return UploadedEvidenceResponse(
        evidence_id=evidence_id,
        audit_id=audit_id,
        rule_id=rule_id,
        uploaded_by=auth.account.user_id,
        media_type=validated.media_type,
        byte_size=validated.byte_size,
        private_url=f"/api/v1/evidence/{evidence_id}/file",
        processing_status=ProcessingStatus.PENDING,
        uploaded_at=uploaded_at,
    )


@router.get(
    "/{audit_id}/rules/{rule_id}/finding",
    response_model=ProposedFindingB2Dto | ProposedFinding,
)
def get_current_rule_finding(
    audit_id: str,
    rule_id: str,
    auth: AuthenticatedContext = Depends(get_legacy_or_session_context),
    session: Session = Depends(get_db_session),
) -> ProposedFindingB2Dto | ProposedFinding:
    """Retrieve the current advisory finding for ADMIN or assigned AUDITOR (DEALER forbidden)."""
    audit = authorize_finding_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=None if auth.is_legacy_override else auth.account.role,
    )
    audit_rule = next(
        (item for item in audit.audit_rules if item.rule_id == rule_id),
        None,
    )
    if audit_rule is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit rule not found.")

    latest_b2_job = (
        session.execute(
            select(AnalysisJob)
            .where(AnalysisJob.audit_id == audit_id, AnalysisJob.rule_id == rule_id)
            .order_by(AnalysisJob.submission_version.desc(), AnalysisJob.created_at.desc())
        )
        .scalars()
        .first()
    )
    if latest_b2_job is not None:
        b2_finding = session.execute(
            select(AnalysisFinding).where(AnalysisFinding.job_id == latest_b2_job.job_id)
        ).scalar_one_or_none()
        if b2_finding is not None:
            return build_finding_b2_dto(b2_finding)
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Analysis finding is not yet available for the latest submission.",
        )

    if audit_rule.latest_evidence_id is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "No evidence has been uploaded for this audit rule yet.",
        )

    finding = session.execute(
        select(AnalysisFinding).where(
            AnalysisFinding.evidence_id == audit_rule.latest_evidence_id,
            AnalysisFinding.audit_id == audit_id,
            AnalysisFinding.rule_id == rule_id,
        )
    ).scalar_one_or_none()
    if finding is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Analysis finding is not available for the latest evidence.",
        )

    return ProposedFinding(
        finding_id=finding.finding_id,
        audit_id=finding.audit_id,
        rule_id=finding.rule_id,
        evidence_id=finding.evidence_id or audit_rule.latest_evidence_id,
        processing_status=ProcessingStatus(finding.processing_status),
        proposed_outcome=(
            ProposedOutcome(finding.proposed_outcome)
            if finding.proposed_outcome is not None
            else None
        ),
        observation=finding.observation,
        advisory_only=True,
    )
