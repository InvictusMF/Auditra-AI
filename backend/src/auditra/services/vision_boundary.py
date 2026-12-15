"""Backend-side provisional Batch 2 vision integration boundary (Issue #10 <-> #11).

Keeps `backend/src/auditra/vision/**` untouched during Phase 2 while allowing
deterministic dependency injection for tests and clean Phase 3 wiring.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field, model_validator

from auditra.vision.contracts import (
    AllowedMediaType,
    ProcessingStatus,
    ProposedOutcome,
)

B2AllowedUploadMediaType = Literal["image/jpeg", "image/png"]


class QualityWarningCode(StrEnum):
    """Provisional Issue #11 quality warning codes."""

    LOW_RESOLUTION = "low_resolution"
    BLURRY = "blurry"
    TOO_DARK = "too_dark"
    TOO_BRIGHT = "too_bright"
    FRAMING_WARNING = "framing_warning"
    AMBIGUOUS_VIEW = "ambiguous_view"


class QualityWarning(BaseModel):
    """Non-blocking photographic quality guidance."""

    code: QualityWarningCode
    severity: Literal["warning"] = "warning"
    guidance: str = Field(min_length=1, max_length=240)


class BoundingRegion(BaseModel):
    """Normalized [0.0, 1.0] top-left-origin bounding region for an evidence image."""

    evidence_id: str = Field(min_length=1)
    label: str = Field(min_length=1, max_length=80)
    x_min: float = Field(ge=0.0, le=1.0)
    y_min: float = Field(ge=0.0, le=1.0)
    x_max: float = Field(ge=0.0, le=1.0)
    y_max: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_positive_area(self) -> "BoundingRegion":
        if self.x_min >= self.x_max or self.y_min >= self.y_max:
            raise ValueError("Bounding region must satisfy x_min < x_max and y_min < y_max.")
        return self


class EvidenceInput(BaseModel):
    """Authorized evidence bytes passed from the worker to the analysis service."""

    evidence_id: str = Field(min_length=1)
    image_bytes: bytes = Field(min_length=1)
    media_type: AllowedMediaType


class ReferenceImageInput(BaseModel):
    """Authorized approved reference image passed for comparative rules."""

    reference_image_id: str = Field(min_length=1)
    image_bytes: bytes = Field(min_length=1)
    media_type: B2AllowedUploadMediaType


class AnalysisJobInput(BaseModel):
    """Input payload matching provisional Issue #11 `AnalysisJobInput` contract."""

    job_id: str = Field(min_length=1)
    audit_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    submission_version: int = Field(ge=1)
    rule_id: str = Field(min_length=1)
    rule_version: str = Field(min_length=1)
    rule_category: str = Field(min_length=1)
    rule_criterion: str = Field(min_length=1)
    required_view: str = Field(min_length=1)
    na_eligible: bool = False
    evidence_items: list[EvidenceInput] = Field(min_length=1)
    reference_image: ReferenceImageInput | None = None
    prompt_version: str = Field(min_length=1)
    model_name: str | None = None


class ProposedFindingV2(BaseModel):
    """Structured Batch 2 advisory finding returned by the multi-rule vision service."""

    finding_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    audit_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    submission_id: str = Field(min_length=1)
    submission_version: int = Field(ge=1)
    evidence_ids: list[str] = Field(default_factory=list)
    processing_status: ProcessingStatus
    proposed_outcome: ProposedOutcome | None = None
    observation: str = Field(min_length=1, max_length=500)
    bounding_regions: list[BoundingRegion] = Field(default_factory=list)
    quality_warnings: list[QualityWarning] = Field(default_factory=list)
    advisory_only: Literal[True] = True
    model_name: str | None = None
    prompt_version: str | None = None

    @model_validator(mode="after")
    def _validate_outcome_matches_status(self) -> "ProposedFindingV2":
        if self.processing_status == ProcessingStatus.COMPLETED and self.proposed_outcome is None:
            raise ValueError("proposed_outcome is required when processing_status is 'completed'.")
        if self.processing_status != ProcessingStatus.COMPLETED and self.proposed_outcome is not None:
            raise ValueError("proposed_outcome must be null unless processing_status is 'completed'.")
        return self


class AnalysisJobResult(BaseModel):
    """Result envelope returned by `VisionAnalysisService.analyze_job`."""

    finding: ProposedFindingV2
    error_code: str | None = None
    retryable: bool = False
    latency_ms: int | None = None


@runtime_checkable
class QualityAssessorProtocol(Protocol):
    """Provisional callable boundary matching Issue #11 `assess_image_quality`."""

    def __call__(
        self, image_bytes: bytes, media_type: AllowedMediaType
    ) -> list[QualityWarning]:
        ...


@runtime_checkable
class MultiRuleJobAnalyzerProtocol(Protocol):
    """Provisional protocol matching Issue #11 `VisionAnalysisService.analyze_job`."""

    def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
        ...


def noop_quality_assessor(
    image_bytes: bytes, media_type: AllowedMediaType
) -> list[QualityWarning]:
    """Default no-op quality assessor used until Issue #11 quality module is integrated."""
    del image_bytes, media_type
    return []


class UnavailableVisionJobAnalyzer:
    """Fail-closed default analyzer when Batch 2 VisionAnalysisService (#11) is not yet integrated."""

    def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
        return AnalysisJobResult(
            finding=ProposedFindingV2(
                finding_id=f"fnd_unavail_{job.job_id[:12]}",
                job_id=job.job_id,
                audit_id=job.audit_id,
                rule_id=job.rule_id,
                submission_id=job.submission_id,
                submission_version=job.submission_version,
                evidence_ids=[item.evidence_id for item in job.evidence_items],
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation=(
                    "Multi-rule vision analysis service (#11) is not yet integrated; "
                    "manual auditor review remains available."
                ),
                bounding_regions=[],
                quality_warnings=[],
                advisory_only=True,
                model_name=job.model_name,
                prompt_version=job.prompt_version,
            ),
            error_code="missing_credentials",
            retryable=False,
            latency_ms=0,
        )
