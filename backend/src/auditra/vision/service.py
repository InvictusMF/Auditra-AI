"""Stateless worker-ready Batch 2 multi-rule vision analysis service."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timezone
import logging
import time
from typing import Any, Protocol
from uuid import uuid4

from pydantic import ValidationError

from auditra.config import Settings, get_settings
from auditra.vision.contracts import (
    AllowedMediaType,
    AnalysisJobInput,
    AnalysisJobResult,
    BoundingRegion,
    JobPurpose,
    ProcessingStatus,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    TokenUsage,
    VerificationMode,
)
from auditra.vision.gemini import GeminiVisionAnalyzer, filter_valid_bounding_regions
from auditra.vision.prompts import UnsupportedPromptVersionError, validate_prompt_version
from auditra.vision.quality import (
    DEFAULT_MAX_IMAGE_PIXELS,
    UnreadableImageError,
    assess_image_quality,
)
from auditra.vision.rules import validate_job_rule_inputs

logger = logging.getLogger(__name__)

MAX_OBSERVATION_LENGTH = 500
_UNSET = object()

TRANSIENT_PROVIDER_ERROR_CODES: frozenset[str] = frozenset(
    {
        "timeout",
        "network_error",
        "rate_limited",
        "service_unavailable",
    }
)

PERMANENT_PROVIDER_ERROR_CODES: frozenset[str] = frozenset(
    {
        "quota_exhausted",
        "auth_error",
        "missing_credentials",
        "unsupported_model",
    }
)

FAILURE_ERROR_CODES: frozenset[str] = frozenset(
    {
        "empty_output",
        "malformed_json",
        "schema_validation_failed",
        "invalid_evidence_ref",
        "invalid_image",
        "internal_error",
        "missing_reference_image",
        "unsupported_prompt_version",
    }
)

ALL_ERROR_CODES: frozenset[str] = (
    TRANSIENT_PROVIDER_ERROR_CODES
    | PERMANENT_PROVIDER_ERROR_CODES
    | FAILURE_ERROR_CODES
)


class MultiRuleAnalyzerProtocol(Protocol):
    """Minimal multi-rule analyzer contract consumed by `VisionAnalysisService`."""

    def analyze_multirule(
        self,
        job: AnalysisJobInput,
        *,
        quality_warnings: Sequence[QualityWarning] = (),
    ) -> AnalysisJobResult:
        """Analyze authorized evidence and optional reference image for one rule."""
        ...


AnalyzerFactory = Callable[[], MultiRuleAnalyzerProtocol]
QualityAssessor = Callable[[bytes, AllowedMediaType], list[QualityWarning]]


def _new_finding_id() -> str:
    return f"fnd_{uuid4().hex[:16]}"


def _elapsed_ms(started_at: float) -> int:
    return max(0, int((time.monotonic() - started_at) * 1000))


def _dedupe_quality_warnings(
    warnings_iterable: Sequence[QualityWarning],
) -> list[QualityWarning]:
    """Deduplicate warnings deterministically while preserving order and fields."""
    seen: set[tuple[str, str, str]] = set()
    deduped: list[QualityWarning] = []
    for warning in warnings_iterable:
        key = (warning.code.value, warning.severity, warning.guidance)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(warning)
    return deduped


def _validate_job_input(job: AnalysisJobInput) -> AnalysisJobInput:
    """Re-validate `AnalysisJobInput` integrity (including constructed/dict inputs)."""
    payload = job.model_dump() if isinstance(job, AnalysisJobInput) else job
    validated = AnalysisJobInput.model_validate(payload)
    for field_name, value in (
        ("job_id", validated.job_id),
        ("audit_id", validated.audit_id),
        ("rule_id", validated.rule_id),
        ("submission_id", validated.submission_id),
        ("rule_version", validated.rule_version),
        ("rule_category", validated.rule_category),
        ("rule_criterion", validated.rule_criterion),
        ("required_view", validated.required_view),
        ("prompt_version", validated.prompt_version),
    ):
        if not value.strip():
            raise ValueError(f"{field_name} must not be blank")
    return validated


def _coerce_terminal_status(raw_status: Any) -> ProcessingStatus | None:
    try:
        status = ProcessingStatus(raw_status)
    except ValueError:
        return None
    if status not in {
        ProcessingStatus.COMPLETED,
        ProcessingStatus.FAILED,
        ProcessingStatus.PROVIDER_UNAVAILABLE,
    }:
        return None
    return status


def _extract_and_validate_token_usage(
    raw_result: object,
    *,
    job_id: str,
    rule_id: str,
) -> TokenUsage | None:
    raw_usage = getattr(raw_result, "token_usage", None)
    if raw_usage is None:
        return None
    if isinstance(raw_usage, (str, bytes, list, tuple, set, int, float, bool)):
        logger.warning(
            "Ignored invalid token_usage payload type for job_id=%s rule_id=%s",
            job_id,
            rule_id,
        )
        return None
    try:
        validated = TokenUsage.model_validate(raw_usage, from_attributes=True)
    except ValidationError:
        logger.warning(
            "Ignored invalid token_usage telemetry for job_id=%s rule_id=%s",
            job_id,
            rule_id,
        )
        return None
    if (
        validated.input_token_count is None
        and validated.output_token_count is None
        and validated.total_token_count is None
        and validated.cost_usd is None
    ):
        return None
    return validated


class VisionAnalysisService:
    """Stateless orchestrator for Batch 2 single-rule vision analysis jobs.

    Combines input boundary validation, deterministic Pillow image quality assessment,
    versioned multi-rule Gemini inference, strict correlation/authorization validation,
    and Issue #11 error/retry classification with zero internal retries.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        analyzer: MultiRuleAnalyzerProtocol | None = None,
        analyzer_factory: AnalyzerFactory | None = None,
        quality_assessor: QualityAssessor | None = None,
        max_image_pixels: int | None = None,
    ) -> None:
        if analyzer is not None and analyzer_factory is not None:
            raise ValueError("Provide either analyzer or analyzer_factory, not both.")
        self._settings = settings
        self._analyzer = analyzer
        self._analyzer_factory = analyzer_factory
        self._quality_assessor = quality_assessor
        self._max_image_pixels = (
            max_image_pixels
            if max_image_pixels is not None
            else (
                settings.max_image_pixels
                if settings is not None
                else DEFAULT_MAX_IMAGE_PIXELS
            )
        )

    def _resolve_settings(self) -> Settings:
        return self._settings if self._settings is not None else get_settings()

    def _resolve_analyzer(self) -> MultiRuleAnalyzerProtocol:
        if self._analyzer is not None:
            return self._analyzer
        if self._analyzer_factory is not None:
            return self._analyzer_factory()
        return GeminiVisionAnalyzer(settings=self._resolve_settings())

    def _effective_model_name(self, job: AnalysisJobInput) -> str | None:
        if isinstance(job.model_name, str) and job.model_name.strip():
            return job.model_name.strip()
        analyzer_model = getattr(self._analyzer, "_model", None)
        if isinstance(analyzer_model, str) and analyzer_model.strip():
            return analyzer_model.strip()
        if self._settings is not None and self._settings.gemini_model.strip():
            return self._settings.gemini_model.strip()
        resolved = self._resolve_settings().gemini_model
        return resolved.strip() or None

    def _run_quality_check(
        self, image_bytes: bytes, media_type: AllowedMediaType
    ) -> list[QualityWarning]:
        if self._quality_assessor is not None:
            return self._quality_assessor(image_bytes, media_type)
        return assess_image_quality(
            image_bytes,
            media_type,
            max_image_pixels=self._max_image_pixels,
        )

    def _build_terminal_result(
        self,
        job: AnalysisJobInput,
        *,
        processing_status: ProcessingStatus,
        proposed_outcome: ProposedOutcome | None,
        observation: str,
        evidence_ids: list[str] | None = None,
        bounding_regions: list[BoundingRegion] | None = None,
        quality_warnings: Sequence[QualityWarning] = (),
        model_name: str | None | object = _UNSET,
        prompt_version: str | None = None,
        error_code: str | None = None,
        retryable: bool = False,
        started_at: float,
        completed_at: datetime | None = None,
        token_usage: TokenUsage | None = None,
    ) -> AnalysisJobResult:
        authorized_evidence_ids = [item.evidence_id for item in job.evidence_items]
        resolved_model_name = (
            self._effective_model_name(job)
            if model_name is _UNSET
            else model_name  # type: ignore[assignment]
        )
        finding = ProposedFindingV2(
            finding_id=_new_finding_id(),
            job_id=job.job_id,
            audit_id=job.audit_id,
            rule_id=job.rule_id,
            submission_id=job.submission_id,
            submission_version=job.submission_version,
            job_purpose=job.job_purpose,
            proof_id=job.proof_id,
            evidence_ids=(
                evidence_ids if evidence_ids is not None else authorized_evidence_ids
            ),
            processing_status=processing_status,
            proposed_outcome=proposed_outcome,
            observation=observation,
            bounding_regions=bounding_regions if bounding_regions is not None else [],
            quality_warnings=list(quality_warnings),
            advisory_only=True,
            model_name=resolved_model_name,
            prompt_version=(
                prompt_version if prompt_version is not None else job.prompt_version
            ),
            completed_at=completed_at or datetime.now(timezone.utc),
        )
        return AnalysisJobResult(
            finding=finding,
            error_code=error_code,
            retryable=retryable,
            latency_ms=_elapsed_ms(started_at),
            token_usage=token_usage,
        )

    def _validate_and_finalize_result(
        self,
        job: AnalysisJobInput,
        raw_result: object,
        *,
        aggregated_warnings: Sequence[QualityWarning],
        started_at: float,
    ) -> AnalysisJobResult:
        token_usage = _extract_and_validate_token_usage(
            raw_result,
            job_id=job.job_id,
            rule_id=job.rule_id,
        )
        raw_finding = getattr(raw_result, "finding", None)
        if raw_finding is None:
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned an invalid result without a finding payload.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        authorized_ids = {item.evidence_id for item in job.evidence_items}

        raw_finding_id = getattr(raw_finding, "finding_id", None)
        if not isinstance(raw_finding_id, str) or not raw_finding_id.strip():
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned a finding with an empty finding_id.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        if getattr(raw_finding, "advisory_only", None) is not True:
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer violated the advisory_only=True invariant.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        if (
            getattr(raw_finding, "job_id", None) != job.job_id
            or getattr(raw_finding, "audit_id", None) != job.audit_id
            or getattr(raw_finding, "rule_id", None) != job.rule_id
            or getattr(raw_finding, "submission_id", None) != job.submission_id
            or getattr(raw_finding, "submission_version", None) != job.submission_version
            or getattr(raw_finding, "proof_id", None) != job.proof_id
        ):
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned mismatched job, audit, rule, submission, or proof identifiers.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        raw_job_purpose = getattr(raw_finding, "job_purpose", None)
        if raw_job_purpose is None:
            if job.job_purpose == JobPurpose.CORRECTION_COMPARISON:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Vision analyzer omitted job_purpose for a correction_comparison job.",
                    quality_warnings=aggregated_warnings,
                    error_code="schema_validation_failed",
                    retryable=False,
                    started_at=started_at,
                )
        elif raw_job_purpose != job.job_purpose:
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned a mismatched job_purpose.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        status = _coerce_terminal_status(getattr(raw_finding, "processing_status", None))
        if status is None:
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned a non-terminal or invalid processing status.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        raw_evidence_ids = getattr(raw_finding, "evidence_ids", None)
        if not isinstance(raw_evidence_ids, list) or not all(
            isinstance(ev_id, str) and ev_id.strip() for ev_id in raw_evidence_ids
        ):
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned an invalid evidence_ids list.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        for ev_id in raw_evidence_ids:
            if ev_id not in authorized_ids:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Vision analyzer returned an unauthorized evidence_id reference.",
                    quality_warnings=aggregated_warnings,
                    error_code="invalid_evidence_ref",
                    retryable=False,
                    started_at=started_at,
                )

        raw_regions = getattr(raw_finding, "bounding_regions", None)
        if raw_regions is None:
            raw_regions = []
        if not isinstance(raw_regions, list):
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned a non-list bounding_regions field.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        validated_regions: list[BoundingRegion] = []
        for region_item in raw_regions:
            region_ev_id = (
                region_item.get("evidence_id")
                if isinstance(region_item, dict)
                else getattr(region_item, "evidence_id", None)
            )
            if not isinstance(region_ev_id, str) or region_ev_id not in authorized_ids:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Vision analyzer bounding region referenced an unauthorized evidence_id.",
                    quality_warnings=aggregated_warnings,
                    error_code="invalid_evidence_ref",
                    retryable=False,
                    started_at=started_at,
                )
            try:
                region = BoundingRegion.model_validate(
                    region_item, from_attributes=True
                )
            except ValidationError:
                logger.warning(
                    "Suppressed invalid bounding region geometry for job_id=%s rule_id=%s",
                    job.job_id,
                    job.rule_id,
                )
                continue
            validated_regions.append(region)

        raw_observation = getattr(raw_finding, "observation", None)
        if (
            not isinstance(raw_observation, str)
            or not raw_observation.strip()
            or len(raw_observation) > MAX_OBSERVATION_LENGTH
        ):
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned an observation outside the 1-500 character contract.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        raw_error_code = getattr(raw_result, "error_code", None)
        raw_retryable = getattr(raw_result, "retryable", False)
        if not isinstance(raw_retryable, bool):
            return self._build_terminal_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analyzer returned a non-boolean retryable flag.",
                quality_warnings=aggregated_warnings,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
            )

        raw_outcome = getattr(raw_finding, "proposed_outcome", None)
        validated_outcome: ProposedOutcome | None = None
        if status == ProcessingStatus.COMPLETED:
            try:
                validated_outcome = (
                    raw_outcome
                    if isinstance(raw_outcome, ProposedOutcome)
                    else ProposedOutcome(raw_outcome)
                )
            except ValueError:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Completed vision finding did not provide a valid proposed_outcome.",
                    quality_warnings=aggregated_warnings,
                    error_code="schema_validation_failed",
                    retryable=False,
                    started_at=started_at,
                )
            if raw_error_code is not None or raw_retryable:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Completed vision finding cannot carry an error_code or retryable=True.",
                    quality_warnings=aggregated_warnings,
                    error_code="schema_validation_failed",
                    retryable=False,
                    started_at=started_at,
                )
            canonical_error_code = None
            canonical_retryable = False
        else:
            if raw_outcome is not None:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Non-completed vision finding must have proposed_outcome=None.",
                    quality_warnings=aggregated_warnings,
                    error_code="schema_validation_failed",
                    retryable=False,
                    started_at=started_at,
                )
            if validated_regions:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Non-completed vision finding cannot carry bounding_regions.",
                    quality_warnings=aggregated_warnings,
                    error_code="schema_validation_failed",
                    retryable=False,
                    started_at=started_at,
                )
            if not isinstance(raw_error_code, str) or raw_error_code not in ALL_ERROR_CODES:
                return self._build_terminal_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Vision analyzer returned an unknown or missing error_code.",
                    quality_warnings=aggregated_warnings,
                    error_code="schema_validation_failed",
                    retryable=False,
                    started_at=started_at,
                )
            if raw_error_code in TRANSIENT_PROVIDER_ERROR_CODES:
                status = ProcessingStatus.PROVIDER_UNAVAILABLE
                canonical_retryable = True
            elif raw_error_code in PERMANENT_PROVIDER_ERROR_CODES:
                status = ProcessingStatus.PROVIDER_UNAVAILABLE
                canonical_retryable = False
            else:
                status = ProcessingStatus.FAILED
                canonical_retryable = False
            canonical_error_code = raw_error_code

        if status == ProcessingStatus.COMPLETED and validated_outcome is not None:
            validated_regions = filter_valid_bounding_regions(
                validated_regions,
                proposed_outcome=validated_outcome,
                observation=raw_observation,
                job_id=job.job_id,
                rule_id=job.rule_id,
            )

        raw_warnings = getattr(raw_finding, "quality_warnings", None)
        combined_warnings: list[QualityWarning] = list(aggregated_warnings)
        if isinstance(raw_warnings, list):
            for warning_item in raw_warnings:
                try:
                    validated_warning = QualityWarning.model_validate(
                        warning_item, from_attributes=True
                    )
                except ValidationError:
                    return self._build_terminal_result(
                        job,
                        processing_status=ProcessingStatus.FAILED,
                        proposed_outcome=None,
                        observation="Vision analyzer returned an unsupported quality_warning entry.",
                        quality_warnings=aggregated_warnings,
                        error_code="schema_validation_failed",
                        retryable=False,
                        started_at=started_at,
                    )
                combined_warnings.append(validated_warning)
        final_warnings = _dedupe_quality_warnings(combined_warnings)

        deduped_evidence_ids = list(dict.fromkeys(raw_evidence_ids))
        for region in validated_regions:
            if region.evidence_id not in deduped_evidence_ids:
                deduped_evidence_ids.append(region.evidence_id)

        raw_model_name = getattr(raw_finding, "model_name", None)
        final_model_name = (
            raw_model_name.strip()
            if isinstance(raw_model_name, str) and raw_model_name.strip()
            else self._effective_model_name(job)
        )
        raw_prompt_version = getattr(raw_finding, "prompt_version", None)
        final_prompt_version = (
            raw_prompt_version.strip()
            if isinstance(raw_prompt_version, str) and raw_prompt_version.strip()
            else job.prompt_version
        )
        raw_completed_at = getattr(raw_finding, "completed_at", None)
        final_completed_at = (
            raw_completed_at
            if isinstance(raw_completed_at, datetime)
            else datetime.now(timezone.utc)
        )

        final_finding = ProposedFindingV2(
            finding_id=raw_finding_id,
            job_id=job.job_id,
            audit_id=job.audit_id,
            rule_id=job.rule_id,
            submission_id=job.submission_id,
            submission_version=job.submission_version,
            job_purpose=job.job_purpose,
            proof_id=job.proof_id,
            evidence_ids=deduped_evidence_ids,
            processing_status=status,
            proposed_outcome=validated_outcome,
            observation=raw_observation,
            bounding_regions=validated_regions if status == ProcessingStatus.COMPLETED else [],
            quality_warnings=final_warnings,
            advisory_only=True,
            model_name=final_model_name,
            prompt_version=final_prompt_version,
            completed_at=final_completed_at,
        )
        return AnalysisJobResult(
            finding=final_finding,
            error_code=canonical_error_code,
            retryable=canonical_retryable,
            latency_ms=_elapsed_ms(started_at),
            token_usage=token_usage,
        )

    def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
        """Execute end-to-end validation, quality checks, and single-attempt Gemini analysis."""
        started_at = time.monotonic()
        validated_job = _validate_job_input(job)

        if validated_job.verification_mode == VerificationMode.MANUAL_ONLY:
            return self._build_terminal_result(
                validated_job,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.NEEDS_REVIEW,
                observation="Rule requires manual auditor verification; visual AI skipped.",
                evidence_ids=[item.evidence_id for item in validated_job.evidence_items],
                bounding_regions=[],
                quality_warnings=[],
                model_name=None,
                error_code=None,
                retryable=False,
                started_at=started_at,
                token_usage=None,
            )

        if validate_job_rule_inputs(validated_job) == "missing_reference_image":
            return self._build_terminal_result(
                validated_job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation=(
                    "Rule requires an approved reference image for comparison, "
                    "but none was supplied in the job input."
                ),
                error_code="missing_reference_image",
                retryable=False,
                started_at=started_at,
            )

        if not validated_job.evidence_items:
            if validated_job.job_purpose == JobPurpose.CORRECTION_COMPARISON:
                observation = (
                    "No corrective proof photographs were supplied for AFTER comparison. "
                    "Submit a new corrective proof photograph; an approved reference image "
                    "cannot substitute for corrective proof."
                    if validated_job.reference_image is not None
                    else (
                        "No corrective proof photographs were supplied for AFTER comparison. "
                        "Retake and submit a current corrective proof photograph matching the required view."
                    )
                )
                return self._build_terminal_result(
                    validated_job,
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
                    observation=observation,
                    evidence_ids=[],
                    bounding_regions=[],
                    quality_warnings=[],
                    model_name=None,
                    error_code=None,
                    retryable=False,
                    started_at=started_at,
                    token_usage=None,
                )
            return self._build_terminal_result(
                validated_job,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
                observation=(
                    "No authorized evidence photographs were supplied for this rule, "
                    "so compliance cannot be verified."
                ),
                evidence_ids=[],
                bounding_regions=[],
                quality_warnings=[],
                error_code=None,
                retryable=False,
                started_at=started_at,
            )

        for original_item in validated_job.original_evidence_items:
            try:
                self._run_quality_check(original_item.image_bytes, original_item.media_type)
            except UnreadableImageError:
                logger.warning(
                    "Unreadable original evidence image rejected for job_id=%s rule_id=%s evidence_id=%s",
                    validated_job.job_id,
                    validated_job.rule_id,
                    original_item.evidence_id,
                )
                return self._build_terminal_result(
                    validated_job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation=(
                        f"Original evidence image '{original_item.evidence_id}' is corrupt, "
                        "unreadable, or does not match its declared media type."
                    ),
                    error_code="invalid_image",
                    retryable=False,
                    started_at=started_at,
                )
            except Exception as exc:
                logger.warning(
                    "Unexpected quality check failure on original evidence for job_id=%s rule_id=%s (%s)",
                    validated_job.job_id,
                    validated_job.rule_id,
                    type(exc).__name__,
                )
                return self._build_terminal_result(
                    validated_job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Local image quality assessment failed unexpectedly.",
                    error_code="internal_error",
                    retryable=False,
                    started_at=started_at,
                )

        collected_warnings: list[QualityWarning] = []
        for item in validated_job.evidence_items:
            try:
                warnings_for_item = self._run_quality_check(
                    item.image_bytes, item.media_type
                )
            except UnreadableImageError:
                logger.warning(
                    "Unreadable evidence image rejected for job_id=%s rule_id=%s evidence_id=%s",
                    validated_job.job_id,
                    validated_job.rule_id,
                    item.evidence_id,
                )
                return self._build_terminal_result(
                    validated_job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation=(
                        f"Evidence image '{item.evidence_id}' is corrupt, unreadable, "
                        "or does not match its declared media type."
                    ),
                    error_code="invalid_image",
                    retryable=False,
                    started_at=started_at,
                )
            except Exception as exc:
                logger.warning(
                    "Unexpected quality assessment failure for job_id=%s rule_id=%s (%s)",
                    validated_job.job_id,
                    validated_job.rule_id,
                    type(exc).__name__,
                )
                return self._build_terminal_result(
                    validated_job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Local image quality assessment failed unexpectedly.",
                    error_code="internal_error",
                    retryable=False,
                    started_at=started_at,
                )
            collected_warnings.extend(warnings_for_item)

        aggregated_warnings = _dedupe_quality_warnings(collected_warnings)

        try:
            validate_prompt_version(validated_job.prompt_version)
        except UnsupportedPromptVersionError as exc:
            return self._build_terminal_result(
                validated_job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation=str(exc),
                quality_warnings=aggregated_warnings,
                error_code="unsupported_prompt_version",
                retryable=False,
                started_at=started_at,
            )

        try:
            analyzer = self._resolve_analyzer()
            raw_result = analyzer.analyze_multirule(
                validated_job,
                quality_warnings=aggregated_warnings,
            )
        except Exception as exc:
            logger.warning(
                "Vision analyzer raised an unhandled exception for job_id=%s rule_id=%s (%s)",
                validated_job.job_id,
                validated_job.rule_id,
                type(exc).__name__,
            )
            return self._build_terminal_result(
                validated_job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision analysis failed due to an unexpected internal error.",
                quality_warnings=aggregated_warnings,
                error_code="internal_error",
                retryable=False,
                started_at=started_at,
            )

        return self._validate_and_finalize_result(
            validated_job,
            raw_result,
            aggregated_warnings=aggregated_warnings,
            started_at=started_at,
        )
