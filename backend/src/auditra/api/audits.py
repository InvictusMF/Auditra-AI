"""Batch 1 audit, evidence upload, and finding retrieval endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from auditra.api.dependencies import (
    get_analysis_dispatcher,
    get_current_user_id,
    get_db_session,
    get_evidence_storage,
    get_request_settings,
)
from auditra.config import Settings
from auditra.models import AnalysisFinding, AuditRule, Evidence
from auditra.schemas.audit import (
    AssignedAuditResponse,
    AuditorSummary,
    AuditRuleResponse,
    ChecklistSummary,
    CompanySummary,
    OutletSummary,
)
from auditra.schemas.evidence import UploadedEvidenceResponse
from auditra.services.analysis import AnalysisDispatcher
from auditra.services.authorization import (
    authorize_audit_read,
    authorize_evidence_upload,
)
from auditra.services.image_validation import (
    ImageValidationError,
    read_bounded_bytes,
    validate_image_bytes,
)
from auditra.services.storage import EvidenceStorage, StorageError
from auditra.vision.contracts import (
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
)

router = APIRouter(prefix="/api/v1/audits", tags=["audits"])
logger = logging.getLogger(__name__)

PENDING_FINDING_OBSERVATION = "Evidence accepted; analysis is pending."
_MULTIPART_HEADER_MARGIN_BYTES = 64 * 1024


@router.get("/{audit_id}", response_model=AssignedAuditResponse)
def get_assigned_audit(
    audit_id: str,
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
) -> AssignedAuditResponse:
    """Retrieve a persisted assigned audit and its required checklist rules."""
    audit = authorize_audit_read(session, audit_id=audit_id, user_id=user_id)
    sorted_rules = sorted(
        audit.audit_rules,
        key=lambda item: (item.checklist_rule.display_order, item.rule_id),
    )

    return AssignedAuditResponse(
        audit_id=audit.audit_id,
        company=CompanySummary(
            company_id=audit.company.company_id,
            name=audit.company.name,
        ),
        outlet=OutletSummary(
            outlet_id=audit.outlet.outlet_id,
            name=audit.outlet.name,
            city=audit.outlet.city,
        ),
        checklist=ChecklistSummary(
            checklist_id=audit.checklist.checklist_id,
            version=audit.checklist.version,
        ),
        assigned_auditor=AuditorSummary(
            user_id=audit.assigned_auditor_user_id,
            display_name=audit.assigned_auditor_display_name,
        ),
        status=audit.status,
        due_at=audit.due_at,
        rules=[
            AuditRuleResponse(
                rule_id=item.rule_id,
                title=item.checklist_rule.title,
                criterion=item.checklist_rule.criterion,
                required_view=item.checklist_rule.required_view,
                evidence_required=item.checklist_rule.evidence_required,
                latest_evidence_id=item.latest_evidence_id,
            )
            for item in sorted_rules
        ],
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
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
    settings: Settings = Depends(get_request_settings),
    storage: EvidenceStorage = Depends(get_evidence_storage),
    dispatcher: AnalysisDispatcher = Depends(get_analysis_dispatcher),
) -> UploadedEvidenceResponse:
    """Validate, store privately, and persist photographic evidence for an audit rule."""
    try:
        authorize_evidence_upload(
            session,
            audit_id=audit_id,
            rule_id=rule_id,
            user_id=user_id,
        )
        # End the read snapshot before image decoding and filesystem writes so no DB lock is held.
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
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Uploaded image exceeds the {settings.max_upload_bytes} byte limit.",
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
            raise HTTPException(
                status_code=exc.status_code,
                detail=exc.detail,
            ) from exc
    finally:
        file.file.close()

    evidence_id = f"ev_{uuid4().hex[:16]}"
    finding_id = f"fnd_{uuid4().hex[:16]}"

    try:
        storage_key = storage.save_bytes(
            evidence_id,
            validated.extension,
            validated.image_bytes,
        )
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to store uploaded evidence.",
        ) from exc

    uploaded_at = datetime.now(timezone.utc)
    try:
        locked_rule = session.execute(
            select(AuditRule)
            .where(AuditRule.audit_id == audit_id, AuditRule.rule_id == rule_id)
            .with_for_update()
        ).scalar_one_or_none()
        if locked_rule is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Audit rule not found.",
            )

        next_sequence = locked_rule.last_upload_sequence + 1
        locked_rule.last_upload_sequence = next_sequence

        evidence = Evidence(
            evidence_id=evidence_id,
            audit_id=audit_id,
            rule_id=rule_id,
            uploaded_by=user_id,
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
            processing_status=ProcessingStatus.PENDING.value,
            proposed_outcome=None,
            observation=PENDING_FINDING_OBSERVATION,
            advisory_only=True,
        )
        session.add(pending_finding)
        session.flush()
    except HTTPException:
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise
    except SQLAlchemyError as exc:
        logger.warning(
            "Database flush failed during evidence upload (%s)",
            type(exc).__name__,
        )
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to persist evidence metadata.",
        ) from exc

    try:
        session.commit()
    except IntegrityError as exc:
        logger.warning(
            "Database integrity check failed on commit (%s)",
            type(exc).__name__,
        )
        session.rollback()
        storage.delete_if_exists(storage_key)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to persist evidence metadata.",
        ) from exc
    except SQLAlchemyError as exc:
        logger.warning(
            "Database commit failed during evidence upload (%s)",
            type(exc).__name__,
        )
        # Transport errors during commit leave commit outcome uncertain; preserve the file.
        try:
            session.rollback()
        except SQLAlchemyError:
            pass
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to finalize evidence persistence.",
        ) from exc

    if settings.analysis_auto_dispatch:
        dispatcher.notify(evidence_id)

    return UploadedEvidenceResponse(
        evidence_id=evidence_id,
        audit_id=audit_id,
        rule_id=rule_id,
        uploaded_by=user_id,
        media_type=validated.media_type,
        byte_size=validated.byte_size,
        private_url=f"/api/v1/evidence/{evidence_id}/file",
        processing_status=ProcessingStatus.PENDING,
        uploaded_at=uploaded_at,
    )


@router.get(
    "/{audit_id}/rules/{rule_id}/finding",
    response_model=ProposedFinding,
)
def get_current_rule_finding(
    audit_id: str,
    rule_id: str,
    user_id: str = Depends(get_current_user_id),
    session: Session = Depends(get_db_session),
) -> ProposedFinding:
    """Retrieve the analysis finding for the latest accepted evidence on a rule."""
    audit = authorize_audit_read(session, audit_id=audit_id, user_id=user_id)
    audit_rule = next(
        (item for item in audit.audit_rules if item.rule_id == rule_id),
        None,
    )
    if audit_rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audit rule not found.",
        )

    if audit_rule.latest_evidence_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No evidence has been uploaded for this audit rule yet.",
        )

    finding = session.execute(
        select(AnalysisFinding).where(
            AnalysisFinding.evidence_id == audit_rule.latest_evidence_id,
            AnalysisFinding.audit_id == audit_id,
            AnalysisFinding.rule_id == rule_id,
        )
    ).scalar_one_or_none()

    if finding is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Analysis finding is not available for the latest evidence.",
        )

    return ProposedFinding(
        finding_id=finding.finding_id,
        audit_id=finding.audit_id,
        rule_id=finding.rule_id,
        evidence_id=finding.evidence_id,
        processing_status=ProcessingStatus(finding.processing_status),
        proposed_outcome=(
            ProposedOutcome(finding.proposed_outcome)
            if finding.proposed_outcome is not None
            else None
        ),
        observation=finding.observation,
        advisory_only=True,
    )
