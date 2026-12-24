"""Durable PostgreSQL-backed analysis job queue, worker claiming, retries, and stale fencing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import random
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from auditra.config import Settings
from auditra.models import (
    AnalysisFinding,
    AnalysisJob,
    Audit,
    AuditRule,
    CorrectionProofAttempt,
    CorrectiveTask,
    Evidence,
    ReferenceImage,
    Submission,
    SubmissionEvidence,
)
from auditra.services.privacy_pipeline import (
    resolve_job_privacy_disposition,
    verify_and_load_cleared_derivation,
    verify_and_load_cleared_reference_derivation,
)
from auditra.services.storage import StorageBackend, StorageError
from auditra.services.vision_boundary import (
    MultiRuleJobAnalyzerProtocol,
    build_default_vision_service,
)
from auditra.vision.contracts import (
    AllowedMediaType,
    AnalysisJobInput,
    AnalysisJobResult,
    BoundingRegion,
    EvidenceInput,
    ProcessingStatus,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    ReferenceImageInput,
)

logger = logging.getLogger(__name__)

RETRYABLE_ERROR_CODES = frozenset(
    {"timeout", "network_error", "rate_limited", "service_unavailable"}
)
NON_RETRYABLE_PROVIDER_CODES = frozenset(
    {"quota_exhausted", "auth_error", "missing_credentials", "unsupported_model"}
)
_ALLOWED_MEDIA_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_ALLOWED_REF_MEDIA_TYPES = frozenset({"image/jpeg", "image/png"})

JobAnalyzerFactory = Callable[[], MultiRuleJobAnalyzerProtocol]


@dataclass(frozen=True, slots=True)
class ClaimedBatch2Job:
    """Snapshot of a claimed Batch 2/3 `analysis_jobs` row."""

    job_id: str
    submission_id: str
    submission_version: int
    audit_id: str
    rule_id: str
    claim_token: str
    attempt_count: int
    max_attempts: int
    job_purpose: str = "initial_review"
    verification_mode: str = "visual_only"
    proof_id: str | None = None
    privacy_disposition: str | None = None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_observation(text: str, fallback: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        cleaned = fallback
    if len(cleaned) <= 500:
        return cleaned
    return f"{cleaned[:497].rstrip()}..."


def claim_next_job(
    session_factory: sessionmaker[Session],
    *,
    lease_seconds: int,
) -> ClaimedBatch2Job | None:
    """Atomically claim one pending, retry-due, or expired-lease job using SKIP LOCKED."""
    now = _utc_now()
    lease_deadline = now + timedelta(seconds=lease_seconds)
    claim_token = uuid4().hex

    eligible = or_(
        and_(
            AnalysisJob.status == ProcessingStatus.PENDING.value,
            or_(
                AnalysisJob.next_retry_at.is_(None),
                AnalysisJob.next_retry_at <= now,
            ),
        ),
        and_(
            AnalysisJob.status == ProcessingStatus.PROCESSING.value,
            or_(
                AnalysisJob.lease_expires_at.is_(None),
                AnalysisJob.lease_expires_at <= now,
            ),
        ),
    )

    with session_factory() as session:
        job = session.execute(
            select(AnalysisJob)
            .where(eligible)
            .order_by(AnalysisJob.created_at.asc(), AnalysisJob.job_id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if job is None:
            session.rollback()
            return None

        # Respect max_attempts even during expired-lease recovery.
        if job.attempt_count >= job.max_attempts:
            job.status = ProcessingStatus.PROVIDER_UNAVAILABLE.value
            job.error_code = job.error_code or "lease_exhausted"
            job.retryable = False
            job.claim_token = None
            job.lease_expires_at = None
            job.completed_at = now
            _upsert_terminal_finding(
                session,
                job=job,
                evidence_ids=[],
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation="Analysis job reached maximum attempts without completion; manual review required.",
                bounding_regions=[],
                quality_warnings=[],
                model_name=None,
                prompt_version=None,
                completed_at=now,
            )
            session.commit()
            return None

        job.status = ProcessingStatus.PROCESSING.value
        job.attempt_count = job.attempt_count + 1
        job.claim_token = claim_token
        job.processing_started_at = now
        job.lease_expires_at = lease_deadline
        job.next_retry_at = None
        session.commit()

        return ClaimedBatch2Job(
            job_id=job.job_id,
            submission_id=job.submission_id,
            submission_version=job.submission_version,
            audit_id=job.audit_id,
            rule_id=job.rule_id,
            claim_token=claim_token,
            attempt_count=job.attempt_count,
            max_attempts=job.max_attempts,
            job_purpose=getattr(job, "job_purpose", "initial_review"),
            verification_mode=getattr(job, "verification_mode", "visual_only"),
            proof_id=getattr(job, "proof_id", None),
            privacy_disposition=getattr(job, "privacy_disposition", None),
        )


def _upsert_terminal_finding(
    session: Session,
    *,
    job: AnalysisJob,
    evidence_ids: list[str],
    processing_status: ProcessingStatus,
    proposed_outcome: ProposedOutcome | None,
    observation: str,
    bounding_regions: list[dict[str, object]],
    quality_warnings: list[dict[str, object]],
    model_name: str | None,
    prompt_version: str | None,
    completed_at: datetime,
    provider_finding_id: str | None = None,
) -> None:
    existing = session.execute(
        select(AnalysisFinding).where(AnalysisFinding.job_id == job.job_id)
    ).scalar_one_or_none()
    if existing is not None:
        return

    # Link scalar `evidence_id` only when the row matches `(audit_id, rule_id)` and isn't already claimed.
    scalar_ev_id: str | None = None
    if evidence_ids:
        candidate = evidence_ids[0]
        session.execute(
            text("SELECT pg_advisory_xact_lock(CAST(hashtext(CAST(:key AS text)) AS bigint))"),
            {"key": f"fnd_ev:{candidate}"},
        )
        matches_rule = (
            session.execute(
                select(Evidence.evidence_id).where(
                    Evidence.evidence_id == candidate,
                    Evidence.audit_id == job.audit_id,
                    Evidence.rule_id == job.rule_id,
                )
            ).scalar_one_or_none()
            is not None
        )
        taken = session.execute(
            select(AnalysisFinding.finding_id).where(AnalysisFinding.evidence_id == candidate)
        ).scalar_one_or_none()
        if matches_rule and taken is None:
            scalar_ev_id = candidate

    finding = AnalysisFinding(
        finding_id=f"fnd_{uuid4().hex[:16]}",
        evidence_id=scalar_ev_id,
        job_id=job.job_id,
        submission_id=job.submission_id,
        submission_version=job.submission_version,
        audit_id=job.audit_id,
        rule_id=job.rule_id,
        evidence_ids=evidence_ids,
        processing_status=processing_status.value,
        proposed_outcome=proposed_outcome.value if proposed_outcome else None,
        observation=_normalize_observation(
            observation,
            "Vision analysis concluded without additional details.",
        ),
        bounding_regions=bounding_regions,
        quality_warnings=quality_warnings,
        advisory_only=True,
        model_name=model_name,
        prompt_version=prompt_version,
        provider_finding_id=provider_finding_id,
        attempt_count=job.attempt_count,
        completed_at=completed_at,
    )
    session.add(finding)


def resolve_prompt_version_for_job(
    *,
    lifecycle_version: str,
    job_purpose: str,
    configured_version: str,
    enforce_configured: bool = False,
) -> str:
    """Resolve and freeze prompt version per lifecycle/job purpose.

    - Legacy v2 `initial_review` keeps `b2-v1.0` byte-for-byte intact.
    - v3 jobs and all `retake_review` / `correction_comparison` jobs use `b3-v1.0` (or compatible b3-*).
    """
    cfg = (configured_version or "b2-v1.0").strip()
    if enforce_configured and job_purpose == "correction_comparison" and cfg.startswith("b2-"):
        raise ValueError(
            f"Prompt version '{cfg}' is incompatible with job_purpose '{job_purpose}'."
        )
    if lifecycle_version == "v3" or job_purpose in {"retake_review", "correction_comparison"}:
        if cfg.startswith("b3-"):
            return cfg
        return "b3-v1.0"
    return cfg


class _JobPrivacyBlockedError(Exception):
    """Raised before provider dispatch when privacy/masking clearance is not met."""

    def __init__(self, disposition: str) -> None:
        super().__init__(disposition)
        self.disposition = disposition


class _JobPreparationError(Exception):
    """Classified failure raised while assembling authorized job inputs."""

    def __init__(self, error_code: str, observation: str) -> None:
        super().__init__(observation)
        self.error_code = error_code
        self.observation = observation


def _build_job_input(
    session: Session,
    *,
    claimed: ClaimedBatch2Job,
    storage: StorageBackend,
    settings: Settings,
) -> tuple[AnalysisJobInput, list[str], list[dict[str, object]]]:
    audit_rule = session.get(AuditRule, (claimed.audit_id, claimed.rule_id))
    if audit_rule is None:
        raise _JobPreparationError(
            "internal_error",
            "Frozen audit rule snapshot is missing; manual review required.",
        )

    audit_row = session.get(Audit, claimed.audit_id)
    is_v3 = audit_row is not None and audit_row.lifecycle_version == "v3"

    orig_ev_rows: list[Evidence] = []
    if claimed.job_purpose == "correction_comparison" and claimed.proof_id:
        proof = session.get(CorrectionProofAttempt, claimed.proof_id)
        if proof is None or not proof.evidence_ids:
            raise _JobPreparationError(
                "internal_error",
                "Correction proof attempt or proof evidence is missing.",
            )
        proof_eids = list(proof.evidence_ids)
        manifest_rows = (
            session.execute(
                select(Evidence).where(
                    Evidence.audit_id == claimed.audit_id,
                    Evidence.rule_id == claimed.rule_id,
                    Evidence.evidence_id.in_(proof_eids),
                )
            )
            .scalars()
            .all()
        )
        order_map = {eid: idx for idx, eid in enumerate(proof_eids)}
        manifest_rows = sorted(manifest_rows, key=lambda e: order_map.get(e.evidence_id, 999))
        orig_ev_rows = (
            session.execute(
                select(Evidence)
                .join(
                    SubmissionEvidence,
                    and_(
                        SubmissionEvidence.evidence_id == Evidence.evidence_id,
                        SubmissionEvidence.audit_id == Evidence.audit_id,
                    ),
                )
                .where(
                    SubmissionEvidence.submission_id == claimed.submission_id,
                    SubmissionEvidence.rule_id == claimed.rule_id,
                )
                .order_by(Evidence.upload_sequence.asc())
            )
            .scalars()
            .all()
        )
    else:
        manifest_rows = (
            session.execute(
                select(Evidence)
                .join(
                    SubmissionEvidence,
                    and_(
                        SubmissionEvidence.evidence_id == Evidence.evidence_id,
                        SubmissionEvidence.audit_id == Evidence.audit_id,
                    ),
                )
                .where(
                    SubmissionEvidence.submission_id == claimed.submission_id,
                    SubmissionEvidence.rule_id == claimed.rule_id,
                )
                .order_by(Evidence.upload_sequence.asc())
            )
            .scalars()
            .all()
        )
    if not manifest_rows:
        raise _JobPreparationError(
            "internal_error",
            "No authorized evidence found in submission manifest for this rule.",
        )

    evidence_inputs: list[EvidenceInput] = []
    collected_warnings: list[dict[str, object]] = []
    for ev in manifest_rows:
        if ev.media_type not in _ALLOWED_MEDIA_TYPES:
            raise _JobPreparationError(
                "invalid_image",
                f"Unsupported evidence media type: {ev.media_type}.",
            )
        if is_v3:
            # Zero raw-image dispatch fallback: ONLY verified, EXIF-stripped, cleared derivations may leave.
            disp, derived_bytes = verify_and_load_cleared_derivation(
                session,
                evidence_id=ev.evidence_id,
                storage=storage,
            )
            if disp != "cleared" or derived_bytes is None:
                raise _JobPrivacyBlockedError(disp)
            dispatch_bytes = derived_bytes
            dispatch_media: AllowedMediaType = "image/jpeg"
        else:
            raw_bytes = storage.get_bytes(ev.storage_key, expected_sha256=ev.sha256_hex)
            if len(raw_bytes) != ev.byte_size:
                raise StorageError("Stored evidence byte size mismatch.")
            dispatch_bytes = raw_bytes
            dispatch_media = ev.media_type  # type: ignore[assignment]
        evidence_inputs.append(
            EvidenceInput(
                evidence_id=ev.evidence_id,
                image_bytes=dispatch_bytes,
                media_type=dispatch_media,
            )
        )
        for w in ev.quality_warnings or []:
            if isinstance(w, dict):
                collected_warnings.append(w)

    ref_input: ReferenceImageInput | None = None
    if audit_rule.reference_image_id_snapshot:
        ref_row = session.get(ReferenceImage, audit_rule.reference_image_id_snapshot)
        if ref_row is None:
            if audit_rule.reference_image_required_snapshot:
                raise _JobPreparationError(
                    "missing_reference_image",
                    "Required approved reference image record is missing.",
                )
            raise _JobPreparationError(
                "internal_error",
                "Referenced approved image record could not be located.",
            )
        if ref_row.media_type not in _ALLOWED_REF_MEDIA_TYPES:
            raise _JobPreparationError(
                "invalid_image",
                "Unsupported reference image media type.",
            )
        if is_v3:
            # Require verified, EXIF-stripped, explicitly cleared reference derivation before dispatch.
            ref_disp, clean_ref_bytes = verify_and_load_cleared_reference_derivation(
                session,
                reference_image=ref_row,
                storage=storage,
            )
            if ref_disp != "cleared" or clean_ref_bytes is None:
                raise _JobPrivacyBlockedError(ref_disp)
            ref_bytes = clean_ref_bytes
            ref_media: AllowedMediaType = "image/jpeg"
        else:
            raw_ref_bytes = storage.get_bytes(ref_row.storage_key, expected_sha256=ref_row.sha256_hex)
            if len(raw_ref_bytes) != ref_row.byte_size:
                raise StorageError("Stored reference image byte size mismatch.")
            ref_bytes = raw_ref_bytes
            ref_media = ref_row.media_type  # type: ignore[assignment]
        ref_input = ReferenceImageInput(
            reference_image_id=ref_row.reference_image_id,
            image_bytes=ref_bytes,
            media_type=ref_media,  # type: ignore[arg-type]
        )
    elif audit_rule.reference_image_required_snapshot:
        raise _JobPreparationError(
            "missing_reference_image",
            "Rule requires an approved reference image for comparison, but none is attached.",
        )

    extra_kwargs: dict[str, object] = {}
    if "job_purpose" in getattr(AnalysisJobInput, "model_fields", {}):
        extra_kwargs["job_purpose"] = claimed.job_purpose
    if "verification_mode" in getattr(AnalysisJobInput, "model_fields", {}):
        extra_kwargs["verification_mode"] = claimed.verification_mode
    if claimed.job_purpose == "correction_comparison" and claimed.proof_id:
        if "proof_id" in getattr(AnalysisJobInput, "model_fields", {}):
            extra_kwargs["proof_id"] = claimed.proof_id
        task_row = session.execute(
            select(CorrectiveTask).where(
                CorrectiveTask.audit_id == claimed.audit_id,
                CorrectiveTask.rule_id == claimed.rule_id,
            )
        ).scalar_one_or_none()
        if "approved_instruction" in getattr(AnalysisJobInput, "model_fields", {}):
            extra_kwargs["approved_instruction"] = (
                task_row.instruction if task_row else audit_rule.criterion_snapshot
            )
        if "original_evidence_items" in getattr(AnalysisJobInput, "model_fields", {}):
            orig_inputs: list[EvidenceInput] = []
            for oev in orig_ev_rows:
                if is_v3:
                    disp_o, derived_o = verify_and_load_cleared_derivation(
                        session,
                        evidence_id=oev.evidence_id,
                        storage=storage,
                    )
                    if disp_o != "cleared" or derived_o is None:
                        raise _JobPrivacyBlockedError(disp_o)
                    orig_inputs.append(
                        EvidenceInput(
                            evidence_id=oev.evidence_id,
                            image_bytes=derived_o,
                            media_type="image/jpeg",
                        )
                    )
                else:
                    raw_o = storage.get_bytes(oev.storage_key, expected_sha256=oev.sha256_hex)
                    orig_inputs.append(
                        EvidenceInput(
                            evidence_id=oev.evidence_id,
                            image_bytes=raw_o,
                            media_type=oev.media_type,  # type: ignore[arg-type]
                        )
                    )
            extra_kwargs["original_evidence_items"] = orig_inputs

    effective_prompt_version = resolve_prompt_version_for_job(
        lifecycle_version="v3" if is_v3 else "v2",
        job_purpose=claimed.job_purpose,
        configured_version=settings.gemini_prompt_version,
    )

    try:
        job_input = AnalysisJobInput(
            job_id=claimed.job_id,
            audit_id=claimed.audit_id,
            submission_id=claimed.submission_id,
            submission_version=claimed.submission_version,
            rule_id=claimed.rule_id,
            rule_version=audit_rule.checklist_version,
            rule_category=audit_rule.category_snapshot or "store_operations",
            rule_criterion=audit_rule.criterion_snapshot,
            required_view=audit_rule.required_view_snapshot,
            na_eligible=audit_rule.na_eligible_snapshot,
            evidence_items=evidence_inputs,
            reference_image=ref_input,
            reference_image_required=audit_rule.reference_image_required_snapshot,
            prompt_version=effective_prompt_version,
            model_name=settings.gemini_model,
            **extra_kwargs,
        )
    except ValidationError as exc:
        raise _JobPreparationError(
            "internal_error",
            "Frozen analysis job input failed schema validation.",
        ) from exc
    return job_input, [item.evidence_id for item in evidence_inputs], collected_warnings


def _validate_job_result(
    raw_result: object,
    *,
    claimed: ClaimedBatch2Job,
    authorized_evidence_ids: set[str],
    upload_warnings: list[dict[str, object]],
) -> tuple[
    ProcessingStatus,
    ProposedOutcome | None,
    str,
    list[str],
    list[dict[str, object]],
    list[dict[str, object]],
    str | None,
    str | None,
    str | None,
    str | None,
    bool,
]:
    """Validate analyzer result against submission/rule ownership, bounds, and retry taxonomy."""
    fallback_ev_ids = sorted(authorized_evidence_ids)
    if not isinstance(raw_result, AnalysisJobResult):
        try:
            parsed = AnalysisJobResult.model_validate(raw_result)
        except ValidationError:
            return (
                ProcessingStatus.FAILED,
                None,
                "Vision analyzer returned an invalid result payload.",
                fallback_ev_ids,
                [],
                upload_warnings,
                None,
                None,
                None,
                "schema_validation_failed",
                False,
            )
    else:
        parsed = raw_result

    finding: ProposedFindingV2 = parsed.finding
    if (
        finding.job_id != claimed.job_id
        or finding.audit_id != claimed.audit_id
        or finding.rule_id != claimed.rule_id
        or finding.submission_id != claimed.submission_id
        or finding.submission_version != claimed.submission_version
        or finding.advisory_only is not True
    ):
        return (
            ProcessingStatus.FAILED,
            None,
            "Vision analyzer returned mismatched job or submission identifiers.",
            fallback_ev_ids,
            [],
            upload_warnings,
            finding.model_name,
            finding.prompt_version,
            finding.finding_id,
            "schema_validation_failed",
            False,
        )

    returned_ev_ids = [eid for eid in finding.evidence_ids if eid]
    if any(eid not in authorized_evidence_ids for eid in returned_ev_ids):
        return (
            ProcessingStatus.FAILED,
            None,
            "Vision analyzer referenced unauthorized evidence identifiers.",
            fallback_ev_ids,
            [],
            upload_warnings,
            finding.model_name,
            finding.prompt_version,
            finding.finding_id,
            "invalid_evidence_ref",
            False,
        )
    final_ev_ids = list(dict.fromkeys(returned_ev_ids)) if returned_ev_ids else fallback_ev_ids

    # Filter bounding regions strictly against authorized evidence IDs & normalized bounds.
    valid_regions: list[dict[str, object]] = []
    for reg in finding.bounding_regions:
        if isinstance(reg, BoundingRegion) and reg.evidence_id in authorized_evidence_ids:
            valid_regions.append(reg.model_dump(mode="json"))

    # Merge quality warnings without duplicating identical codes+guidance.
    seen_warnings: set[tuple[str, str]] = set()
    merged_warnings: list[dict[str, object]] = []
    for w_dict in upload_warnings:
        code = str(w_dict.get("code", ""))
        guidance = str(w_dict.get("guidance", ""))
        if code and guidance and (code, guidance) not in seen_warnings:
            seen_warnings.add((code, guidance))
            merged_warnings.append(w_dict)
    for qw in finding.quality_warnings:
        if isinstance(qw, QualityWarning):
            key = (str(qw.code), qw.guidance)
            if key not in seen_warnings:
                seen_warnings.add(key)
                merged_warnings.append(qw.model_dump(mode="json"))

    if finding.processing_status in {ProcessingStatus.PENDING, ProcessingStatus.PROCESSING}:
        return (
            ProcessingStatus.FAILED,
            None,
            "Vision analyzer returned a non-terminal status.",
            final_ev_ids,
            [],
            merged_warnings,
            finding.model_name,
            finding.prompt_version,
            finding.finding_id,
            "schema_validation_failed",
            False,
        )

    outcome = (
        finding.proposed_outcome
        if finding.processing_status == ProcessingStatus.COMPLETED
        else None
    )
    if finding.processing_status == ProcessingStatus.COMPLETED and outcome is None:
        return (
            ProcessingStatus.FAILED,
            None,
            "Completed analysis omitted proposed_outcome.",
            final_ev_ids,
            [],
            merged_warnings,
            finding.model_name,
            finding.prompt_version,
            finding.finding_id,
            "schema_validation_failed",
            False,
        )

    # Enforce strict worker retry rules: only transient provider_unavailable errors retry.
    is_retryable = (
        finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
        and parsed.retryable is True
        and parsed.error_code in RETRYABLE_ERROR_CODES
    )
    return (
        finding.processing_status,
        outcome,
        _normalize_observation(
            finding.observation,
            "Vision analysis concluded.",
        ),
        final_ev_ids,
        valid_regions,
        merged_warnings,
        finding.model_name,
        finding.prompt_version,
        finding.finding_id,
        parsed.error_code,
        is_retryable,
    )


def execute_claimed_job(
    session_factory: sessionmaker[Session],
    claimed: ClaimedBatch2Job,
    *,
    storage: StorageBackend,
    analyzer: MultiRuleJobAnalyzerProtocol,
    settings: Settings,
) -> str:
    """Execute one claimed job outside DB locks and persist retry or terminal outcome."""
    authorized_ev_ids: list[str] = []
    upload_warnings: list[dict[str, object]] = []

    is_v3_or_privacy = False
    priv_disp = "cleared"
    try:
        with session_factory() as read_session:
            audit_row = read_session.get(Audit, claimed.audit_id)
            is_v3_or_privacy = (
                (audit_row is not None and audit_row.lifecycle_version == "v3")
                or claimed.privacy_disposition is not None
            )
            effective_prompt_ver = resolve_prompt_version_for_job(
                lifecycle_version="v3" if is_v3_or_privacy else "v2",
                job_purpose=claimed.job_purpose,
                configured_version=settings.gemini_prompt_version,
            )
            # Manual-only rules NEVER invoke external providers or require reference bytes.
            if is_v3_or_privacy and claimed.verification_mode == "manual_only":
                return _persist_fenced_result(
                    session_factory,
                    claimed=claimed,
                    status_val=ProcessingStatus.COMPLETED,
                    outcome=ProposedOutcome.NEEDS_REVIEW,
                    observation="Manual verification required for manual_only rule.",
                    evidence_ids=[],
                    bounding_regions=[],
                    quality_warnings=[],
                    model_name=None,
                    prompt_version=effective_prompt_ver,
                    provider_finding_id=None,
                    error_code=None,
                    retryable=False,
                    settings=settings,
                    privacy_disposition=claimed.privacy_disposition,
                )
            # Check consent before loading or transforming any image bytes.
            if is_v3_or_privacy:
                from auditra.services.privacy_pipeline import get_audit_consent_status

                c_status = get_audit_consent_status(read_session, audit_id=claimed.audit_id)
                if c_status == "absent":
                    raise _JobPrivacyBlockedError("blocked_consent_absent")
                if c_status == "withdrawn":
                    raise _JobPrivacyBlockedError("blocked_consent_withdrawn")

            job_input, authorized_ev_ids, upload_warnings = _build_job_input(
                read_session,
                claimed=claimed,
                storage=storage,
                settings=settings,
            )
            if is_v3_or_privacy:
                all_ev_ids = list(authorized_ev_ids)
                orig_items = getattr(job_input, "original_evidence_items", None) or []
                for oit in orig_items:
                    all_ev_ids.append(oit.evidence_id)
                priv_disp = resolve_job_privacy_disposition(
                    read_session,
                    audit_id=claimed.audit_id,
                    evidence_ids=all_ev_ids,
                    storage=storage,
                )
    except _JobPrivacyBlockedError as exc:
        return _persist_fenced_result(
            session_factory,
            claimed=claimed,
            status_val=ProcessingStatus.COMPLETED,
            outcome=ProposedOutcome.NEEDS_REVIEW,
            observation=(
                f"Manual review required: external AI processing blocked by privacy policy ({exc.disposition})."
            ),
            evidence_ids=authorized_ev_ids,
            bounding_regions=[],
            quality_warnings=upload_warnings,
            model_name=None,
            prompt_version=resolve_prompt_version_for_job(
                lifecycle_version="v3",
                job_purpose=claimed.job_purpose,
                configured_version=settings.gemini_prompt_version,
            ),
            provider_finding_id=None,
            error_code=None,
            retryable=False,
            settings=settings,
            privacy_disposition=exc.disposition,
        )
    except _JobPreparationError as exc:
        logger.warning(
            "Failed to prepare job %s (%s)",
            claimed.job_id,
            exc.error_code,
        )
        return _persist_fenced_result(
            session_factory,
            claimed=claimed,
            status_val=ProcessingStatus.FAILED,
            outcome=None,
            observation=exc.observation,
            evidence_ids=authorized_ev_ids,
            bounding_regions=[],
            quality_warnings=upload_warnings,
            model_name=settings.gemini_model,
            prompt_version=settings.gemini_prompt_version,
            provider_finding_id=None,
            error_code=exc.error_code,
            retryable=False,
            settings=settings,
        )
    except (StorageError, ValueError) as exc:
        logger.warning("Failed to prepare job %s (%s)", claimed.job_id, type(exc).__name__)
        return _persist_fenced_result(
            session_factory,
            claimed=claimed,
            status_val=ProcessingStatus.FAILED,
            outcome=None,
            observation="Authorized evidence or reference asset could not be verified.",
            evidence_ids=authorized_ev_ids,
            bounding_regions=[],
            quality_warnings=upload_warnings,
            model_name=settings.gemini_model,
            prompt_version=settings.gemini_prompt_version,
            provider_finding_id=None,
            error_code="invalid_image" if isinstance(exc, StorageError) else "internal_error",
            retryable=False,
            settings=settings,
        )

    if priv_disp != "cleared":
        return _persist_fenced_result(
            session_factory,
            claimed=claimed,
            status_val=ProcessingStatus.COMPLETED,
            outcome=ProposedOutcome.NEEDS_REVIEW,
            observation=(
                f"Manual review required: external AI processing blocked by privacy policy ({priv_disp})."
            ),
            evidence_ids=authorized_ev_ids,
            bounding_regions=[],
            quality_warnings=upload_warnings,
            model_name=settings.gemini_model,
            prompt_version=settings.gemini_prompt_version,
            provider_finding_id=None,
            error_code=None,
            retryable=False,
            settings=settings,
            privacy_disposition=priv_disp,
        )

    if is_v3_or_privacy and claimed.verification_mode == "manual_only":
        return _persist_fenced_result(
            session_factory,
            claimed=claimed,
            status_val=ProcessingStatus.COMPLETED,
            outcome=ProposedOutcome.NEEDS_REVIEW,
            observation="Manual verification required for manual_only rule.",
            evidence_ids=authorized_ev_ids,
            bounding_regions=[],
            quality_warnings=upload_warnings,
            model_name=settings.gemini_model,
            prompt_version=settings.gemini_prompt_version,
            provider_finding_id=None,
            error_code=None,
            retryable=False,
            settings=settings,
            privacy_disposition=priv_disp,
        )

    try:
        raw_result = analyzer.analyze_job(job_input)
    except Exception as exc:
        logger.warning("Analyzer raised unhandled exception on %s (%s)", claimed.job_id, type(exc).__name__)
        return _persist_fenced_result(
            session_factory,
            claimed=claimed,
            status_val=ProcessingStatus.FAILED,
            outcome=None,
            observation="Vision analysis failed due to an unexpected internal error.",
            evidence_ids=authorized_ev_ids,
            bounding_regions=[],
            quality_warnings=upload_warnings,
            model_name=settings.gemini_model,
            prompt_version=settings.gemini_prompt_version,
            provider_finding_id=None,
            error_code="internal_error",
            retryable=False,
            settings=settings,
        )

    (
        proc_status,
        outcome,
        observation,
        final_ev_ids,
        regions,
        merged_warnings,
        model_name,
        prompt_version,
        provider_finding_id,
        error_code,
        is_retryable,
    ) = _validate_job_result(
        raw_result,
        claimed=claimed,
        authorized_evidence_ids=set(authorized_ev_ids),
        upload_warnings=upload_warnings,
    )

    return _persist_fenced_result(
        session_factory,
        claimed=claimed,
        status_val=proc_status,
        outcome=outcome,
        observation=observation,
        evidence_ids=final_ev_ids,
        bounding_regions=regions,
        quality_warnings=merged_warnings,
        model_name=model_name,
        prompt_version=prompt_version,
        provider_finding_id=provider_finding_id,
        error_code=error_code,
        retryable=is_retryable,
        settings=settings,
    )


def _persist_fenced_result(
    session_factory: sessionmaker[Session],
    *,
    claimed: ClaimedBatch2Job,
    status_val: ProcessingStatus,
    outcome: ProposedOutcome | None,
    observation: str,
    evidence_ids: list[str],
    bounding_regions: list[dict[str, object]],
    quality_warnings: list[dict[str, object]],
    model_name: str | None,
    prompt_version: str | None,
    provider_finding_id: str | None,
    error_code: str | None,
    retryable: bool,
    settings: Settings,
    privacy_disposition: str | None = None,
) -> str:
    """Persist retry scheduling or terminal finding only if `claim_token` still matches."""
    now = _utc_now()
    should_retry = retryable and claimed.attempt_count < claimed.max_attempts

    try:
        with session_factory() as session:
            if should_retry:
                if settings.worker_retry_backoff_seconds <= 0:
                    backoff_seconds = 0.0
                else:
                    exp_base = settings.worker_retry_backoff_seconds * (2 ** max(0, claimed.attempt_count - 1))
                    jitter = random.uniform(0.0, settings.worker_retry_backoff_seconds * 0.25)
                    backoff_seconds = min(300.0, exp_base + jitter)
                next_retry = now + timedelta(seconds=backoff_seconds)
                res = session.execute(
                    update(AnalysisJob)
                    .where(
                        AnalysisJob.job_id == claimed.job_id,
                        AnalysisJob.status == ProcessingStatus.PROCESSING.value,
                        AnalysisJob.claim_token == claimed.claim_token,
                    )
                    .values(
                        status=ProcessingStatus.PENDING.value,
                        claim_token=None,
                        lease_expires_at=None,
                        next_retry_at=next_retry,
                        error_code=error_code,
                        retryable=True,
                    )
                )
                if res.rowcount != 1:
                    session.rollback()
                    return "stale"
                session.commit()
                return "retry_scheduled"

            update_vals: dict[str, object] = {
                "status": status_val.value,
                "claim_token": None,
                "lease_expires_at": None,
                "next_retry_at": None,
                "error_code": error_code,
                "retryable": False,
                "completed_at": now,
            }
            if privacy_disposition is not None:
                update_vals["privacy_disposition"] = privacy_disposition
            res = session.execute(
                update(AnalysisJob)
                .where(
                    AnalysisJob.job_id == claimed.job_id,
                    AnalysisJob.status == ProcessingStatus.PROCESSING.value,
                    AnalysisJob.claim_token == claimed.claim_token,
                )
                .values(**update_vals)
            )
            if res.rowcount != 1:
                session.rollback()
                return "stale"

            job = session.get(AnalysisJob, claimed.job_id)
            assert job is not None
            _upsert_terminal_finding(
                session,
                job=job,
                evidence_ids=evidence_ids,
                processing_status=status_val,
                proposed_outcome=outcome,
                observation=observation,
                bounding_regions=bounding_regions,
                quality_warnings=quality_warnings,
                model_name=model_name,
                prompt_version=prompt_version,
                completed_at=now,
                provider_finding_id=provider_finding_id,
            )
            session.commit()
            return status_val.value
    except SQLAlchemyError as exc:
        logger.warning("Failed fenced job update for %s (%s)", claimed.job_id, type(exc).__name__)
        return "db_error"


def process_one_job(
    session_factory: sessionmaker[Session],
    *,
    storage: StorageBackend,
    analyzer: MultiRuleJobAnalyzerProtocol | None = None,
    settings: Settings,
) -> str | None:
    """Claim and process a single eligible job; return outcome state or None when idle."""
    claimed = claim_next_job(session_factory, lease_seconds=settings.worker_lease_seconds)
    if claimed is None:
        return None
    resolved_analyzer = analyzer or build_default_vision_service(
        settings,
        reuse_client=False,
    )
    return execute_claimed_job(
        session_factory,
        claimed,
        storage=storage,
        analyzer=resolved_analyzer,
        settings=settings,
    )
