"""Typed Batch 1 and Batch 2 vision analysis contracts.

This module intentionally has zero runtime dependencies on FastAPI, database
connections, filesystem paths, or external AI SDKs.
"""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, Field, field_serializer, field_validator, model_validator

AllowedMediaType = Literal["image/jpeg", "image/png", "image/webp"]


def _require_non_blank(value: str, field_name: str) -> str:
    if not value.strip():
        raise ValueError(f"{field_name} must not be blank")
    return value


class ProcessingStatus(StrEnum):
    """Lifecycle state of an analysis job, separate from the visual outcome."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    FAILED = "failed"


class ProposedOutcome(StrEnum):
    """Advisory visual outcome produced only when analysis completes."""

    PASS = "pass"
    FAIL = "fail"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    NEEDS_REVIEW = "needs_review"


class AnalysisRequest(BaseModel):
    """Input payload passed to a vision analyzer implementation."""

    audit_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    rule_criterion: str = Field(min_length=1)
    required_view: str = Field(min_length=1)
    evidence_id: str = Field(min_length=1)
    image_bytes: bytes = Field(min_length=1)
    media_type: AllowedMediaType


class ProposedFinding(BaseModel):
    """Advisory finding proposal returned for auditor review."""

    finding_id: str = Field(min_length=1)
    audit_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    evidence_id: str = Field(min_length=1)
    processing_status: ProcessingStatus
    proposed_outcome: ProposedOutcome | None = None
    observation: str = Field(min_length=1, max_length=500)
    advisory_only: Literal[True] = True

    @model_validator(mode="after")
    def validate_outcome_matches_processing_status(self) -> "ProposedFinding":
        """Enforce that outcomes exist only on completed analyses."""
        if (
            self.processing_status == ProcessingStatus.COMPLETED
            and self.proposed_outcome is None
        ):
            raise ValueError(
                "proposed_outcome is required when processing_status is 'completed'"
            )
        if (
            self.processing_status != ProcessingStatus.COMPLETED
            and self.proposed_outcome is not None
        ):
            raise ValueError(
                "proposed_outcome must be null unless processing_status is 'completed'"
            )
        return self


class VisionAnalyzer(Protocol):
    """Interface implemented by Batch 1 single-image vision adapters (e.g. Gemini)."""

    def analyze(self, request: AnalysisRequest) -> ProposedFinding:
        """Evaluate an evidence image against a single rule criterion."""
        ...


class QualityWarningCode(StrEnum):
    """Non-blocking photographic quality warning codes aligned with frontend UI."""

    LOW_RESOLUTION = "low_resolution"
    BLURRY = "blurry"
    TOO_DARK = "too_dark"
    TOO_BRIGHT = "too_bright"
    FRAMING_WARNING = "framing_warning"
    AMBIGUOUS_VIEW = "ambiguous_view"


class QualityWarning(BaseModel):
    """Actionable, non-blocking photographic quality warning."""

    code: QualityWarningCode
    severity: Literal["warning"] = "warning"
    guidance: str = Field(min_length=1, max_length=240)

    @field_validator("guidance")
    @classmethod
    def validate_non_blank_guidance(cls, value: str) -> str:
        return _require_non_blank(value, "guidance")


class BoundingRegion(BaseModel):
    """Normalized top-left bounding box within EXIF-oriented image bounds [0.0, 1.0]."""

    evidence_id: str = Field(min_length=1)
    label: str = Field(min_length=1, max_length=80)
    x_min: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    y_min: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    x_max: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    y_max: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @field_validator("evidence_id")
    @classmethod
    def validate_non_blank_evidence_id(cls, value: str) -> str:
        return _require_non_blank(value, "evidence_id")

    @field_validator("label")
    @classmethod
    def validate_non_blank_label(cls, value: str) -> str:
        return _require_non_blank(value, "label")

    @model_validator(mode="after")
    def validate_positive_box_area(self) -> "BoundingRegion":
        """Enforce strictly positive width and height."""
        if self.x_min >= self.x_max:
            raise ValueError("x_min must be strictly less than x_max")
        if self.y_min >= self.y_max:
            raise ValueError("y_min must be strictly less than y_max")
        return self


class EvidenceInput(BaseModel):
    """Authorized evidence image payload supplied to Batch 2 multi-rule analysis."""

    evidence_id: str = Field(min_length=1)
    image_bytes: bytes = Field(min_length=1)
    media_type: AllowedMediaType

    @field_validator("evidence_id")
    @classmethod
    def validate_non_blank_evidence_id(cls, value: str) -> str:
        return _require_non_blank(value, "evidence_id")


class ReferenceImageInput(BaseModel):
    """Optional approved reference image payload for comparison rules."""

    reference_image_id: str = Field(min_length=1)
    image_bytes: bytes = Field(min_length=1)
    media_type: AllowedMediaType

    @field_validator("reference_image_id")
    @classmethod
    def validate_non_blank_reference_image_id(cls, value: str) -> str:
        return _require_non_blank(value, "reference_image_id")


class AnalysisJobInput(BaseModel):
    """Input payload passed by the worker to Batch 2 multi-rule vision analysis."""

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
    evidence_items: list[EvidenceInput] = Field(default_factory=list)
    reference_image: ReferenceImageInput | None = None
    reference_image_required: bool = False
    prompt_version: str = Field(default="b2-v1.0", min_length=1)
    model_name: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_unique_evidence_ids(self) -> "AnalysisJobInput":
        """Reject duplicate evidence_id entries within a single rule job."""
        seen: set[str] = set()
        for item in self.evidence_items:
            if item.evidence_id in seen:
                raise ValueError(
                    f"Duplicate evidence_id in analysis job input: {item.evidence_id}"
                )
            seen.add(item.evidence_id)
        return self


class ProposedFindingV2(BaseModel):
    """Batch 2 multi-rule advisory finding returned for persistence and auditor review."""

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
    model_name: str | None = Field(default=None, min_length=1)
    prompt_version: str | None = Field(default=None, min_length=1)
    completed_at: datetime | None = None

    @field_validator("observation")
    @classmethod
    def validate_non_blank_observation(cls, value: str) -> str:
        return _require_non_blank(value, "observation")

    @field_validator("evidence_ids")
    @classmethod
    def validate_non_blank_evidence_ids(cls, value: list[str]) -> list[str]:
        return [_require_non_blank(item, "evidence_ids entry") for item in value]

    @field_serializer("completed_at")
    def serialize_completed_at(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        utc_value = (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
        return utc_value.isoformat().replace("+00:00", "Z")

    @model_validator(mode="after")
    def validate_finding_invariants(self) -> "ProposedFindingV2":
        """Enforce status/outcome consistency and authorized bounding region IDs."""
        if (
            self.processing_status == ProcessingStatus.COMPLETED
            and self.proposed_outcome is None
        ):
            raise ValueError(
                "proposed_outcome is required when processing_status is 'completed'"
            )
        if (
            self.processing_status != ProcessingStatus.COMPLETED
            and self.proposed_outcome is not None
        ):
            raise ValueError(
                "proposed_outcome must be null unless processing_status is 'completed'"
            )
        if (
            self.processing_status != ProcessingStatus.COMPLETED
            and self.bounding_regions
        ):
            raise ValueError(
                "bounding_regions must be empty unless processing_status is 'completed'"
            )
        allowed_evidence_ids = set(self.evidence_ids)
        for region in self.bounding_regions:
            if region.evidence_id not in allowed_evidence_ids:
                raise ValueError(
                    "bounding_regions references unauthorized evidence_id: "
                    f"{region.evidence_id}"
                )
        return self


class TokenUsage(BaseModel):
    """Optional token usage and verified cost telemetry for an analysis job."""

    input_token_count: int | None = Field(default=None, ge=0)
    output_token_count: int | None = Field(default=None, ge=0)
    total_token_count: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)

    @field_validator(
        "input_token_count",
        "output_token_count",
        "total_token_count",
        mode="before",
    )
    @classmethod
    def reject_boolean_token_counts(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Token count must be an integer, not a boolean")
        return value

    @field_validator("cost_usd", mode="before")
    @classmethod
    def reject_boolean_cost(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("cost_usd must be a number, not a boolean")
        return value

    @model_validator(mode="after")
    def validate_total_against_components(self) -> "TokenUsage":
        """Ensure total_token_count is never less than known component counts."""
        if self.total_token_count is not None:
            known_components_sum = (self.input_token_count or 0) + (
                self.output_token_count or 0
            )
            if self.total_token_count < known_components_sum:
                raise ValueError(
                    "total_token_count must be at least input_token_count + output_token_count"
                )
        return self


class AnalysisJobResult(BaseModel):
    """Structured execution envelope returned by VisionAnalysisService.analyze_job."""

    finding: ProposedFindingV2
    error_code: str | None = Field(default=None, min_length=1)
    retryable: bool = False
    latency_ms: int | None = Field(default=None, ge=0)
    token_usage: TokenUsage | None = None

    @model_validator(mode="after")
    def validate_error_and_retry_state(self) -> "AnalysisJobResult":
        """Enforce retryability and error_code invariants across processing statuses."""
        status = self.finding.processing_status
        if status == ProcessingStatus.COMPLETED:
            if self.error_code is not None:
                raise ValueError(
                    "error_code must be null when processing_status is 'completed'"
                )
            if self.retryable:
                raise ValueError(
                    "retryable must be false when processing_status is 'completed'"
                )
        elif status == ProcessingStatus.FAILED:
            if self.retryable:
                raise ValueError(
                    "retryable must be false when processing_status is 'failed'"
                )
            if self.error_code is None:
                raise ValueError(
                    "error_code is required when processing_status is 'failed'"
                )
        elif status == ProcessingStatus.PROVIDER_UNAVAILABLE and self.error_code is None:
            raise ValueError(
                "error_code is required when processing_status is 'provider_unavailable'"
            )
        return self


class MultiRuleVisionService(Protocol):
    """Batch 2 multi-rule analysis service interface consumed by the worker."""

    def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
        """Evaluate evidence items and optional reference image for a rule job."""
        ...
