"""Batch 3 audit routes: capture plan, privacy consent, multi-batch uploads, and reuse detection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_request_settings,
    get_storage_backend,
    require_auditor_or_admin_mutation,
    require_csrf_and_origin,
)
from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.models import (
    Audit,
    AuditRule,
    Evidence,
    PrivacyConsent,
    RequiredViewSlot,
    ReuseCandidate,
    Submission,
    SubmissionEvidenceLink,
    UploadBatch,
    UploadIntent,
)
from auditra.schemas.batch3 import (
    CapturePlanDto,
    CapturePlanRuleDto,
    ConsentRecordDto,
    CreateUploadBatchRequest,
    CreateUploadIntentRequest,
    LinkEvidenceViewsRequest,
    PrivacyClearanceRequest,
    PrivacyClearanceStatusDto,
    RecordConsentRequest,
    RequiredViewSlotDto,
    ResolveReuseRequest,
    ReuseCandidateDto,
    SubmissionEvidenceLinkDto,
    UploadBatchDto,
    UploadIntentDto,
)
from auditra.schemas.review import UploadedEvidenceB2Dto
from auditra.services.audit_lifecycle import build_uploaded_evidence_dto, record_audit_event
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
from auditra.services.image_validation import (
    ImageValidationError,
    read_bounded_bytes,
    validate_image_bytes,
)
from auditra.services.privacy_pipeline import (
    MaskRegion,
    build_evidence_privacy_status_dto,
    get_audit_consent_status,
    process_evidence_privacy_derivation,
)
from auditra.services.reuse_detection import compute_dhash_hex, detect_and_record_reuse
from auditra.services.storage import S3CompatibleEvidenceStorage, StorageBackend, StorageError
from auditra.services.vision_boundary import assess_image_quality

audits_b3_router = APIRouter(prefix="/api/v1/audits", tags=["audits-batch3"])

_INTENT_TTL = timedelta(minutes=15)
_B3_ALLOWED_MEDIA_TYPES = frozenset({"image/jpeg", "image/png"})


def _lock_audit_with_access(
    session: Session,
    *,
    audit_id: str,
    auth: AuthenticatedContext,
    require_dealer: bool = False,
) -> Audit:
    """Lock audit FOR UPDATE, then reauthorize caller and tenant scope."""
    audit = session.execute(
        select(Audit)
        .where(Audit.audit_id == audit_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if audit is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit not found.")
    authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    if require_dealer:
        if auth.account.role != "DEALER" or audit.outlet.assigned_dealer_user_id != auth.account.user_id:
            raise ApiError(
                status.HTTP_403_FORBIDDEN,
                "FORBIDDEN",
                "Only the assigned outlet dealer may perform this action.",
            )
    return audit


def _require_writable_draft_audit(audit: Audit) -> None:
    if audit.status not in {"assigned", "in_progress", "retake_requested", "correction_open"}:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Uploads are not permitted while audit is in '{audit.status}' status.",
        )


def _get_or_create_active_draft_submission(session: Session, *, audit: Audit) -> Submission:
    draft = session.execute(
        select(Submission)
        .where(Submission.audit_id == audit.audit_id, Submission.status == "draft")
        .order_by(Submission.submission_version.desc())
        .limit(1)
    ).scalar_one_or_none()
    if draft is not None:
        return draft
    max_ver = (
        session.execute(
            select(Submission.submission_version)
            .where(Submission.audit_id == audit.audit_id)
            .order_by(Submission.submission_version.desc())
            .limit(1)
        ).scalar_one_or_none()
        or 0
    )
    draft = Submission(
        submission_id=f"sub_{uuid4().hex[:16]}",
        audit_id=audit.audit_id,
        submission_version=max_ver + 1,
        submission_type="retake" if audit.status == "retake_requested" else "initial",
        status="draft",
        rule_evidence_map={},
    )
    session.add(draft)
    session.flush()
    return draft


@audits_b3_router.get("/{audit_id}/capture-plan", response_model=CapturePlanDto)
def get_audit_capture_plan(
    audit_id: str,
    response: Response,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> CapturePlanDto:
    """Return Batch 3 capture plan including required view slots and consent state."""
    audit = authorize_audit_read(
        session,
        audit_id=audit_id,
        user_id=auth.account.user_id,
        user_role=auth.account.role,
    )
    set_etag_header(response, audit.revision)
    consent_status = get_audit_consent_status(session, audit_id=audit_id)

    slots = (
        session.execute(
            select(RequiredViewSlot)
            .where(
                RequiredViewSlot.checklist_id == audit.checklist_id,
                RequiredViewSlot.checklist_version == audit.checklist_version,
            )
            .order_by(RequiredViewSlot.display_order.asc(), RequiredViewSlot.view_slot_id.asc())
        )
        .scalars()
        .all()
    )
    slots_by_rule: dict[str, list[RequiredViewSlot]] = {}
    for sl in slots:
        slots_by_rule.setdefault(sl.rule_id, []).append(sl)

    draft = session.execute(
        select(Submission)
        .where(Submission.audit_id == audit_id, Submission.status == "draft")
        .order_by(Submission.submission_version.desc())
        .limit(1)
    ).scalar_one_or_none()
    linked_by_slot: dict[str, list[str]] = {}
    if draft is not None:
        links = (
            session.execute(
                select(SubmissionEvidenceLink).where(SubmissionEvidenceLink.submission_id == draft.submission_id)
            )
            .scalars()
            .all()
        )
        for lk in links:
            linked_by_slot.setdefault(lk.view_slot_id, []).append(lk.evidence_id)

    rules_out: list[CapturePlanRuleDto] = []
    for ar in sorted(audit.audit_rules, key=lambda r: (r.display_order_snapshot, r.rule_id)):
        rule_slots = [
            RequiredViewSlotDto(
                view_slot_id=sl.view_slot_id,
                rule_id=sl.rule_id,
                slot_label=sl.slot_label,
                required_count=sl.required_count,
                display_order=sl.display_order,
                reuse_group=sl.reuse_group,
                linked_evidence_ids=linked_by_slot.get(sl.view_slot_id, []),
            )
            for sl in slots_by_rule.get(ar.rule_id, [])
        ]
        rules_out.append(
            CapturePlanRuleDto(
                rule_id=ar.rule_id,
                title=ar.title_snapshot,
                criterion=ar.criterion_snapshot,
                required_view=ar.required_view_snapshot,
                focus_area_title=ar.focus_area_title_snapshot,
                source_question_id=ar.source_question_id_snapshot,
                verification_mode=ar.verification_mode_snapshot,  # type: ignore[arg-type]
                weight=ar.weight_snapshot,
                severity=ar.severity_snapshot,
                view_slots=rule_slots,
            )
        )

    return CapturePlanDto(
        audit_id=audit.audit_id,
        lifecycle_version=audit.lifecycle_version,
        revision=audit.revision,
        consent_status=consent_status,  # type: ignore[arg-type]
        upload_mode="direct_put" if isinstance(storage, S3CompatibleEvidenceStorage) else "local_multipart",
        rules=rules_out,
    )


@audits_b3_router.post(
    "/{audit_id}/consent",
    response_model=ConsentRecordDto,
    status_code=status.HTTP_201_CREATED,
)
def record_audit_privacy_consent(
    audit_id: str,
    payload: RecordConsentRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
):
    """Record or withdraw external AI processing privacy consent (advances audit.revision)."""
    if auth.account.role not in {"ADMIN", "DEALER"}:
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Only ADMIN or assigned DEALER may manage consent.")
    audit = _lock_audit_with_access(session, audit_id=audit_id, auth=auth, require_dealer=(auth.account.role == "DEALER"))
    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash(payload.model_dump())
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="consent",
        resource_id=audit_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    expected_rev = parse_strong_if_match(if_match)
    verify_revision_precondition(expected_rev, audit.revision, resource="audit")

    now = datetime.now(timezone.utc)
    is_granted = payload.decision == "granted"
    consent = PrivacyConsent(
        consent_id=f"cns_{uuid4().hex[:16]}",
        audit_id=audit_id,
        company_id=audit.company_id,
        granted_by=auth.account.user_id,
        external_processing_consented=is_granted,
        retention_policy_acknowledged=is_granted,
        withdrawn_at=(None if is_granted else now),
        training_export_permitted=False,
        created_at=now,
    )
    session.add(consent)
    audit.revision += 1
    record_audit_event(
        session,
        audit_id=audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type=f"privacy_consent_{payload.decision}",
        summary=f"External processing consent {payload.decision}.",
        payload={"consent_id": consent.consent_id, "consent_version": payload.consent_version},
        created_at=now,
    )
    dto = ConsentRecordDto(
        consent_id=consent.consent_id,
        audit_id=audit_id,
        decision=payload.decision,
        consent_version=payload.consent_version,
        audit_revision=audit.revision,
        recorded_at=now,
    )
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="consent",
        resource_id=audit_id,
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_201_CREATED,
        response_body=dto.model_dump(mode="json"),
        now=now,
    )
    session.commit()
    set_etag_header(response, audit.revision)
    return dto


@audits_b3_router.post(
    "/{audit_id}/upload-batches",
    response_model=UploadBatchDto,
    status_code=status.HTTP_201_CREATED,
)
def create_upload_batch(
    audit_id: str,
    payload: CreateUploadBatchRequest,
    response: Response,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
) -> UploadBatchDto:
    """Create a new 20-image upload batch scoped to an assigned dealer."""
    audit = _lock_audit_with_access(session, audit_id=audit_id, auth=auth, require_dealer=True)
    _require_writable_draft_audit(audit)
    now = datetime.now(timezone.utc)
    draft = _get_or_create_active_draft_submission(session, audit=audit)
    sub_type = "retake" if audit.status == "retake_requested" else ("correction" if payload.purpose == "correction_proof" else "initial")
    batch = UploadBatch(
        batch_id=f"bat_{uuid4().hex[:16]}",
        audit_id=audit_id,
        submission_id=draft.submission_id,
        submission_type=sub_type,
        status="open",
        max_images=20,
        revision=1,
        created_by=auth.account.user_id,
        created_at=now,
    )
    session.add(batch)
    session.commit()
    set_etag_header(response, batch.revision)
    return UploadBatchDto(
        batch_id=batch.batch_id,
        audit_id=audit_id,
        purpose=payload.purpose,
        status=batch.status,
        max_images=batch.max_images,
        committed_count=0,
        revision=batch.revision,
        created_at=batch.created_at,
        intent_ids=[],
    )


@audits_b3_router.get(
    "/{audit_id}/upload-batches/{batch_id}",
    response_model=UploadBatchDto,
)
def get_upload_batch(
    audit_id: str,
    batch_id: str,
    response: Response,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> UploadBatchDto:
    """Retrieve upload batch state, committed count, revision ETag, and issued intents."""
    authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    batch = session.execute(
        select(UploadBatch).where(UploadBatch.batch_id == batch_id, UploadBatch.audit_id == audit_id)
    ).scalar_one_or_none()
    if batch is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Upload batch not found.")
    intent_rows = (
        session.execute(
            select(UploadIntent)
            .where(UploadIntent.batch_id == batch_id)
            .order_by(UploadIntent.created_at.asc())
        )
        .scalars()
        .all()
    )
    committed_cnt = sum(1 for i in intent_rows if i.status == "finalized")
    set_etag_header(response, batch.revision)
    return UploadBatchDto(
        batch_id=batch.batch_id,
        audit_id=audit_id,
        purpose="correction_proof" if batch.submission_type == "correction" else "submission",
        status=batch.status,
        max_images=batch.max_images,
        committed_count=committed_cnt,
        revision=batch.revision,
        created_at=batch.created_at,
        intent_ids=[i.intent_id for i in intent_rows],
    )


@audits_b3_router.post(
    "/{audit_id}/upload-intents",
    response_model=UploadIntentDto,
    status_code=status.HTTP_201_CREATED,
)
def create_upload_intent(
    audit_id: str,
    payload: CreateUploadIntentRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
):
    """Issue a staged upload intent within a batch (enforces <= 20 images/batch and safe renewal)."""
    audit = _lock_audit_with_access(session, audit_id=audit_id, auth=auth, require_dealer=True)
    _require_writable_draft_audit(audit)

    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash(payload.model_dump())
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="upload_intent",
        resource_id=f"{audit_id}:{payload.batch_id}",
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    batch = session.execute(
        select(UploadBatch)
        .where(UploadBatch.batch_id == payload.batch_id, UploadBatch.audit_id == audit_id)
        .with_for_update()
    ).scalar_one_or_none()
    if batch is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Upload batch not found.")
    verify_revision_precondition(payload.batch_revision, batch.revision, resource="upload_batch")

    if batch.status != "open":
        raise ApiError(status.HTTP_409_CONFLICT, "CONFLICT", f"Upload batch is '{batch.status}'.")

    rule = session.get(AuditRule, (audit_id, payload.rule_id))
    if rule is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Audit rule not found.")
    if payload.view_slot_id is not None:
        slot = session.get(RequiredViewSlot, payload.view_slot_id)
        if slot is None or slot.rule_id != payload.rule_id:
            raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "View slot not found for rule.")

    if payload.supersedes_intent_id:
        old_intent = session.execute(
            select(UploadIntent)
            .where(UploadIntent.intent_id == payload.supersedes_intent_id, UploadIntent.batch_id == batch.batch_id)
            .with_for_update()
        ).scalar_one_or_none()
        if old_intent is None:
            raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Superseded upload intent not found.")
        if old_intent.status == "finalized":
            raise ApiError(status.HTTP_409_CONFLICT, "CONFLICT", "Cannot renew an already finalized upload intent.")
        old_intent.status = "expired"
        session.flush()
    else:
        open_or_done = (
            session.execute(
                select(UploadIntent).where(
                    UploadIntent.batch_id == batch.batch_id,
                    UploadIntent.status.in_(("issued", "finalized")),
                )
            )
            .scalars()
            .all()
        )
        if len(open_or_done) >= batch.max_images:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "BATCH_IMAGE_LIMIT_EXCEEDED",
                f"Upload batch allows at most {batch.max_images} unique images.",
            )

    ext = ".jpg" if payload.declared_media_type == "image/jpeg" else ".png"
    intent_id = f"int_{uuid4().hex[:16]}"
    staging_key: str | None = None
    upload_url: str | None = None
    req_headers: dict[str, str] = {}

    if payload.upload_mode == "direct_put":
        staging_key = f"stg_{intent_id}{ext}"
        if isinstance(storage, S3CompatibleEvidenceStorage):
            upload_url, req_headers = storage.create_presigned_put_url(
                staging_key,
                content_type=payload.declared_media_type,
                expires_in_seconds=int(_INTENT_TTL.total_seconds()),
            )
        else:
            upload_url = f"/api/v1/audits/{audit_id}/upload-intents/{intent_id}/finalize"
            req_headers = {"Content-Type": payload.declared_media_type}

    now = datetime.now(timezone.utc)
    expires_at = now + _INTENT_TTL
    intent = UploadIntent(
        intent_id=intent_id,
        batch_id=batch.batch_id,
        audit_id=audit_id,
        rule_id=payload.rule_id,
        view_slot_id=payload.view_slot_id,
        company_id=audit.company_id,
        uploaded_by=auth.account.user_id,
        upload_mode=payload.upload_mode,
        declared_media_type=payload.declared_media_type,
        declared_byte_size=payload.declared_byte_size,
        declared_sha256_hex=payload.declared_sha256_hex.lower(),
        staging_storage_key=staging_key,
        status="issued",
        expires_at=expires_at,
        supersedes_intent_id=payload.supersedes_intent_id,
        created_at=now,
    )
    session.add(intent)
    batch.revision += 1
    dto = UploadIntentDto(
        intent_id=intent_id,
        batch_id=batch.batch_id,
        batch_revision=batch.revision,
        audit_id=audit_id,
        rule_id=payload.rule_id,
        view_slot_id=payload.view_slot_id,
        upload_mode=payload.upload_mode,
        upload_url=upload_url,
        required_headers=req_headers,
        expires_at=expires_at,
        status="issued",
        finalized_evidence_id=None,
    )
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="upload_intent",
        resource_id=f"{audit_id}:{payload.batch_id}",
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_201_CREATED,
        response_body=dto.model_dump(mode="json"),
        now=now,
    )
    session.commit()
    set_etag_header(response, batch.revision)
    return dto


@audits_b3_router.post(
    "/{audit_id}/upload-intents/{intent_id}/finalize",
    response_model=UploadedEvidenceB2Dto,
    status_code=status.HTTP_201_CREATED,
)
def finalize_upload_intent(
    audit_id: str,
    intent_id: str,
    request: Request,
    file: UploadFile | None = File(default=None),
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
    storage: StorageBackend = Depends(get_storage_backend),
):
    """Validate uploaded bytes (magic, Pillow full decode, 25MP, 10MiB), detect reuse, strip EXIF, commit Evidence."""
    audit = _lock_audit_with_access(session, audit_id=audit_id, auth=auth, require_dealer=True)
    _require_writable_draft_audit(audit)

    idem_key = require_idempotency_key(idempotency_key)
    req_hash = canonical_request_hash({"intent_id": intent_id, "audit_id": audit_id})
    replay = lookup_idempotency_replay(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="finalize_intent",
        resource_id=f"{audit_id}:{intent_id}",
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
    )
    if replay is not None:
        return replay

    intent = session.execute(
        select(UploadIntent)
        .where(UploadIntent.intent_id == intent_id, UploadIntent.audit_id == audit_id)
        .with_for_update()
    ).scalar_one_or_none()
    if intent is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Upload intent not found.")

    batch = session.execute(
        select(UploadBatch).where(UploadBatch.batch_id == intent.batch_id).with_for_update()
    ).scalar_one()

    if if_match is not None:
        verify_revision_precondition(parse_strong_if_match(if_match), batch.revision, resource="upload_batch")

    now = datetime.now(timezone.utc)
    exp = intent.expires_at if intent.expires_at.tzinfo else intent.expires_at.replace(tzinfo=timezone.utc)
    if intent.status == "expired" or exp <= now:
        intent.status = "expired"
        session.commit()
        raise ApiError(status.HTTP_410_GONE, "UPLOAD_INTENT_EXPIRED", "Upload intent has expired; issue a renewal intent.")
    if intent.status != "issued":
        raise ApiError(status.HTTP_409_CONFLICT, "CONFLICT", f"Upload intent is already '{intent.status}'.")

    if file is not None:
        try:
            raw_bytes = read_bounded_bytes(file.file, settings.max_upload_bytes)
        except ImageValidationError as exc:
            raise ApiError(exc.status_code, "PAYLOAD_TOO_LARGE" if exc.status_code == 413 else "VALIDATION_ERROR", exc.detail) from exc
        declared_type = file.content_type or intent.declared_media_type
    elif intent.staging_storage_key:
        try:
            raw_bytes = storage.get_bytes(intent.staging_storage_key)
        except StorageError as exc:
            raise ApiError(status.HTTP_404_NOT_FOUND, "STAGED_OBJECT_MISSING", str(exc)) from exc
        declared_type = intent.declared_media_type
    else:
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", "Image file multipart upload is required.")

    try:
        validated = validate_image_bytes(
            raw_bytes,
            declared_media_type=declared_type,
            max_upload_bytes=settings.max_upload_bytes,
            max_image_pixels=settings.max_image_pixels,
            allowed_media_types=_B3_ALLOWED_MEDIA_TYPES,
        )
    except ImageValidationError as exc:
        code = "PAYLOAD_TOO_LARGE" if exc.status_code == 413 else ("UNSUPPORTED_MEDIA_TYPE" if exc.status_code == 415 else "VALIDATION_ERROR")
        raise ApiError(exc.status_code, code, exc.detail) from exc

    if validated.sha256_hex != intent.declared_sha256_hex:
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "SHA256_MISMATCH", "Uploaded image SHA-256 does not match declared digest.")

    ar = session.execute(
        select(AuditRule)
        .where(AuditRule.audit_id == audit_id, AuditRule.rule_id == intent.rule_id)
        .with_for_update()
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
        audit_id=audit_id,
        rule_id=intent.rule_id,
        uploaded_by=auth.account.user_id,
        upload_sequence=ar.last_upload_sequence,
        storage_key=storage_key,
        media_type=validated.media_type,
        byte_size=validated.byte_size,
        sha256_hex=validated.sha256_hex,
        quality_warnings=warnings,
        original_filename=file.filename if file else f"staged{validated.extension}",
        uploaded_at=now,
        evidence_purpose="correction_proof" if batch.submission_type == "correction" else "submission",
        batch_id=batch.batch_id,
        intent_id=intent.intent_id,
        perceptual_hash_hex=dhash_hex,
    )
    session.add(ev)
    session.flush()

    if ev.evidence_purpose == "submission":
        ar.latest_evidence_id = evidence_id

    process_evidence_privacy_derivation(session, evidence=ev, raw_bytes=validated.image_bytes, storage=storage)
    detect_and_record_reuse(session, audit=audit, evidence=ev, sha256_hex=validated.sha256_hex, dhash_hex=dhash_hex)

    intent.status = "finalized"
    intent.finalized_evidence_id = evidence_id
    batch.revision += 1

    if ev.evidence_purpose == "submission":
        draft = _get_or_create_active_draft_submission(session, audit=audit)
        current_map = dict(draft.rule_evidence_map or {})
        rule_list = list(current_map.get(intent.rule_id, []))
        if evidence_id not in rule_list:
            rule_list.append(evidence_id)
        current_map[intent.rule_id] = rule_list
        draft.rule_evidence_map = current_map
        if intent.view_slot_id:
            session.add(
                SubmissionEvidenceLink(
                    link_id=f"lnk_{uuid4().hex[:16]}",
                    submission_id=draft.submission_id,
                    audit_id=audit_id,
                    rule_id=intent.rule_id,
                    view_slot_id=intent.view_slot_id,
                    evidence_id=evidence_id,
                )
            )
        if audit.status == "assigned":
            audit.status = "in_progress"

    if intent.staging_storage_key:
        storage.delete_if_exists(intent.staging_storage_key)

    dto = build_uploaded_evidence_dto(ev)
    save_idempotency_record(
        session,
        company_id=audit.company_id,
        actor_user_id=auth.account.user_id,
        endpoint_key="finalize_intent",
        resource_id=f"{audit_id}:{intent_id}",
        idempotency_key=idem_key,
        request_fingerprint=req_hash,
        response_status=status.HTTP_201_CREATED,
        response_body=dto.model_dump(mode="json"),
        now=now,
    )
    session.commit()
    return dto


@audits_b3_router.post(
    "/{audit_id}/evidence/{evidence_id}/link-views",
    response_model=list[SubmissionEvidenceLinkDto],
)
def link_evidence_to_view_slots(
    audit_id: str,
    evidence_id: str,
    payload: LinkEvidenceViewsRequest,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
) -> list[SubmissionEvidenceLinkDto]:
    """Attach one uploaded photograph to multiple required view slots without re-uploading."""
    audit = _lock_audit_with_access(session, audit_id=audit_id, auth=auth, require_dealer=True)
    _require_writable_draft_audit(audit)

    ev = session.get(Evidence, evidence_id)
    if ev is None or ev.audit_id != audit_id or ev.rule_id != payload.rule_id:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Evidence not found for rule.")

    draft = _get_or_create_active_draft_submission(session, audit=audit)
    created: list[SubmissionEvidenceLinkDto] = []
    for slot_id in payload.view_slot_ids:
        slot = session.get(RequiredViewSlot, slot_id)
        if slot is None or slot.rule_id != payload.rule_id:
            raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", f"View slot '{slot_id}' not found for rule.")
        existing = session.execute(
            select(SubmissionEvidenceLink).where(
                SubmissionEvidenceLink.submission_id == draft.submission_id,
                SubmissionEvidenceLink.rule_id == payload.rule_id,
                SubmissionEvidenceLink.view_slot_id == slot_id,
                SubmissionEvidenceLink.evidence_id == evidence_id,
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = SubmissionEvidenceLink(
                link_id=f"lnk_{uuid4().hex[:16]}",
                submission_id=draft.submission_id,
                audit_id=audit_id,
                rule_id=payload.rule_id,
                view_slot_id=slot_id,
                evidence_id=evidence_id,
            )
            session.add(existing)
            session.flush()
        created.append(
            SubmissionEvidenceLinkDto(
                link_id=existing.link_id,
                rule_id=existing.rule_id,
                view_slot_id=existing.view_slot_id,
                evidence_id=existing.evidence_id,
            )
        )
    session.commit()
    return created


@audits_b3_router.delete(
    "/{audit_id}/draft/evidence/{evidence_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def unlink_draft_evidence(
    audit_id: str,
    evidence_id: str,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
) -> Response:
    """Remove an unsubmitted evidence reference from the active draft without erasing submitted history."""
    audit = _lock_audit_with_access(session, audit_id=audit_id, auth=auth, require_dealer=True)
    _require_writable_draft_audit(audit)

    draft = _get_or_create_active_draft_submission(session, audit=audit)
    links = (
        session.execute(
            select(SubmissionEvidenceLink).where(
                SubmissionEvidenceLink.submission_id == draft.submission_id,
                SubmissionEvidenceLink.evidence_id == evidence_id,
            )
        )
        .scalars()
        .all()
    )
    for lk in links:
        session.delete(lk)

    cur_map = dict(draft.rule_evidence_map or {})
    changed = False
    for rid, eids in list(cur_map.items()):
        if isinstance(eids, list) and evidence_id in eids:
            cur_map[rid] = [x for x in eids if x != evidence_id]
            changed = True
    if changed:
        draft.rule_evidence_map = cur_map
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@audits_b3_router.get("/{audit_id}/reuse-candidates", response_model=list[ReuseCandidateDto])
def list_reuse_candidates(
    audit_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> list[ReuseCandidateDto]:
    """List suspected reused images flagged for auditor/admin verification."""
    if auth.account.role == "DEALER":
        raise ApiError(status.HTTP_403_FORBIDDEN, "FORBIDDEN", "Dealers cannot access internal reuse diagnostics.")
    authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    rows = (
        session.execute(
            select(ReuseCandidate)
            .where(ReuseCandidate.audit_id == audit_id)
            .order_by(ReuseCandidate.hamming_distance.asc(), ReuseCandidate.created_at.asc())
        )
        .scalars()
        .all()
    )
    return [
        ReuseCandidateDto(
            candidate_id=c.candidate_id,
            audit_id=c.audit_id,
            rule_id=c.rule_id,
            evidence_id=c.evidence_id,
            matched_evidence_id=c.matched_evidence_id,
            same_outlet=c.same_outlet,
            method=c.method,
            hamming_distance=c.hamming_distance,
            disposition=c.disposition,  # type: ignore[arg-type]
            reviewed_by=c.reviewed_by,
            disposition_note=c.disposition_note,
        )
        for c in rows
    ]


@audits_b3_router.post(
    "/{audit_id}/reuse-candidates/{candidate_id}/disposition",
    response_model=ReuseCandidateDto,
)
def resolve_reuse_candidate(
    audit_id: str,
    candidate_id: str,
    payload: ResolveReuseRequest,
    auth: AuthenticatedContext = Depends(require_auditor_or_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ReuseCandidateDto:
    """Confirm image reuse or clear false positive."""
    authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    cand = session.execute(
        select(ReuseCandidate).where(ReuseCandidate.candidate_id == candidate_id, ReuseCandidate.audit_id == audit_id)
    ).scalar_one_or_none()
    if cand is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Reuse candidate not found.")
    cand.disposition = payload.disposition
    cand.reviewed_by = auth.account.user_id
    cand.disposition_note = payload.disposition_note
    cand.reviewed_at = datetime.now(timezone.utc)
    session.commit()
    return ReuseCandidateDto(
        candidate_id=cand.candidate_id,
        audit_id=cand.audit_id,
        rule_id=cand.rule_id,
        evidence_id=cand.evidence_id,
        matched_evidence_id=cand.matched_evidence_id,
        same_outlet=cand.same_outlet,
        method=cand.method,
        hamming_distance=cand.hamming_distance,
        disposition=cand.disposition,  # type: ignore[arg-type]
        reviewed_by=cand.reviewed_by,
        disposition_note=cand.disposition_note,
    )


@audits_b3_router.get(
    "/{audit_id}/evidence/{evidence_id}/privacy",
    response_model=PrivacyClearanceStatusDto,
)
def get_evidence_privacy_status(
    audit_id: str,
    evidence_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
) -> PrivacyClearanceStatusDto:
    """Return latest privacy derivation status and redaction regions (AUDITOR/ADMIN only)."""
    if auth.account.role == "DEALER":
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Dealers cannot access internal privacy clearance diagnostics.",
        )
    authorize_audit_read(session, audit_id=audit_id, user_id=auth.account.user_id, user_role=auth.account.role)
    ev = session.get(Evidence, evidence_id)
    if ev is None or ev.audit_id != audit_id:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Evidence not found for audit.")
    return build_evidence_privacy_status_dto(session, evidence=ev)


@audits_b3_router.post(
    "/{audit_id}/evidence/{evidence_id}/privacy-clearance",
    response_model=PrivacyClearanceStatusDto,
)
def record_evidence_privacy_clearance(
    audit_id: str,
    evidence_id: str,
    payload: PrivacyClearanceRequest,
    auth: AuthenticatedContext = Depends(require_csrf_and_origin),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> PrivacyClearanceStatusDto:
    """Record assigned auditor local redaction masks, explicit clearance, or manual-only withhold."""
    audit = _lock_audit_with_access(session, audit_id=audit_id, auth=auth, require_dealer=False)
    if (
        auth.account.role != "AUDITOR"
        or audit.assigned_auditor_user_id != auth.account.user_id
        or audit.outlet.assigned_dealer_user_id == auth.account.user_id
    ):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Only the active assigned auditor (distinct from submitter) may clear or mask evidence.",
        )
    if audit.status in {"closed", "superseded", "review_completed"}:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INVALID_STATE_TRANSITION",
            f"Privacy clearance cannot be modified while audit is in '{audit.status}' status.",
        )

    ev = session.get(Evidence, evidence_id)
    if ev is None or ev.audit_id != audit_id:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Evidence not found for audit.")

    reason = payload.reason.strip()
    regions: list[MaskRegion] = []
    if payload.decision == "clear_with_masks":
        if not payload.mask_regions:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "VALIDATION_ERROR",
                "At least one redaction rectangle is required for clear_with_masks.",
            )
        for reg in payload.mask_regions:
            mr = MaskRegion(
                x_min=reg.x_min,
                y_min=reg.y_min,
                x_max=reg.x_max,
                y_max=reg.y_max,
                reason=reg.reason,
            )
            try:
                mr.validate()
            except ValueError as exc:
                raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "VALIDATION_ERROR", str(exc)) from exc
            regions.append(mr)
    elif payload.decision in {"clear_no_mask", "withhold_manual"} and not reason:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            f"A reason is required for '{payload.decision}'.",
        )

    try:
        raw_bytes = storage.get_bytes(ev.storage_key, expected_sha256=ev.sha256_hex)
    except StorageError as exc:
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Original evidence file could not be read for local redaction.",
        ) from exc

    result = process_evidence_privacy_derivation(
        session,
        evidence=ev,
        raw_bytes=raw_bytes,
        storage=storage,
        mask_regions=regions,
        explicit_clearance=(payload.decision in {"clear_no_mask", "clear_with_masks"}),
        cleared_by_user_id=auth.account.user_id,
        reviewer_role=auth.account.role,
        clearance_decision=payload.decision,
        clearance_note=reason or None,
    )
    record_audit_event(
        session,
        audit_id=audit_id,
        actor_user_id=auth.account.user_id,
        actor_role=auth.account.role,
        event_type="privacy_clearance_recorded",
        summary=f"Recorded privacy clearance '{payload.decision}' for {evidence_id}.",
        payload={
            "evidence_id": evidence_id,
            "decision": payload.decision,
            "disposition": result.privacy_disposition,
            "mask_count": result.masked_region_count,
            "derived_sha256_hex": result.derived_sha256_hex,
        },
    )
    session.commit()
    return build_evidence_privacy_status_dto(session, evidence=ev)
