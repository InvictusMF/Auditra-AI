"""Administrative checklist management, immutable publication, cloning, and private reference images."""

from __future__ import annotations

import math
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, Response, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from auditra.api.dependencies import (
    AuthenticatedContext,
    get_authenticated_context,
    get_db_session,
    get_request_settings,
    get_storage_backend,
    require_admin,
    require_admin_mutation,
)
from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.models import (
    Audit,
    AuditRule,
    Checklist,
    ChecklistGroup,
    ChecklistRule,
    FocusArea,
    Outlet,
    ReferenceImage,
    RequiredViewSlot,
)
from auditra.schemas.admin import (
    ChecklistDto,
    ChecklistRuleDto,
    ChecklistVersionDto,
    CloneChecklistVersionRequest,
    CreateChecklistDraftRequest,
    CreateChecklistRuleRequest,
    PaginatedResponse,
    ReferenceImageUploadResponse,
    ReorderChecklistRulesRequest,
    UpdateChecklistDraftRequest,
    UpdateChecklistRuleRequest,
)
from auditra.schemas.batch3 import (
    ChecklistImportPreviewDto,
    ChecklistImportResultDto,
    ChecklistVersionDiffDto,
    PrivacyClearanceRequest,
    PrivacyClearanceStatusDto,
    ReferenceApprovalRequest,
    UpdateRuleAnswerTypeRequest,
)
from auditra.services.auth import utc_now
from auditra.services.batch3_common import (
    parse_strong_if_match,
    set_etag_header,
    verify_revision_precondition,
)
from auditra.services.checklist_import import (
    MAX_CHECKLIST_XLSX_BYTES,
    commit_checklist_import,
    diff_checklist_versions,
    parse_checklist_xlsx,
)
from auditra.services.image_validation import (
    ImageValidationError,
    read_bounded_bytes,
    validate_image_bytes,
)
from auditra.services.storage import StorageBackend, StorageError

admin_checklists_router = APIRouter(
    prefix="/api/v1/admin/checklists",
    tags=["admin-checklists"],
)
reference_images_router = APIRouter(
    prefix="/api/v1/reference-images",
    tags=["reference-images"],
)

_B2_ALLOWED_MEDIA_TYPES = frozenset({"image/jpeg", "image/png"})
_MULTIPART_HEADER_MARGIN_BYTES = 64 * 1024


def _build_rule_dto(rule: ChecklistRule) -> ChecklistRuleDto:
    return ChecklistRuleDto(
        rule_id=rule.rule_id,
        title=rule.title,
        category=rule.category,
        criterion=rule.criterion,
        required_view=rule.required_view,
        weight=rule.weight,
        severity=rule.severity,  # type: ignore[arg-type]
        na_eligible=rule.na_eligible,
        reference_image_required=rule.reference_image_required,
        reference_image_id=rule.reference_image_id,
        reference_image_url=(
            f"/api/v1/reference-images/{rule.reference_image_id}/file"
            if rule.reference_image_id
            else None
        ),
        display_order=rule.display_order,
        latest_evidence_id=None,
        verification_mode=getattr(rule, "verification_mode", "visual_only") or "visual_only",
        answer_type_status=getattr(rule, "answer_type_status", "confirmed") or "confirmed",
        source_question_id=getattr(rule, "source_question_id", None),
        stable_key=getattr(rule, "stable_key", None),
        focus_area_id=getattr(rule, "focus_area_id", None),
        retake_guidance=getattr(rule, "retake_guidance", None),
        subject_linkage=getattr(rule, "subject_linkage", None),
        reference_approved_by=getattr(rule, "reference_approved_by", None),
        reference_approved_at=getattr(rule, "reference_approved_at", None),
    )


def _build_version_dto(checklist: Checklist) -> ChecklistVersionDto:
    sorted_rules = sorted(
        checklist.rules,
        key=lambda r: (r.display_order, r.rule_id),
    )
    return ChecklistVersionDto(
        checklist_id=checklist.checklist_id,
        version=checklist.version,
        title=checklist.title,
        description=checklist.description,
        status=checklist.status,  # type: ignore[arg-type]
        revision=getattr(checklist, "revision", 1) or 1,
        source_kind=getattr(checklist, "source_kind", "manual") or "manual",
        source_fingerprint=getattr(checklist, "source_fingerprint", None),
        published_at=checklist.published_at,
        created_by=checklist.created_by,
        created_at=checklist.created_at,
        rules=[_build_rule_dto(r) for r in sorted_rules],
    )


def _get_version_or_404(
    session: Session,
    *,
    checklist_id: str,
    version: str,
) -> Checklist:
    row = (
        session.execute(
            select(Checklist)
            .options(joinedload(Checklist.rules))
            .where(
                Checklist.checklist_id == checklist_id,
                Checklist.version == version,
            )
        )
        .unique()
        .scalar_one_or_none()
    )
    if row is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "NOT_FOUND",
            "Checklist version not found.",
        )
    return row


def _require_draft(checklist: Checklist) -> None:
    if checklist.status == "published":
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CHECKLIST_IMMUTABLE",
            "Published checklist versions are immutable. Clone into a new draft version to make changes.",
        )


@admin_checklists_router.get("", response_model=PaginatedResponse[ChecklistDto])
def list_checklists(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, max_length=200),
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> PaginatedResponse[ChecklistDto]:
    """List checklists grouped across their versions."""
    stmt = select(Checklist).options(joinedload(Checklist.rules))
    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Checklist.checklist_id).like(pattern),
                func.lower(Checklist.title).like(pattern),
            )
        )

    rows = (
        session.execute(stmt.order_by(Checklist.created_at.desc(), Checklist.version.desc()))
        .unique()
        .scalars()
        .all()
    )

    grouped: dict[str, list[Checklist]] = {}
    for row in rows:
        grouped.setdefault(row.checklist_id, []).append(row)

    all_items: list[ChecklistDto] = []
    for cid, versions in grouped.items():
        versions_sorted = sorted(
            versions,
            key=lambda v: (v.created_at, v.version),
            reverse=True,
        )
        latest = versions_sorted[0]
        all_items.append(
            ChecklistDto(
                checklist_id=cid,
                title=latest.title,
                description=latest.description,
                latest_version=latest.version,
                versions=[_build_version_dto(v) for v in versions_sorted],
            )
        )

    total = len(all_items)
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    start = (page - 1) * page_size
    return PaginatedResponse[ChecklistDto](
        items=all_items[start : start + page_size],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@admin_checklists_router.post(
    "",
    response_model=ChecklistVersionDto,
    status_code=status.HTTP_201_CREATED,
)
def create_checklist_draft(
    payload: CreateChecklistDraftRequest,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistVersionDto:
    """Create a new draft checklist version."""
    checklist_id = (
        payload.checklist_id.strip()
        if payload.checklist_id and payload.checklist_id.strip()
        else f"chk_{uuid4().hex[:10]}"
    )
    version = payload.version.strip()
    title = " ".join(payload.title.split())
    if not title or not version:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Checklist title and version are required.",
        )

    existing = session.get(Checklist, (checklist_id, version))
    if existing is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            f"Checklist '{checklist_id}' version '{version}' already exists.",
        )

    checklist = Checklist(
        checklist_id=checklist_id,
        version=version,
        title=title,
        description=payload.description.strip() if payload.description else None,
        status="draft",
        published_at=None,
        created_by=auth.account.user_id,
    )
    session.add(checklist)
    session.commit()
    loaded = _get_version_or_404(
        session, checklist_id=checklist_id, version=version
    )
    return _build_version_dto(loaded)


@admin_checklists_router.get(
    "/{checklist_id}/versions/{version}",
    response_model=ChecklistVersionDto,
)
def get_checklist_version(
    checklist_id: str,
    version: str,
    response: Response,
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> ChecklistVersionDto:
    """Inspect a specific checklist version and its ordered rules with strong revision ETag."""
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    set_etag_header(response, getattr(loaded, "revision", 1) or 1)
    return _build_version_dto(loaded)


@admin_checklists_router.patch(
    "/{checklist_id}/versions/{version}",
    response_model=ChecklistVersionDto,
)
def update_checklist_draft(
    checklist_id: str,
    version: str,
    payload: UpdateChecklistDraftRequest,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistVersionDto:
    """Update draft checklist metadata; reject published versions."""
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)

    cleaned_title = " ".join(payload.title.split())
    if not cleaned_title:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "Checklist title cannot be empty.",
        )
    loaded.title = cleaned_title
    loaded.description = payload.description.strip() if payload.description else None
    session.commit()
    return _build_version_dto(_get_version_or_404(session, checklist_id=checklist_id, version=version))


@admin_checklists_router.post(
    "/{checklist_id}/versions/{version}/rules",
    response_model=ChecklistRuleDto,
    status_code=status.HTTP_201_CREATED,
)
def add_draft_rule(
    checklist_id: str,
    version: str,
    payload: CreateChecklistRuleRequest,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistRuleDto:
    """Add a rule to a draft checklist version."""
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)

    rule_id = payload.rule_id.strip()
    if session.get(ChecklistRule, (checklist_id, version, rule_id)) is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            f"Rule '{rule_id}' already exists in this checklist version.",
        )
    if payload.reference_image_id is not None:
        if session.get(ReferenceImage, payload.reference_image_id) is None:
            raise ApiError(
                status.HTTP_404_NOT_FOUND,
                "NOT_FOUND",
                "Referenced reference_image_id was not found.",
            )

    rule = ChecklistRule(
        checklist_id=checklist_id,
        version=version,
        rule_id=rule_id,
        title=payload.title.strip(),
        category=payload.category.strip(),
        criterion=payload.criterion.strip(),
        required_view=payload.required_view.strip(),
        evidence_required=True,
        weight=payload.weight,
        severity=payload.severity,
        na_eligible=payload.na_eligible,
        reference_image_required=payload.reference_image_required,
        reference_image_id=payload.reference_image_id,
        display_order=payload.display_order,
    )
    session.add(rule)
    session.commit()
    session.refresh(rule)
    return _build_rule_dto(rule)


@admin_checklists_router.patch(
    "/{checklist_id}/versions/{version}/rules/{rule_id}",
    response_model=ChecklistRuleDto,
)
def update_draft_rule(
    checklist_id: str,
    version: str,
    rule_id: str,
    payload: UpdateChecklistRuleRequest,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistRuleDto:
    """Edit a rule on a draft checklist version."""
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)

    rule = session.get(ChecklistRule, (checklist_id, version, rule_id))
    if rule is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Checklist rule not found.")

    if payload.title is not None:
        rule.title = payload.title.strip()
    if payload.category is not None:
        rule.category = payload.category.strip()
    if payload.criterion is not None:
        rule.criterion = payload.criterion.strip()
    if payload.required_view is not None:
        rule.required_view = payload.required_view.strip()
    if payload.weight is not None:
        rule.weight = payload.weight
    if payload.severity is not None:
        rule.severity = payload.severity
    if payload.na_eligible is not None:
        rule.na_eligible = payload.na_eligible
    if payload.reference_image_required is not None:
        rule.reference_image_required = payload.reference_image_required
    if "reference_image_id" in payload.model_fields_set:
        if payload.reference_image_id is not None:
            if session.get(ReferenceImage, payload.reference_image_id) is None:
                raise ApiError(
                    status.HTTP_404_NOT_FOUND,
                    "NOT_FOUND",
                    "Referenced reference_image_id was not found.",
                )
        rule.reference_image_id = payload.reference_image_id
    if payload.display_order is not None:
        rule.display_order = payload.display_order

    session.commit()
    session.refresh(rule)
    return _build_rule_dto(rule)


@admin_checklists_router.delete(
    "/{checklist_id}/versions/{version}/rules/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_draft_rule(
    checklist_id: str,
    version: str,
    rule_id: str,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> Response:
    """Remove a rule from a draft checklist version."""
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)

    rule = session.get(ChecklistRule, (checklist_id, version, rule_id))
    if rule is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Checklist rule not found.")
    session.delete(rule)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_checklists_router.post(
    "/{checklist_id}/versions/{version}/rules/reorder",
    response_model=ChecklistVersionDto,
)
def reorder_draft_rules(
    checklist_id: str,
    version: str,
    payload: ReorderChecklistRulesRequest,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistVersionDto:
    """Reorder rules on a draft checklist version."""
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)

    existing_ids = {r.rule_id for r in loaded.rules}
    if len(payload.rule_ids) != len(existing_ids) or set(payload.rule_ids) != existing_ids:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "rule_ids must contain every rule in the draft checklist version exactly once.",
        )

    rule_map = {r.rule_id: r for r in loaded.rules}
    for idx, rid in enumerate(payload.rule_ids, start=1):
        rule_map[rid].display_order = idx
    session.commit()
    return _build_version_dto(_get_version_or_404(session, checklist_id=checklist_id, version=version))


@admin_checklists_router.post(
    "/{checklist_id}/versions/{version}/rules/{rule_id}/reference-image",
    response_model=ReferenceImageUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_rule_reference_image(
    checklist_id: str,
    version: str,
    rule_id: str,
    request: Request,
    file: UploadFile = File(...),
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
    storage: StorageBackend = Depends(get_storage_backend),
) -> ReferenceImageUploadResponse:
    """Upload a private JPEG/PNG reference image for a draft checklist rule."""
    try:
        loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
        _require_draft(loaded)
        rule = session.get(ChecklistRule, (checklist_id, version, rule_id))
        if rule is None:
            raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Checklist rule not found.")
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
                allowed_media_types=_B2_ALLOWED_MEDIA_TYPES,  # type: ignore[arg-type]
            )
        except ImageValidationError as exc:
            code = "PAYLOAD_TOO_LARGE" if exc.status_code == 413 else (
                "UNSUPPORTED_MEDIA_TYPE" if exc.status_code == 415 else "INVALID_IMAGE"
            )
            raise ApiError(exc.status_code, code, exc.detail) from exc
    finally:
        file.file.close()

    ref_id = f"ref_{uuid4().hex[:14]}"
    storage_key = f"{ref_id}{validated.extension}"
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
            "Unable to store reference image.",
        ) from exc

    try:
        rule_row = session.get(ChecklistRule, (checklist_id, version, rule_id))
        if rule_row is None:
            raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Checklist rule not found.")
        ref_row = ReferenceImage(
            reference_image_id=ref_id,
            storage_key=storage_key,
            media_type=validated.media_type,
            byte_size=validated.byte_size,
            sha256_hex=validated.sha256_hex,
            uploaded_by=auth.account.user_id,
        )
        session.add(ref_row)
        session.flush()
        rule_row.reference_image_id = ref_id
        session.commit()
    except Exception:
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise

    return ReferenceImageUploadResponse(
        reference_image_id=ref_id,
        media_type=validated.media_type,
        byte_size=validated.byte_size,
        sha256_hex=validated.sha256_hex,
        private_url=f"/api/v1/reference-images/{ref_id}/file",
    )


@admin_checklists_router.post(
    "/{checklist_id}/versions/{version}/publish",
    response_model=ChecklistVersionDto,
)
def publish_checklist_version(
    checklist_id: str,
    version: str,
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistVersionDto:
    """Validate and immutably publish a draft checklist version."""
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)

    if not loaded.rules:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CHECKLIST_VALIDATION_FAILED",
            "Checklist version must have at least one rule before publishing.",
        )

    unresolved_modes = [
        r.rule_id for r in loaded.rules if r.answer_type_status == "needs_human_confirmation"
    ]
    if unresolved_modes:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "UNRESOLVED_ANSWER_TYPE",
            "Checklist contains rules with unconfirmed answer types.",
            details={"rule_ids": unresolved_modes},
        )

    for rule in loaded.rules:
        if rule.reference_image_required:
            has_ref = bool(rule.reference_image_id) and session.get(ReferenceImage, rule.reference_image_id) is not None
            if not has_ref:
                err_code = "MISSING_REQUIRED_REFERENCE" if loaded.source_kind == "imported" else "CHECKLIST_VALIDATION_FAILED"
                raise ApiError(
                    status.HTTP_409_CONFLICT,
                    err_code,
                    f"Rule '{rule.rule_id}' requires a valid reference image before publishing.",
                )
            if loaded.source_kind == "imported" and rule.reference_approved_at is None:
                raise ApiError(
                    status.HTTP_409_CONFLICT,
                    "MISSING_REQUIRED_REFERENCE",
                    f"Rule '{rule.rule_id}' requires explicit reference approval before publishing.",
                )

    loaded.status = "published"
    loaded.published_at = utc_now()
    loaded.revision += 1
    session.commit()
    return _build_version_dto(_get_version_or_404(session, checklist_id=checklist_id, version=version))


@admin_checklists_router.post(
    "/{checklist_id}/versions/{version}/clone",
    response_model=ChecklistVersionDto,
    status_code=status.HTTP_201_CREATED,
)
def clone_checklist_version(
    checklist_id: str,
    version: str,
    payload: CloneChecklistVersionRequest,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistVersionDto:
    """Clone an existing checklist version into a new draft without altering the source."""
    source = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    new_version = payload.new_version.strip()
    if not new_version:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            "new_version cannot be empty.",
        )
    if session.get(Checklist, (checklist_id, new_version)) is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            f"Checklist '{checklist_id}' version '{new_version}' already exists.",
        )

    cloned = Checklist(
        checklist_id=checklist_id,
        version=new_version,
        title=source.title,
        description=source.description,
        status="draft",
        source_kind="cloned",
        source_fingerprint=source.source_fingerprint,
        revision=1,
        published_at=None,
        created_by=auth.account.user_id,
    )
    session.add(cloned)
    session.flush()

    old_groups = (
        session.execute(
            select(ChecklistGroup).where(
                ChecklistGroup.checklist_id == checklist_id,
                ChecklistGroup.checklist_version == version,
            )
        )
        .scalars()
        .all()
    )
    group_map: dict[str, str] = {}
    for g in old_groups:
        new_gid = f"{g.group_id[:40]}_{uuid4().hex[:8]}"
        group_map[g.group_id] = new_gid
        session.add(
            ChecklistGroup(
                group_id=new_gid,
                checklist_id=checklist_id,
                checklist_version=new_version,
                source_group_id=g.source_group_id,
                title=g.title,
                display_order=g.display_order,
            )
        )
    session.flush()

    old_focus = (
        session.execute(
            select(FocusArea).where(
                FocusArea.checklist_id == checklist_id,
                FocusArea.checklist_version == version,
            )
        )
        .scalars()
        .all()
    )
    focus_map: dict[str, str] = {}
    for f in old_focus:
        new_fid = f"{f.focus_area_id[:40]}_{uuid4().hex[:8]}"
        focus_map[f.focus_area_id] = new_fid
        session.add(
            FocusArea(
                focus_area_id=new_fid,
                group_id=group_map.get(f.group_id, f.group_id),
                checklist_id=checklist_id,
                checklist_version=new_version,
                source_focus_id=f.source_focus_id,
                title=f.title,
                display_order=f.display_order,
            )
        )
    session.flush()

    for rule in source.rules:
        session.add(
            ChecklistRule(
                checklist_id=checklist_id,
                version=new_version,
                rule_id=rule.rule_id,
                title=rule.title,
                category=rule.category,
                criterion=rule.criterion,
                required_view=rule.required_view,
                evidence_required=rule.evidence_required,
                weight=rule.weight,
                severity=rule.severity,
                na_eligible=rule.na_eligible,
                reference_image_required=rule.reference_image_required,
                reference_image_id=rule.reference_image_id,
                display_order=rule.display_order,
                focus_area_id=focus_map.get(rule.focus_area_id) if rule.focus_area_id else None,
                source_group_id=rule.source_group_id,
                source_focus_id=rule.source_focus_id,
                source_question_id=rule.source_question_id,
                stable_key=rule.stable_key,
                verification_mode=rule.verification_mode,
                coverage_rule=rule.coverage_rule,
                subject_linkage=rule.subject_linkage,
                retake_guidance=rule.retake_guidance,
                answer_type_status=rule.answer_type_status,
                allowed_evidence_types=list(rule.allowed_evidence_types or ["image/jpeg", "image/png"]),
                reference_approved_by=rule.reference_approved_by,
                reference_approved_at=rule.reference_approved_at,
                rule_fingerprint=rule.rule_fingerprint,
            )
        )
    session.flush()

    old_slots = (
        session.execute(
            select(RequiredViewSlot).where(
                RequiredViewSlot.checklist_id == checklist_id,
                RequiredViewSlot.checklist_version == version,
            )
        )
        .scalars()
        .all()
    )
    for sl in old_slots:
        session.add(
            RequiredViewSlot(
                view_slot_id=f"slot_{uuid4().hex[:14]}",
                checklist_id=checklist_id,
                checklist_version=new_version,
                rule_id=sl.rule_id,
                slot_label=sl.slot_label,
                required_count=sl.required_count,
                display_order=sl.display_order,
                reuse_group=sl.reuse_group,
            )
        )
    session.commit()
    return _build_version_dto(_get_version_or_404(session, checklist_id=checklist_id, version=new_version))


@admin_checklists_router.post(
    "/import/preview",
    response_model=ChecklistImportPreviewDto,
)
async def preview_checklist_import(
    file: UploadFile = File(...),
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistImportPreviewDto:
    """Dry-run Excel checklist parser and validator with zero database writes."""
    raw = await file.read(MAX_CHECKLIST_XLSX_BYTES + 1)
    parsed = parse_checklist_xlsx(raw, filename=file.filename or "checklist.xlsx", session=session)
    return parsed.preview


@admin_checklists_router.post(
    "/import",
    response_model=ChecklistImportResultDto,
    status_code=status.HTTP_201_CREATED,
)
async def import_checklist_xlsx(
    response: Response,
    file: UploadFile = File(...),
    checklist_id: str = Form(default=""),
    version: str = Form(default="1.0.0"),
    title: str = Form(default="Imported Dealership Checklist"),
    description: str | None = Form(default=None),
    allow_duplicate_fingerprint: bool = Form(default=False),
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistImportResultDto:
    """Parse, validate, and transactionally persist an Excel checklist into a draft version."""
    raw = await file.read(MAX_CHECKLIST_XLSX_BYTES + 1)
    parsed = parse_checklist_xlsx(raw, filename=file.filename or "checklist.xlsx", session=session)
    cid = checklist_id.strip() or f"chk_{uuid4().hex[:10]}"
    result = commit_checklist_import(
        session,
        parsed=parsed,
        checklist_id=cid,
        version=version.strip() or "1.0.0",
        title=title,
        description=description,
        actor_user_id=auth.account.user_id,
        allow_duplicate_fingerprint=allow_duplicate_fingerprint,
    )
    session.commit()
    set_etag_header(response, result.revision)
    return result


@admin_checklists_router.patch(
    "/{checklist_id}/versions/{version}/rules/{rule_id}/answer-type",
    response_model=ChecklistRuleDto,
)
def resolve_draft_rule_answer_type(
    checklist_id: str,
    version: str,
    rule_id: str,
    payload: UpdateRuleAnswerTypeRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    _auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistRuleDto:
    """Confirm or update a draft rule's verification_mode / answer_type_status with strong If-Match."""
    expected_rev = parse_strong_if_match(if_match)
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)
    verify_revision_precondition(expected_rev, loaded.revision, resource="checklist_version")
    rule = session.get(ChecklistRule, (checklist_id, version, rule_id))
    if rule is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Checklist rule not found.")
    rule.verification_mode = payload.verification_mode
    rule.answer_type_status = payload.answer_type_status
    loaded.revision += 1
    session.commit()
    session.refresh(rule)
    set_etag_header(response, loaded.revision)
    return _build_rule_dto(rule)


@admin_checklists_router.post(
    "/{checklist_id}/versions/{version}/rules/{rule_id}/reference-approvals",
    response_model=ChecklistRuleDto,
)
def approve_draft_rule_reference(
    checklist_id: str,
    version: str,
    rule_id: str,
    payload: ReferenceApprovalRequest,
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
) -> ChecklistRuleDto:
    """Attach and record explicit admin approval for a draft rule's reference photograph."""
    expected_rev = parse_strong_if_match(if_match)
    loaded = _get_version_or_404(session, checklist_id=checklist_id, version=version)
    _require_draft(loaded)
    verify_revision_precondition(expected_rev, loaded.revision, resource="checklist_version")
    rule = session.get(ChecklistRule, (checklist_id, version, rule_id))
    if rule is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Checklist rule not found.")
    ref = session.get(ReferenceImage, payload.reference_image_id.strip())
    if ref is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Reference image not found.")
    rule.reference_image_id = ref.reference_image_id
    rule.reference_approved_by = auth.account.user_id
    rule.reference_approved_at = utc_now()
    loaded.revision += 1
    session.commit()
    session.refresh(rule)
    set_etag_header(response, loaded.revision)
    return _build_rule_dto(rule)


@admin_checklists_router.get(
    "/{checklist_id}/versions/{version}/diff",
    response_model=ChecklistVersionDiffDto,
)
def get_checklist_version_diff(
    checklist_id: str,
    version: str,
    compare_to: str = Query(..., min_length=1, max_length=32),
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> ChecklistVersionDiffDto:
    """Compare a checklist version against another target version."""
    return diff_checklist_versions(
        session,
        checklist_id=checklist_id,
        base_version=compare_to.strip(),
        target_version=version,
    )


@reference_images_router.get("/{reference_image_id}/file")
def get_private_reference_image(
    reference_image_id: str,
    auth: AuthenticatedContext = Depends(get_authenticated_context),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> Response:
    """Stream a private reference image to authorized ADMIN, assigned DEALER, or assigned AUDITOR."""
    ref_row = session.get(ReferenceImage, reference_image_id)
    if ref_row is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Reference image not found.")

    role = auth.account.role
    if role == "ADMIN":
        authorized = True
    elif role == "AUDITOR":
        authorized = (
            session.execute(
                select(Audit.audit_id)
                .join(AuditRule, AuditRule.audit_id == Audit.audit_id)
                .where(
                    Audit.assigned_auditor_user_id == auth.account.user_id,
                    AuditRule.reference_image_id_snapshot == reference_image_id,
                )
                .limit(1)
            ).scalar_one_or_none()
            is not None
        )
    elif role == "DEALER":
        authorized = (
            session.execute(
                select(Audit.audit_id)
                .join(Outlet, Outlet.outlet_id == Audit.outlet_id)
                .join(AuditRule, AuditRule.audit_id == Audit.audit_id)
                .where(
                    Outlet.assigned_dealer_user_id == auth.account.user_id,
                    AuditRule.reference_image_id_snapshot == reference_image_id,
                )
                .limit(1)
            ).scalar_one_or_none()
            is not None
        )
    else:
        authorized = False

    if not authorized:
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Caller is not authorized to access this reference image.",
        )

    try:
        data = storage.get_bytes(ref_row.storage_key, expected_sha256=ref_row.sha256_hex)
    except StorageError as exc:
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Stored reference image is unavailable.",
        ) from exc

    return Response(
        content=data,
        media_type=ref_row.media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@reference_images_router.get(
    "/{reference_image_id}/privacy",
    response_model=PrivacyClearanceStatusDto,
)
def get_reference_privacy_status(
    reference_image_id: str,
    _auth: AuthenticatedContext = Depends(require_admin),
    session: Session = Depends(get_db_session),
) -> PrivacyClearanceStatusDto:
    """Return latest privacy derivation status for a template reference image (ADMIN only)."""
    from auditra.services.privacy_pipeline import build_reference_privacy_status_dto

    ref_row = session.get(ReferenceImage, reference_image_id)
    if ref_row is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Reference image not found.")
    return build_reference_privacy_status_dto(session, reference_image=ref_row)


@reference_images_router.post(
    "/{reference_image_id}/privacy-clearance",
    response_model=PrivacyClearanceStatusDto,
)
def record_reference_privacy_clearance(
    reference_image_id: str,
    payload: PrivacyClearanceRequest,
    auth: AuthenticatedContext = Depends(require_admin_mutation),
    session: Session = Depends(get_db_session),
    storage: StorageBackend = Depends(get_storage_backend),
) -> PrivacyClearanceStatusDto:
    """Record narrowly scoped ADMIN privacy redaction/clearance for a template reference image."""
    from auditra.services.privacy_pipeline import (
        MaskRegion,
        build_reference_privacy_status_dto,
        process_reference_privacy_derivation,
    )

    ref_row = session.get(ReferenceImage, reference_image_id)
    if ref_row is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Reference image not found.")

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
        raw_bytes = storage.get_bytes(ref_row.storage_key, expected_sha256=ref_row.sha256_hex)
    except StorageError as exc:
        raise ApiError(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Original reference image file could not be read.",
        ) from exc

    process_reference_privacy_derivation(
        session,
        reference_image=ref_row,
        raw_bytes=raw_bytes,
        storage=storage,
        mask_regions=regions,
        explicit_clearance=(payload.decision in {"clear_no_mask", "clear_with_masks"}),
        withhold_manual=(payload.decision == "withhold_manual"),
        cleared_by_user_id=auth.account.user_id,
        reviewer_role=auth.account.role,
        clearance_note=reason or None,
    )
    session.commit()
    return build_reference_privacy_status_dto(session, reference_image=ref_row)
