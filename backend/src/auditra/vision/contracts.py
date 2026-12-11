"""Typed Batch 1 vision analysis contracts.

This module intentionally has zero runtime dependencies on FastAPI, database
connections, filesystem paths, or external AI SDKs.
"""

from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, Field, model_validator

AllowedMediaType = Literal["image/jpeg", "image/png", "image/webp"]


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
    """Interface implemented by future Batch 1 vision adapters (e.g. Gemini)."""

    def analyze(self, request: AnalysisRequest) -> ProposedFinding:
        """Evaluate an evidence image against a single rule criterion."""
        ...
