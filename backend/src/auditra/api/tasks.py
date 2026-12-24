"""Batch 3 endpoints for scoring preview/simulation, T=0 supersession, and corrective tasks."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Header, Query, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_request_settings,
    get_storage_backend,
    require_admin_mutation,
    require_auditor_or_admin_mutation,
    require_csrf_and_origin,
)
from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.models import Audit, AuditRule, CorrectiveTask, Evidence
from auditra.schemas.batch3 import (
    ApprovalPreviewDto,
    CorrectiveTaskDto,
    ReassignTaskOwnerRequest,
    SimulateScoreRequest,
    SimulateScoreResponseDto,
    SubmitTaskProofRequest,
    SupersedeAuditRequest,
    SupersedeAuditResponseDto,
    TaskDecisionReceiptDto,
    VerifyTaskProofRequest,
)
from auditra.schemas.review import UploadedEvidenceB2Dto
from auditra.services.audit_lifecycle import build_uploaded_evidence_dto
from auditra.services.authorization import authorize_audit_read
from auditra.services.batch3_common import (
    canonical_request_hash,
    lookup_idempotency_replay,
    parse_strong_if_match,
    require_idempotency_key,
    save_idempotency_record,
    set_etag_header,
    verify_revision_precondition,
)
from auditra.services.corrections import (
    build_approval_preview,
    build_task_dto,
    resolve_eligible_task_dealer,
    simulate_audit_score,
    submit_task_proof_attempt,
    supersede_unscorable_audit,
    verify_task_proof_decision,
)
from auditra.services.image_validation import (
    ImageValidationError,
    read_bounded_bytes,
    validate_image_bytes,
)
from auditra.services.privacy_pipeline import process_evidence_privacy_derivation
from auditra.services.reuse_detection import compute_dhash_hex, detect_and_record_reuse
from auditra.services.storage import StorageBackend
from auditra.services.vision_boundary import assess_image_quality

audits_scoring_router = APIRouter(prefix="/api/v1/audits", tags=["audits-scoring"])
tasks_router = APIRouter(prefix="/api/v1/tasks", tags=["corrective-tasks"])

_B3_ALLOWED_MEDIA_TYPES = frozenset({"image/jpeg", "image/png"})


@audits_scoring_router.get("/{audit_id}/approval-preview", response_model=ApprovalPreviewDto)
def get_audit_approval_preview(
    audit_id: str,
    response: Response,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> ApprovalPreviewDto:
    """Preview rational baseline scoring and corrective tasks prior to approval (AUDITOR/ADMIN)."""
    if auth.account.role not in {"AUDITOR", "ADMIN"}:
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Only AUDITOR or ADMIN can view approval preview.")
    audit = authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    set_etag_header(response, audit.revision)
    return build_approval_preview(session, audit=audit)


@audits_scoring_router.post("/{audit_id}/supersede", response_model=SupersedeAuditResponseDto)
def supersede_audit(
    audit_id: str,
    payload: SupersedeAuditRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
):
    """Strictly supersede an unscorable (T=0) v3 audit with a new v3 audit assignment."""
    audit = session.execute(
        select(Audit).where(Audit.audit_id == audit_id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if audit is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit not found.")
    authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)

    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash(payload.model_dump(mode="json"))
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="supersede",
        resource_id=audit_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    verify_revision_precondition(parse_strong_if_match(if_match), audit.revision, resource="audit")
    dto = supersede_unscorable_audit(
        session,
        audit=audit,
        payload=payload,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
    )
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="supersede",
        resource_id=audit_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_200_OK,
        response_body=dto.model_dump(mode="json"),
    )
    session.commit()
    set_etag_header(response, dto.superseded_revision)
    return dto


@audits_scoring_router.post("/{audit_id}/simulate-score", response_model=SimulateScoreResponseDto)
def simulate_score_what_if(
    audit_id: str,
    payload: SimulateScoreRequest,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> SimulateScoreResponseDto:
    """Read-only score simulator performing zero database writes (ADMIN, assigned AUDITOR, or owning DEALER post-baseline)."""
    if auth.account.role not in {"AUDITOR", "ADMIN", "DEALER"}:
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Unsupported role for score simulation.")
    audit = authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    return simulate_audit_score(
        session,
        audit=audit,
        payload=payload,
        require_baseline=(auth.account.role == "DEALER"),
    )


@tasks_router.get("", response_model=list[CorrectiveTaskDto])
def list_corrective_tasks(
    audit_id: str | None = Query(default=None),
    outlet_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> list[CorrectiveTaskDto]:
    """List corrective tasks strictly filtered by role and tenant access."""
    stmt = select(CorrectiveTask).join(Audit, Audit.audit_id == CorrectiveTask.audit_id)
    if auth.account.role == "DEALER":
        stmt = stmt.where(CorrectiveTask.owner_user_id == auth.account.user_id)
    elif auth.account.role == "AUDITOR":
        stmt = stmt.where(Audit.assigned_auditor_user_id == auth.account.user_id)
    elif auth.account.role != "ADMIN":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Unsupported role.")

    if audit_id:
        stmt = stmt.where(CorrectiveTask.audit_id == audit_id.strip())
    if outlet_id:
        stmt = stmt.where(CorrectiveTask.outlet_id == outlet_id.strip())
    if status_filter:
        stmt = stmt.where(CorrectiveTask.status == status_filter.strip())

    rows = session.execute(stmt.order_by(CorrectiveTask.due_at.asc(), CorrectiveTask.task_id.asc())).scalars().all()
    return [build_task_dto(session, t) for t in rows]


def _load_and_authorize_task(
    session: Session,
    *,
    task_id: str,
    auth: AuthenticatedContext,
    lock: bool = False,
) -> tuple[CorrectiveTask, Audit]:
    stmt = select(CorrectiveTask).where(CorrectiveTask.task_id == task_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    task = session.execute(stmt).scalar_one_or_none()
    if task is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Corrective task not found.")

    audit_stmt = select(Audit).where(Audit.audit_id == task.audit_id)
    if lock:
        audit_stmt = audit_stmt.with_for_update().execution_options(populate_existing=True)
    audit = session.execute(audit_stmt).scalar_one()
    authorize_audit_read(session, audit_id=audit.audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    return task, audit


@tasks_router.get("/{task_id}", response_model=CorrectiveTaskDto)
def get_corrective_task(
    task_id: str,
    response: Response,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> CorrectiveTaskDto:
    """Retrieve a single corrective task and its proof history with strong ETag."""
    task, _audit = _load_and_authorize_task(session, task_id=task_id, auth=auth, lock=False)
    set_etag_header(response, task.revision)
    return build_task_dto(session, task)


@tasks_router.post("/{task_id}/start", response_model=CorrectiveTaskDto)
def start_corrective_task(
    task_id: str,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
):
    """Transition an open corrective task to in_progress (task owner DEALER only)."""
    task, audit = _load_and_authorize_task(session, task_id=task_id, auth=auth, lock=True)
    eligible_dealer = resolve_eligible_task_dealer(session, audit=audit, fresh=True)
    if (
        auth.account.role != "DEALER"
        or task.owner_user_id != auth.account.user_id
        or eligible_dealer is None
        or auth.account.user_id != eligible_dealer.user_id
    ):
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Only the active assigned outlet dealer may start this task.")

    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash({"task_id": task_id, "action": "start"})
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_start",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    verify_revision_precondition(parse_strong_if_match(if_match), task.revision, resource="corrective_task")
    if task.status == "resolved":
        raise ApiError(status.HTTP_409_CONFLICT, "TASK_ALREADY_RESOLVED", "Corrective task is already resolved.")
    if task.status != "open":
        raise ApiError(status.HTTP_409_CONFLICT, "INVALID_STATE_TRANSITION", f"Cannot start task from '{task.status}'.")

    task.status = "in_progress"
    task.revision += 1
    dto = build_task_dto(session, task)
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_start",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_200_OK,
        response_body=dto.model_dump(mode="json"),
    )
    session.commit()
    set_etag_header(response, task.revision)
    return dto


@tasks_router.post(
    "/{task_id}/proof-evidence",
    response_model=UploadedEvidenceB2Dto,
    status_code=status.HTTP_201_CREATED,
)
def upload_task_proof_evidence(
    task_id: str,
    file: UploadFile = File(...),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
    storage: StorageBackend = Depends(get_storage_backend),
) -> UploadedEvidenceB2Dto:
    """Upload a fresh correction_proof photograph without mutating baseline latest_evidence_id."""
    task, audit = _load_and_authorize_task(session, task_id=task_id, auth=auth, lock=True)
    eligible_dealer = resolve_eligible_task_dealer(session, audit=audit, fresh=True)
    if (
        auth.account.role != "DEALER"
        or task.owner_user_id != auth.account.user_id
        or eligible_dealer is None
        or auth.account.user_id != eligible_dealer.user_id
    ):
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Only the active assigned outlet dealer may upload proof photos.")
    if task.status == "resolved":
        raise ApiError(status.HTTP_409_CONFLICT, "TASK_ALREADY_RESOLVED", "Corrective task is already resolved.")

    try:
        raw_bytes = read_bounded_bytes(file.file, settings.max_upload_bytes)
        validated = validate_image_bytes(
            raw_bytes,
            declared_media_type=file.content_type,
            max_upload_bytes=settings.max_upload_bytes,
            max_image_pixels=settings.max_image_pixels,
            allowed_media_types=_B3_ALLOWED_MEDIA_TYPES,
        )
    except ImageValidationError as exc:
        code = "PAYLOAD_TOO_LARGE" if exc.status_code == 413 else ("UNSUPPORTED_MEDIA_TYPE" if exc.status_code == 415 else "VALIDATION_ERROR")
        raise ApiError(exc.status_code, code, exc.detail) from exc

    ar = session.execute(
        select(AuditRule).where(AuditRule.audit_id == task.audit_id, AuditRule.rule_id == task.rule_id).with_for_update()
    ).scalar_one()

    evidence_id = f"ev_{uuid4().hex[:16]}"
    storage_key = f"{evidence_id}{validated.extension}"
    storage.put_bytes(
        storage_key,
        validated.image_bytes,
        content_type=validated.media_type,
        expected_sha256=validated.sha256_hex,
    )
    dhash_hex = compute_dhash_hex(validated.image_bytes)
    warnings = [w.model_dump(mode="json") for w in assess_image_quality(validated.image_bytes, validated.media_type, max_image_pixels=settings.max_image_pixels)]

    ar.last_upload_sequence += 1
    ev = Evidence(
        evidence_id=evidence_id,
        audit_id=task.audit_id,
        rule_id=task.rule_id,
        uploaded_by=auth.account.user_id,
        upload_sequence=ar.last_upload_sequence,
        storage_key=storage_key,
        media_type=validated.media_type,
        byte_size=validated.byte_size,
        sha256_hex=validated.sha256_hex,
        quality_warnings=warnings,
        original_filename=file.filename or f"proof{validated.extension}",
        uploaded_at=datetime.now(timezone.utc),
        evidence_purpose="correction_proof",
        perceptual_hash_hex=dhash_hex,
    )
    session.add(ev)
    session.flush()
    process_evidence_privacy_derivation(session, evidence=ev, raw_bytes=validated.image_bytes, storage=storage)
    detect_and_record_reuse(session, audit=audit, evidence=ev, sha256_hex=validated.sha256_hex, dhash_hex=dhash_hex)
    session.commit()
    return build_uploaded_evidence_dto(ev)


@tasks_router.post("/{task_id}/proof", response_model=CorrectiveTaskDto)
def submit_corrective_proof(
    task_id: str,
    payload: SubmitTaskProofRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
):
    """Submit fresh correction proof evidence for verification (`open|in_progress -> awaiting_verification`)."""
    task, audit = _load_and_authorize_task(session, task_id=task_id, auth=auth, lock=True)
    eligible_dealer = resolve_eligible_task_dealer(session, audit=audit, fresh=True)
    if (
        auth.account.role != "DEALER"
        or task.owner_user_id != auth.account.user_id
        or eligible_dealer is None
        or auth.account.user_id != eligible_dealer.user_id
    ):
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Only the active assigned outlet dealer may submit corrective proof.")

    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash(payload.model_dump())
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_proof",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    verify_revision_precondition(parse_strong_if_match(if_match), task.revision, resource="corrective_task")
    dto, _job_id = submit_task_proof_attempt(
        session,
        task=task,
        audit=audit,
        actor_user_id=auth.account.user_id,
        evidence_ids=payload.evidence_ids,
        note=payload.note,
        max_attempts=settings.worker_max_attempts,
    )
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_proof",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_200_OK,
        response_body=dto.model_dump(mode="json"),
    )
    session.commit()
    set_etag_header(response, task.revision)
    return dto


@tasks_router.post("/{task_id}/decision", response_model=TaskDecisionReceiptDto)
def verify_corrective_proof(
    task_id: str,
    payload: VerifyTaskProofRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
):
    """Accept or reject a pending proof attempt (assigned AUDITOR only; ADMIN forbidden)."""
    task, audit = _load_and_authorize_task(session, task_id=task_id, auth=auth, lock=True)
    if (
        auth.account.role != "AUDITOR"
        or audit.assigned_auditor_user_id != auth.account.user_id
        or audit.outlet.assigned_dealer_user_id == auth.account.user_id
    ):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the active assigned auditor (distinct from submitter) may verify corrective proofs.",
        )

    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash(payload.model_dump())
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_decision",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    verify_revision_precondition(parse_strong_if_match(if_match), task.revision, resource="corrective_task")
    receipt = verify_task_proof_decision(
        session,
        task=task,
        audit=audit,
        actor_user_id=auth.account.user_id,
        proof_id=payload.proof_id,
        decision=payload.decision,
        reason=payload.reason,
    )
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_decision",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_200_OK,
        response_body=receipt.model_dump(mode="json"),
    )
    session.commit()
    set_etag_header(response, task.revision)
    return receipt


@tasks_router.post("/{task_id}/reassign-owner", response_model=CorrectiveTaskDto)
def reassign_corrective_task_owner(
    task_id: str,
    payload: ReassignTaskOwnerRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
):
    """Transfer an unresolved corrective task strictly to the active DEALER currently assigned to its outlet.

    Preserves all historical proofs, decisions, baseline scores, and attribution.
    """
    from auditra.services.audit_lifecycle import record_audit_event
    from auditra.services.notifications import emit_notification

    reason = payload.reason.strip()
    if len(reason) < 3:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            "Reassignment reason must be at least 3 characters.",
        )

    task, audit = _load_and_authorize_task(session, task_id=task_id, auth=auth, lock=True)
    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash(
        {"task_id": task_id, "owner_user_id": payload.owner_user_id.strip(), "reason": reason}
    )
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_reassign_owner",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    verify_revision_precondition(parse_strong_if_match(if_match), task.revision, resource="corrective_task")
    if task.status == "resolved" or audit.status != "correction_open":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            "Only unresolved tasks on correction_open audits may have their owner reassigned.",
        )

    eligible_dealer = resolve_eligible_task_dealer(session, audit=audit, fresh=True)
    if eligible_dealer is None or payload.owner_user_id.strip() != eligible_dealer.user_id:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            "Task owner can only be reassigned to the active DEALER currently assigned to this outlet within the same company.",
        )

    previous_owner = task.owner_user_id
    if previous_owner == eligible_dealer.user_id:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            "Task is already owned by the active assigned outlet dealer.",
        )

    now = datetime.now(timezone.utc)
    task.owner_user_id = eligible_dealer.user_id
    task.revision += 1
    record_audit_event(
        session,
        audit_id=audit.audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type="task_owner_reassigned",
        summary=f"Reassigned corrective task {task.task_id} owner to active outlet dealer.",
        payload={
            "task_id": task.task_id,
            "rule_id": task.rule_id,
            "previous_owner_user_id": previous_owner,
            "new_owner_user_id": eligible_dealer.user_id,
            "reason": reason,
        },
        created_at=now,
    )
    emit_notification(
        session,
        recipient_user_id=eligible_dealer.user_id,
        company_id=audit.company_id,
        audit_id=audit.audit_id,
        task_id=task.task_id,
        event_type="baseline_approved",
        priority="high",
        title=f"Corrective Task Assigned: {task.rule_id}",
        body=f"Task {task.task_id} was reassigned to you for remediation.",
        dedupe_key=f"task_reassign:{task.task_id}:rev{task.revision}:{eligible_dealer.user_id}",
        deep_link=f"/tasks/{task.task_id}",
        created_at=now,
    )
    dto = build_task_dto(session, task)
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="task_reassign_owner",
        resource_id=task_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_200_OK,
        response_body=dto.model_dump(mode="json"),
        now=now,
    )
    session.commit()
    set_etag_header(response, task.revision)
    return dto
