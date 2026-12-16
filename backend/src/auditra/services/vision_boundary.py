"""Backend-side Batch 2 vision integration boundary (Issue #10 <-> #11).

Re-exports canonical contract models from `auditra.vision.contracts` so the
worker, API upload endpoints, and `VisionAnalysisService` share one Pydantic
model hierarchy without cross-layer conversion drift.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Protocol, runtime_checkable

from auditra.config import Settings
from auditra.vision.contracts import (
    AllowedMediaType,
    AnalysisJobInput,
    AnalysisJobResult,
    BoundingRegion,
    EvidenceInput,
    MultiRuleVisionService,
    ProcessingStatus,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    QualityWarningCode,
    ReferenceImageInput,
    TokenUsage,
)
from auditra.vision.gemini import GeminiVisionAnalyzer
from auditra.vision.quality import assess_image_quality
from auditra.vision.service import VisionAnalysisService

B2AllowedUploadMediaType = Literal["image/jpeg", "image/png"]


@runtime_checkable
class QualityAssessorProtocol(Protocol):
    """Callable boundary matching `auditra.vision.quality.assess_image_quality`."""

    def __call__(
        self, image_bytes: bytes, media_type: AllowedMediaType
    ) -> list[QualityWarning]:
        ...


@runtime_checkable
class MultiRuleJobAnalyzerProtocol(Protocol):
    """Protocol matching `VisionAnalysisService.analyze_job`."""

    def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
        ...


def build_default_quality_assessor(settings: Settings) -> QualityAssessorProtocol:
    """Build the default local Pillow image quality assessor honoring configured pixel bounds."""

    def _assess(
        image_bytes: bytes, media_type: AllowedMediaType
    ) -> list[QualityWarning]:
        return assess_image_quality(
            image_bytes,
            media_type,
            max_image_pixels=settings.max_image_pixels,
        )

    return _assess


def build_default_vision_service(
    settings: Settings,
    *,
    reuse_client: bool = False,
) -> VisionAnalysisService:
    """Build the canonical Batch 2 `VisionAnalysisService` configured from `Settings`."""
    analyzer = GeminiVisionAnalyzer(settings=settings) if reuse_client else None
    return VisionAnalysisService(
        settings=settings,
        analyzer=analyzer,
        max_image_pixels=settings.max_image_pixels,
    )


def noop_quality_assessor(
    image_bytes: bytes, media_type: AllowedMediaType
) -> list[QualityWarning]:
    """Explicit test-only no-op quality assessor."""
    del image_bytes, media_type
    return []


class UnavailableVisionJobAnalyzer:
    """Explicit test double simulating an unavailable vision provider."""

    def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
        model_name = (
            job.model_name.strip()
            if isinstance(job.model_name, str) and job.model_name.strip()
            else None
        )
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
                    "Multi-rule vision analysis service is currently unavailable; "
                    "manual auditor review remains available."
                ),
                bounding_regions=[],
                quality_warnings=[],
                advisory_only=True,
                model_name=model_name,
                prompt_version=job.prompt_version,
                completed_at=datetime.now(timezone.utc),
            ),
            error_code="missing_credentials",
            retryable=False,
            latency_ms=0,
        )


__all__ = [
    "AllowedMediaType",
    "AnalysisJobInput",
    "AnalysisJobResult",
    "B2AllowedUploadMediaType",
    "BoundingRegion",
    "EvidenceInput",
    "MultiRuleJobAnalyzerProtocol",
    "MultiRuleVisionService",
    "ProcessingStatus",
    "ProposedFindingV2",
    "ProposedOutcome",
    "QualityAssessorProtocol",
    "QualityWarning",
    "QualityWarningCode",
    "ReferenceImageInput",
    "TokenUsage",
    "UnavailableVisionJobAnalyzer",
    "build_default_quality_assessor",
    "build_default_vision_service",
    "noop_quality_assessor",
]
