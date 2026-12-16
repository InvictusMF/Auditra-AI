"""Standalone batch evaluation runners for Batch 1 (4-photo) and Batch 2 (multi-rule)."""

from __future__ import annotations

import argparse
from collections.abc import Callable
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from typing import Any, Literal, Sequence
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from auditra.config import BACKEND_DIR, Settings, get_settings
from auditra.services.image_validation import ImageValidationError, validate_image_bytes
from auditra.vision.cli import detect_media_type
from auditra.vision.contracts import (
    AllowedMediaType,
    AnalysisJobInput,
    AnalysisJobResult,
    AnalysisRequest,
    EvidenceInput,
    ProcessingStatus,
    ProposedOutcome,
    ReferenceImageInput,
    TokenUsage,
    VisionAnalyzer,
)
from auditra.vision.gemini import GeminiVisionAnalyzer
from auditra.vision.intake import (
    format_intake_summary,
    resolve_safe_dataset_file,
    validate_batch2_intake,
    write_intake_report,
)
from auditra.vision.prompts import DEFAULT_PROMPT_VERSION
from auditra.vision.service import MultiRuleAnalyzerProtocol, VisionAnalysisService

DEFAULT_PHOTOS_DIR = BACKEND_DIR / "evaluation" / "counter_photos"
DEFAULT_MANIFEST_PATH = DEFAULT_PHOTOS_DIR / "manifest.json"
DEFAULT_REPORTS_DIR = BACKEND_DIR / "evaluation" / "reports"

DEFAULT_BATCH2_DATASET_DIR = BACKEND_DIR / "evaluation" / "batch2_pilot"
DEFAULT_BATCH2_MANIFEST_PATH = DEFAULT_BATCH2_DATASET_DIR / "manifest.json"
DEFAULT_BATCH2_REPORTS_DIR = DEFAULT_BATCH2_DATASET_DIR / "reports"

ResultCategory = Literal[
    "correct_prediction",
    "incorrect_prediction",
    "provider_error",
    "processing_error",
    "input_error",
]

SplitName = Literal["dev", "held_out"]
SplitSelector = Literal["dev", "held_out", "all"]
ReviewMethodology = Literal["dual_reviewer", "single_reviewer"]

OUTCOME_ORDER: tuple[ProposedOutcome, ...] = (
    ProposedOutcome.PASS,
    ProposedOutcome.FAIL,
    ProposedOutcome.INSUFFICIENT_EVIDENCE,
    ProposedOutcome.NEEDS_REVIEW,
)

BINARY_CONFUSION_DEFINITION = (
    "Binary FP/FN are computed over completed cases where expected_outcome and "
    "actual_outcome are in {'pass', 'fail'}: positive='fail' (non-compliant), "
    "negative='pass' (compliant). False positive = expected 'pass' & actual 'fail'; "
    "false negative = expected 'fail' & actual 'pass'. See confusion_matrix for all four classes."
)

_SCHEMA_FAILURE_ERROR_CODES = frozenset(
    {
        "empty_output",
        "malformed_json",
        "schema_validation_failed",
        "invalid_evidence_ref",
    }
)

CSV_COLUMNS = (
    "case_id",
    "image",
    "expected_outcome",
    "processing_status",
    "actual_outcome",
    "result_category",
    "outcome_match",
    "finding_id",
    "observation",
    "description",
)

BATCH2_CSV_COLUMNS = (
    "run_id",
    "evaluation_mode",
    "split",
    "case_id",
    "scene_id",
    "outlet_id",
    "rule_id",
    "evidence_image_ids",
    "reference_image_id",
    "expected_outcome",
    "processing_status",
    "actual_outcome",
    "result_category",
    "outcome_match",
    "error_code",
    "retryable",
    "latency_ms",
    "quality_warning_codes",
    "bounding_region_count",
    "finding_id",
    "annotation_status",
    "usage_available",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "estimated_cost_usd",
    "observation",
)


# ---------------------------------------------------------------------------
# Batch 1 Models & Runner (preserved for full backward compatibility)
# ---------------------------------------------------------------------------


class EvaluationCase(BaseModel):
    """Single labeled evaluation case from Batch 1 `manifest.json`."""

    case_id: str = Field(min_length=1)
    image: str = Field(min_length=1)
    expected_outcome: ProposedOutcome
    description: str = Field(min_length=1)
    provenance: str = ""


class EvaluationManifest(BaseModel):
    """Dataset manifest for Batch 1 counter-photo evaluation."""

    audit_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    rule_criterion: str = Field(min_length=1)
    required_view: str = Field(min_length=1)
    cases: list[EvaluationCase] = Field(min_length=1)


class CaseEvaluationResult(BaseModel):
    """Recorded outcome and error classification for one Batch 1 image."""

    case_id: str
    image: str
    description: str
    expected_outcome: ProposedOutcome
    finding_id: str | None = None
    processing_status: str | None = None
    actual_outcome: ProposedOutcome | None = None
    result_category: ResultCategory
    outcome_match: bool | None = None
    observation: str


class EvaluationSummary(BaseModel):
    """Aggregate Batch 1 metrics separating API/input errors from predictions."""

    total_cases: int
    completed_cases: int
    correct_predictions: int
    incorrect_predictions: int
    provider_errors: int
    processing_errors: int
    input_errors: int
    accuracy_on_completed: float | None = None
    accuracy_percent: float | None = None


class EvaluationReport(BaseModel):
    """Full JSON-serializable Batch 1 evaluation report."""

    generated_at: str
    model: str
    manifest_path: str
    photos_dir: str
    summary: EvaluationSummary
    results: list[CaseEvaluationResult]


def load_manifest(manifest_path: Path) -> EvaluationManifest:
    """Load and validate the Batch 1 counter-photo evaluation manifest."""
    raw_text = manifest_path.read_text(encoding="utf-8")
    return EvaluationManifest.model_validate_json(raw_text)


def _evaluate_single_case(
    *,
    case: EvaluationCase,
    manifest: EvaluationManifest,
    photos_dir: Path,
    analyzer: VisionAnalyzer,
) -> CaseEvaluationResult:
    resolved_dir = photos_dir.resolve()
    image_path = (resolved_dir / case.image).resolve()
    if not image_path.is_relative_to(resolved_dir):
        return CaseEvaluationResult(
            case_id=case.case_id,
            image=case.image,
            description=case.description,
            expected_outcome=case.expected_outcome,
            result_category="input_error",
            observation="Image path resolves outside the evaluation photos directory.",
        )

    if not image_path.is_file():
        return CaseEvaluationResult(
            case_id=case.case_id,
            image=case.image,
            description=case.description,
            expected_outcome=case.expected_outcome,
            result_category="input_error",
            observation=f"Image file not found: {case.image}",
        )

    image_bytes = image_path.read_bytes()
    if not image_bytes:
        return CaseEvaluationResult(
            case_id=case.case_id,
            image=case.image,
            description=case.description,
            expected_outcome=case.expected_outcome,
            result_category="input_error",
            observation=f"Image file is empty: {case.image}",
        )

    try:
        media_type = detect_media_type(image_path)
    except ValueError as exc:
        return CaseEvaluationResult(
            case_id=case.case_id,
            image=case.image,
            description=case.description,
            expected_outcome=case.expected_outcome,
            result_category="input_error",
            observation=str(exc),
        )

    request = AnalysisRequest(
        audit_id=manifest.audit_id,
        rule_id=manifest.rule_id,
        rule_criterion=manifest.rule_criterion,
        required_view=manifest.required_view,
        evidence_id=f"ev_eval_{case.case_id}",
        image_bytes=image_bytes,
        media_type=media_type,
    )
    finding = analyzer.analyze(request)

    if finding.processing_status == ProcessingStatus.COMPLETED:
        is_correct = finding.proposed_outcome == case.expected_outcome
        return CaseEvaluationResult(
            case_id=case.case_id,
            image=case.image,
            description=case.description,
            expected_outcome=case.expected_outcome,
            finding_id=finding.finding_id,
            processing_status=finding.processing_status.value,
            actual_outcome=finding.proposed_outcome,
            result_category="correct_prediction" if is_correct else "incorrect_prediction",
            outcome_match=is_correct,
            observation=finding.observation,
        )

    category: ResultCategory = (
        "provider_error"
        if finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
        else "processing_error"
    )
    return CaseEvaluationResult(
        case_id=case.case_id,
        image=case.image,
        description=case.description,
        expected_outcome=case.expected_outcome,
        finding_id=finding.finding_id,
        processing_status=finding.processing_status.value,
        actual_outcome=None,
        result_category=category,
        outcome_match=None,
        observation=finding.observation,
    )


def _compute_summary(results: list[CaseEvaluationResult]) -> EvaluationSummary:
    completed_cases = sum(
        1 for item in results if item.processing_status == ProcessingStatus.COMPLETED.value
    )
    correct_predictions = sum(
        1 for item in results if item.result_category == "correct_prediction"
    )
    incorrect_predictions = sum(
        1 for item in results if item.result_category == "incorrect_prediction"
    )
    provider_errors = sum(
        1 for item in results if item.result_category == "provider_error"
    )
    processing_errors = sum(
        1 for item in results if item.result_category == "processing_error"
    )
    input_errors = sum(1 for item in results if item.result_category == "input_error")

    accuracy_on_completed = (
        round(correct_predictions / completed_cases, 4) if completed_cases > 0 else None
    )
    accuracy_percent = (
        round(accuracy_on_completed * 100, 2)
        if accuracy_on_completed is not None
        else None
    )

    return EvaluationSummary(
        total_cases=len(results),
        completed_cases=completed_cases,
        correct_predictions=correct_predictions,
        incorrect_predictions=incorrect_predictions,
        provider_errors=provider_errors,
        processing_errors=processing_errors,
        input_errors=input_errors,
        accuracy_on_completed=accuracy_on_completed,
        accuracy_percent=accuracy_percent,
    )


def run_evaluation(
    *,
    photos_dir: Path = DEFAULT_PHOTOS_DIR,
    manifest_path: Path | None = None,
    analyzer: VisionAnalyzer | None = None,
    model_name: str | None = None,
) -> EvaluationReport:
    """Evaluate all cases in the Batch 1 manifest and return a structured report."""
    resolved_manifest = manifest_path or (photos_dir / "manifest.json")
    manifest = load_manifest(resolved_manifest)
    active_analyzer = analyzer or GeminiVisionAnalyzer()
    effective_model = model_name or getattr(
        active_analyzer, "_model", get_settings().gemini_model
    )

    results = [
        _evaluate_single_case(
            case=case,
            manifest=manifest,
            photos_dir=photos_dir,
            analyzer=active_analyzer,
        )
        for case in manifest.cases
    ]
    summary = _compute_summary(results)

    return EvaluationReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        model=effective_model,
        manifest_path=str(resolved_manifest),
        photos_dir=str(photos_dir),
        summary=summary,
        results=results,
    )


def write_reports(report: EvaluationReport, output_dir: Path) -> tuple[Path, Path]:
    """Persist Batch 1 evaluation results as JSON and CSV reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "evaluation_report.json"
    csv_path = output_dir / "evaluation_report.csv"

    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        for item in report.results:
            writer.writerow(
                {
                    "case_id": item.case_id,
                    "image": item.image,
                    "expected_outcome": item.expected_outcome.value,
                    "processing_status": item.processing_status or "",
                    "actual_outcome": (
                        item.actual_outcome.value if item.actual_outcome else ""
                    ),
                    "result_category": item.result_category,
                    "outcome_match": (
                        "" if item.outcome_match is None else str(item.outcome_match)
                    ),
                    "finding_id": item.finding_id or "",
                    "observation": item.observation,
                    "description": item.description,
                }
            )

    return json_path, csv_path


# ---------------------------------------------------------------------------
# Batch 2 Pilot Manifest, Preflight, Metrics & Runner
# ---------------------------------------------------------------------------


def _require_non_blank_str(value: str, field_name: str) -> str:
    if not value.strip():
        raise ValueError(f"{field_name} must not be blank")
    return value


_PENDING_ANNOTATION_STATUSES = frozenset(
    {"pending", "pending_annotation", "needs_adjudication"}
)
_INCOMPLETE_DATASET_STATUSES = frozenset(
    {"incomplete", "pending_human_annotation", "partially_annotated"}
)


def _normalize_report_dataset_status(status: str) -> Literal["incomplete", "complete"]:
    if status in {"complete", "evaluation_ready"}:
        return "complete"
    return "incomplete"


class AnnotatorRecord(BaseModel):
    """Single independent human annotator record for held-out review."""

    annotator_id: str | None = None
    label: ProposedOutcome | None = None
    status: Literal["pending", "submitted"] = "pending"
    notes: str | None = None


class Batch2Annotation(BaseModel):
    """Annotation and optional dual-annotator reconciliation metadata."""

    expected_outcome: ProposedOutcome | None = None
    supporting_evidence: str = ""
    known_visual_limitations: str = Field(min_length=1)
    annotation_source: str = Field(min_length=1)
    annotator_1: AnnotatorRecord | None = None
    annotator_2: AnnotatorRecord | None = None
    agreement: Literal[
        "agree",
        "disagree",
        "pending",
        "not_applicable_single_reviewer",
    ] | None = None
    reconciliation_decision: ProposedOutcome | None = None
    reconciliation_rationale: str | None = None

    @model_validator(mode="after")
    def validate_non_blank_text_fields(self) -> "Batch2Annotation":
        if self.expected_outcome is not None:
            _require_non_blank_str(self.supporting_evidence, "supporting_evidence")
        _require_non_blank_str(self.known_visual_limitations, "known_visual_limitations")
        _require_non_blank_str(self.annotation_source, "annotation_source")
        return self


class Batch2ImageRecord(BaseModel):
    """Cataloged Batch 2 dataset image with provenance and annotation metadata."""

    image_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    scene_id: str = Field(min_length=1)
    outlet_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    expected_outcome: ProposedOutcome | None = None
    split: SplitName
    provenance: str = Field(min_length=1)
    license: str = Field(min_length=1)
    image_type: Literal["real", "staged", "synthetic"]
    annotation_status: Literal[
        "annotated_single",
        "reconciled",
        "pending",
        "pending_annotation",
        "needs_adjudication",
    ]
    reference_image_id: str | None = None
    related_image_ids: list[str] = Field(default_factory=list)
    scenario_tags: list[str] = Field(default_factory=list)
    acquisition_id: str | None = None
    permission_reference: str | None = None
    permission_granted: bool | None = None
    sha256_hex: str | None = None
    width: int | None = None
    height: int | None = None
    media_type: AllowedMediaType | None = None
    is_duplicate_submission: bool = False
    duplicate_of_image_id: str | None = None
    collection_status: Literal["needed", "collected"] = "collected"
    annotation: Batch2Annotation

    @model_validator(mode="after")
    def validate_image_record(self) -> "Batch2ImageRecord":
        _require_non_blank_str(self.provenance, "provenance")
        _require_non_blank_str(self.license, "license")
        expected_prefix = f"{self.split}/"
        if not self.filename.replace("\\", "/").startswith(expected_prefix):
            raise ValueError(
                f"Image '{self.image_id}' in split '{self.split}' must live under '{expected_prefix}'"
            )
        if self.annotation_status not in _PENDING_ANNOTATION_STATUSES and self.expected_outcome is None:
            raise ValueError(
                f"Image '{self.image_id}' requires expected_outcome when annotation_status is '{self.annotation_status}'"
            )
        if self.annotation.expected_outcome != self.expected_outcome:
            raise ValueError(
                f"Image '{self.image_id}' expected_outcome differs from annotation.expected_outcome"
            )
        if self.annotation_status not in _PENDING_ANNOTATION_STATUSES:
            _require_non_blank_str(
                self.annotation.supporting_evidence,
                f"images['{self.image_id}'].annotation.supporting_evidence",
            )
        if self.split == "held_out" and self.annotation_status == "reconciled":
            _validate_held_out_annotation_fields(
                entity_label=f"image '{self.image_id}'",
                split=self.split,
                annotation_status=self.annotation_status,
                expected_outcome=self.expected_outcome,
                annotation=self.annotation,
                review_methodology="dual_reviewer",
            )
        return self


class Batch2ReferenceImage(BaseModel):
    """Cataloged approved reference image for comparison test cases."""

    reference_image_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    scene_id: str = Field(min_length=1)
    outlet_id: str = Field(min_length=1)
    split: SplitName
    provenance: str = Field(min_length=1)
    license: str = Field(min_length=1)
    image_type: Literal["real", "staged", "synthetic"]
    permission_reference: str | None = None
    permission_granted: bool | None = None
    sha256_hex: str | None = None
    width: int | None = None
    height: int | None = None
    media_type: AllowedMediaType | None = None

    @model_validator(mode="after")
    def validate_reference_record(self) -> "Batch2ReferenceImage":
        _require_non_blank_str(self.provenance, "provenance")
        _require_non_blank_str(self.license, "license")
        expected_prefix = f"{self.split}/"
        if not self.filename.replace("\\", "/").startswith(expected_prefix):
            raise ValueError(
                f"Reference image '{self.reference_image_id}' in split '{self.split}' must live under '{expected_prefix}'"
            )
        return self


class Batch2EvaluationCase(BaseModel):
    """Single rule-level Batch 2 evaluation job definition."""

    case_id: str = Field(min_length=1)
    split: SplitName
    scene_id: str = Field(min_length=1)
    outlet_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    rule_version: str = Field(default="1.0", min_length=1)
    rule_category: str = Field(min_length=1)
    rule_criterion: str = Field(min_length=1)
    required_view: str = Field(min_length=1)
    na_eligible: bool = False
    evidence_image_ids: list[str] = Field(default_factory=list)
    reference_image_id: str | None = None
    reference_image_required: bool = False
    expected_outcome: ProposedOutcome | None = None
    scenario_tags: list[str] = Field(default_factory=list)
    annotation_status: Literal[
        "annotated_single",
        "reconciled",
        "pending",
        "pending_annotation",
        "needs_adjudication",
    ]
    annotation: Batch2Annotation

    @model_validator(mode="after")
    def validate_case_record(self) -> "Batch2EvaluationCase":
        if self.annotation_status not in _PENDING_ANNOTATION_STATUSES and self.expected_outcome is None:
            raise ValueError(
                f"Case '{self.case_id}' requires expected_outcome when annotation_status is '{self.annotation_status}'"
            )
        if self.annotation.expected_outcome != self.expected_outcome:
            raise ValueError(
                f"Case '{self.case_id}' expected_outcome differs from annotation.expected_outcome"
            )
        if self.annotation_status not in _PENDING_ANNOTATION_STATUSES:
            _require_non_blank_str(
                self.annotation.supporting_evidence,
                f"test_cases['{self.case_id}'].annotation.supporting_evidence",
            )
        if self.split == "held_out" and self.annotation_status == "reconciled":
            _validate_held_out_annotation_fields(
                entity_label=f"case '{self.case_id}'",
                split=self.split,
                annotation_status=self.annotation_status,
                expected_outcome=self.expected_outcome,
                annotation=self.annotation,
                review_methodology="dual_reviewer",
            )
        return self


class MissingAssetGap(BaseModel):
    """Explicitly tracked uncollected asset gap relative to 60-100 release target."""

    rule_id: str = Field(min_length=1)
    split: SplitName
    needed_count: int = Field(ge=0)
    required_scenarios: list[str] = Field(default_factory=list)
    annotation_status: str = "missing"
    status: str = "missing"


class PlannedAcquisitionSlot(BaseModel):
    """Planned image acquisition slot awaiting collection and dual-stage verification."""

    acquisition_id: str = Field(min_length=1)
    rule_id: str = Field(min_length=1)
    split: SplitName
    target_scene_id: str = Field(min_length=1)
    target_outlet_id: str = Field(min_length=1)
    required_scenario: str = Field(min_length=1)
    required_view: str = Field(min_length=1)
    reference_image_required: bool = False
    expected_reference_image_id: str | None = None
    related_acquisition_ids: list[str] = Field(default_factory=list)
    is_duplicate_test: bool = False
    collection_status: Literal["needed", "collected"] = "needed"
    collected_image_id: str | None = None


def _validate_held_out_annotation_fields(
    *,
    entity_label: str,
    split: SplitName,
    annotation_status: str,
    expected_outcome: ProposedOutcome | None,
    annotation: Batch2Annotation,
    review_methodology: ReviewMethodology = "dual_reviewer",
) -> None:
    if split != "held_out":
        return
    if annotation_status in _PENDING_ANNOTATION_STATUSES:
        return
    if review_methodology == "single_reviewer" and annotation_status == "annotated_single":
        if expected_outcome is None:
            raise ValueError(
                f"Single-reviewer held-out {entity_label} requires expected_outcome"
            )
        if (
            annotation.annotator_1 is None
            or not annotation.annotator_1.annotator_id
            or not annotation.annotator_1.annotator_id.strip()
            or annotation.annotator_1.label is None
            or annotation.annotator_1.status != "submitted"
        ):
            raise ValueError(
                f"Single-reviewer held-out {entity_label} requires submitted annotator_1 label and ID"
            )
        if annotation.annotator_1.label != expected_outcome:
            raise ValueError(
                f"Single-reviewer held-out {entity_label} annotator_1 label must match expected_outcome"
            )
        if annotation.annotator_2 is not None:
            raise ValueError(
                f"Single-reviewer held-out {entity_label} must not fabricate annotator_2"
            )
        if annotation.agreement not in {None, "pending", "not_applicable_single_reviewer"}:
            raise ValueError(
                f"Single-reviewer held-out {entity_label} cannot record dual-reviewer agreement '{annotation.agreement}'"
            )
        if annotation.reconciliation_decision is not None or (
            annotation.reconciliation_rationale is not None
            and annotation.reconciliation_rationale.strip()
        ):
            raise ValueError(
                f"Single-reviewer held-out {entity_label} must not fabricate reconciliation metadata"
            )
        return
    if annotation_status != "reconciled":
        raise ValueError(
            f"Held-out {entity_label} must be 'pending' or 'reconciled', got '{annotation_status}'"
        )
    if annotation.annotator_1 is None or annotation.annotator_2 is None:
        raise ValueError(
            f"Reconciled held-out {entity_label} requires annotator_1 and annotator_2"
        )
    if (
        not annotation.annotator_1.annotator_id
        or not annotation.annotator_1.annotator_id.strip()
        or annotation.annotator_1.label is None
        or annotation.annotator_1.status != "submitted"
    ):
        raise ValueError(
            f"Reconciled held-out {entity_label} requires submitted annotator_1 label and ID"
        )
    if (
        not annotation.annotator_2.annotator_id
        or not annotation.annotator_2.annotator_id.strip()
        or annotation.annotator_2.label is None
        or annotation.annotator_2.status != "submitted"
    ):
        raise ValueError(
            f"Reconciled held-out {entity_label} requires submitted annotator_2 label and ID"
        )
    if (
        annotation.annotator_1.annotator_id.strip().casefold()
        == annotation.annotator_2.annotator_id.strip().casefold()
    ):
        raise ValueError(
            f"Reconciled held-out {entity_label} requires two distinct independent annotators"
        )
    if annotation.agreement not in {"agree", "disagree"}:
        raise ValueError(
            f"Reconciled held-out {entity_label} requires explicit agreement ('agree' or 'disagree')"
        )
    if annotation.reconciliation_decision != expected_outcome:
        raise ValueError(
            f"Reconciled held-out {entity_label} reconciliation_decision must match expected_outcome"
        )
    if (
        not annotation.reconciliation_rationale
        or not annotation.reconciliation_rationale.strip()
    ):
        raise ValueError(
            f"Reconciled held-out {entity_label} requires a non-blank reconciliation_rationale"
        )


class Batch2Manifest(BaseModel):
    """Canonical Batch 2 pilot evaluation manifest with split/scene isolation invariants."""

    dataset_version: str = Field(min_length=1)
    dataset_status: Literal[
        "incomplete",
        "complete",
        "pending_human_annotation",
        "partially_annotated",
        "evaluation_ready",
    ] = "incomplete"
    review_methodology: ReviewMethodology = "dual_reviewer"
    designated_reviewer_id: str | None = None
    single_reviewer_authorization_note: str | None = None
    unpaid_service_permitted: bool = False
    unpaid_service_permission_note: str | None = None
    target_image_count_min: int = Field(default=60, ge=1)
    target_image_count_max: int = Field(default=100, ge=1)
    present_image_count: int = Field(default=0, ge=0)
    description: str = ""
    canonical_rules: list[str] = Field(default_factory=list)
    images: list[Batch2ImageRecord] = Field(default_factory=list)
    reference_images: list[Batch2ReferenceImage] = Field(default_factory=list)
    test_cases: list[Batch2EvaluationCase] = Field(default_factory=list)
    planned_acquisitions: list[PlannedAcquisitionSlot] = Field(default_factory=list)
    missing_assets: list[MissingAssetGap] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_split_isolation_and_references(self) -> "Batch2Manifest":
        if self.present_image_count != len(self.images):
            raise ValueError(
                f"present_image_count ({self.present_image_count}) does not match images length ({len(self.images)})"
            )

        images_by_id: dict[str, Batch2ImageRecord] = {}
        dev_scenes: set[str] = set()
        held_out_scenes: set[str] = set()
        dev_outlets: set[str] = set()
        held_out_outlets: set[str] = set()

        for img in self.images:
            if img.image_id in images_by_id:
                raise ValueError(f"Duplicate image_id in manifest: {img.image_id}")
            _validate_held_out_annotation_fields(
                entity_label=f"image '{img.image_id}'",
                split=img.split,
                annotation_status=img.annotation_status,
                expected_outcome=img.expected_outcome,
                annotation=img.annotation,
                review_methodology=self.review_methodology,
            )
            images_by_id[img.image_id] = img
            if img.split == "dev":
                dev_scenes.add(img.scene_id)
                dev_outlets.add(img.outlet_id)
            else:
                held_out_scenes.add(img.scene_id)
                held_out_outlets.add(img.outlet_id)

        refs_by_id: dict[str, Batch2ReferenceImage] = {}
        for ref in self.reference_images:
            if ref.reference_image_id in refs_by_id:
                raise ValueError(
                    f"Duplicate reference_image_id in manifest: {ref.reference_image_id}"
                )
            refs_by_id[ref.reference_image_id] = ref
            if ref.split == "dev":
                dev_scenes.add(ref.scene_id)
                dev_outlets.add(ref.outlet_id)
            else:
                held_out_scenes.add(ref.scene_id)
                held_out_outlets.add(ref.outlet_id)

        seen_case_ids: set[str] = set()
        for case in self.test_cases:
            if case.case_id in seen_case_ids:
                raise ValueError(f"Duplicate case_id in manifest: {case.case_id}")
            _validate_held_out_annotation_fields(
                entity_label=f"case '{case.case_id}'",
                split=case.split,
                annotation_status=case.annotation_status,
                expected_outcome=case.expected_outcome,
                annotation=case.annotation,
                review_methodology=self.review_methodology,
            )
            seen_case_ids.add(case.case_id)
            if case.split == "dev":
                dev_scenes.add(case.scene_id)
                dev_outlets.add(case.outlet_id)
            else:
                held_out_scenes.add(case.scene_id)
                held_out_outlets.add(case.outlet_id)

            for image_id in case.evidence_image_ids:
                img = images_by_id.get(image_id)
                if img is None:
                    raise ValueError(
                        f"Case '{case.case_id}' references unknown evidence_image_id '{image_id}'"
                    )
                if img.split != case.split:
                    raise ValueError(
                        f"Case '{case.case_id}' ({case.split}) cannot reference image '{image_id}' from split '{img.split}'"
                    )
            if case.reference_image_id is not None:
                ref = refs_by_id.get(case.reference_image_id)
                if ref is None:
                    raise ValueError(
                        f"Case '{case.case_id}' references unknown reference_image_id '{case.reference_image_id}'"
                    )
                if ref.split != case.split:
                    raise ValueError(
                        f"Case '{case.case_id}' ({case.split}) cannot reference reference_image '{case.reference_image_id}' from split '{ref.split}'"
                    )

        slots_by_id: dict[str, PlannedAcquisitionSlot] = {}
        for slot in self.planned_acquisitions:
            if slot.acquisition_id in slots_by_id:
                raise ValueError(
                    f"Duplicate acquisition_id in manifest: {slot.acquisition_id}"
                )
            slots_by_id[slot.acquisition_id] = slot
            if slot.split == "dev":
                dev_scenes.add(slot.target_scene_id)
                dev_outlets.add(slot.target_outlet_id)
            else:
                held_out_scenes.add(slot.target_scene_id)
                held_out_outlets.add(slot.target_outlet_id)
            if slot.collection_status == "collected":
                if not slot.collected_image_id or slot.collected_image_id not in images_by_id:
                    raise ValueError(
                        f"Collected acquisition slot '{slot.acquisition_id}' must reference an existing image_id"
                    )

        for img in self.images:
            if img.acquisition_id is not None:
                slot = slots_by_id.get(img.acquisition_id)
                if slot is None:
                    raise ValueError(
                        f"Image '{img.image_id}' references unknown acquisition_id '{img.acquisition_id}'"
                    )
                if slot.split != img.split or slot.rule_id != img.rule_id:
                    raise ValueError(
                        f"Image '{img.image_id}' does not match planned slot '{img.acquisition_id}' split/rule"
                    )

        overlapping_scenes = dev_scenes & held_out_scenes
        if overlapping_scenes:
            raise ValueError(
                f"Scene leakage detected between dev and held_out: {sorted(overlapping_scenes)}"
            )
        overlapping_outlets = dev_outlets & held_out_outlets
        if overlapping_outlets:
            raise ValueError(
                f"Outlet leakage detected between dev and held_out: {sorted(overlapping_outlets)}"
            )
        return self


class TokenUsageSummary(BaseModel):
    """Aggregated token usage telemetry when returned by provider responses."""

    total_input_tokens: int | None = None
    total_output_tokens: int | None = None
    total_tokens: int | None = None
    cases_with_token_usage: int = 0
    cases_without_token_usage: int = 0


class CostTelemetrySummary(BaseModel):
    """Explicit cost telemetry placeholder when pricing telemetry is not returned."""

    estimated_cost_usd: float | None = None
    status: Literal["available", "unavailable"] = "unavailable"


class Batch2CaseResult(BaseModel):
    """Detailed evaluation outcome record for a single Batch 2 rule job."""

    case_id: str
    split: SplitName
    scene_id: str
    outlet_id: str
    rule_id: str
    evidence_image_ids: list[str]
    reference_image_id: str | None = None
    expected_outcome: ProposedOutcome
    finding_id: str | None = None
    processing_status: str | None = None
    actual_outcome: ProposedOutcome | None = None
    result_category: ResultCategory
    outcome_match: bool | None = None
    error_code: str | None = None
    retryable: bool | None = None
    latency_ms: int | None = None
    quality_warning_codes: list[str] = Field(default_factory=list)
    bounding_region_count: int = 0
    observation: str
    annotation_status: str
    usage_available: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost_usd: float | None = None


class Batch2MetricsSummary(BaseModel):
    """Complete Batch 2 evaluation metrics with 4-class confusion matrix and errors."""

    total_cases: int
    completed_cases: int
    correct_predictions: int
    incorrect_predictions: int
    exact_match_accuracy: float | None = None
    exact_match_accuracy_percent: float | None = None
    binary_definition: str = BINARY_CONFUSION_DEFINITION
    binary_positive_class: Literal["fail"] = "fail"
    binary_completed_cases: int = 0
    true_positives: int = 0
    true_negatives: int = 0
    false_positives: int
    false_negatives: int
    precision: float | None = None
    recall: float | None = None
    f1_score: float | None = None
    binary_metrics_note: str | None = None
    insufficient_evidence_rate: float | None = None
    needs_review_rate: float | None = None
    schema_validation_success_rate: float | None = None
    provider_failure_count: int
    provider_failure_rate: float | None = None
    processing_error_count: int
    input_error_count: int
    avg_latency_ms: float | None = None
    median_latency_ms: float | None = None
    token_usage: TokenUsageSummary
    cost_telemetry: CostTelemetrySummary
    confusion_matrix: dict[str, dict[str, int]]


class Batch2SplitReport(BaseModel):
    """Metrics and case results isolated to a single split (`dev` or `held_out`)."""

    split: SplitName
    overall: Batch2MetricsSummary
    per_rule: dict[str, Batch2MetricsSummary]
    results: list[Batch2CaseResult]


class Batch2EvaluationReport(BaseModel):
    """Top-level Batch 2 evaluation report keeping dev and held_out metrics separate."""

    run_id: str
    evaluation_mode: Literal["offline_mocked", "live_gemini"]
    evaluation_timestamp: str
    dataset_version: str
    dataset_status: Literal["incomplete", "complete"]
    review_methodology: ReviewMethodology = "dual_reviewer"
    designated_reviewer_id: str | None = None
    methodology_limitations: list[str] = Field(default_factory=list)
    split: SplitSelector
    model_name: str
    prompt_version: str
    dataset_dir: str
    manifest_path: str
    quota_exhausted_stopped: bool = False
    checkpoint_path: str | None = None
    resumed_from_checkpoint_cases: int = 0
    newly_evaluated_cases: int = 0
    remaining_unprocessed_cases: int = 0
    freeze_config_verified: bool = False
    splits: dict[SplitName, Batch2SplitReport]


def load_batch2_manifest(manifest_path: Path) -> Batch2Manifest:
    """Load and validate a Batch 2 pilot dataset manifest."""
    raw_text = manifest_path.read_text(encoding="utf-8")
    return Batch2Manifest.model_validate_json(raw_text)


def _selected_splits(split: SplitSelector) -> tuple[SplitName, ...]:
    if split == "all":
        return ("dev", "held_out")
    return (split,)


def _resolve_safe_dataset_file(dataset_dir: Path, relative_path: str) -> Path:
    return resolve_safe_dataset_file(dataset_dir, relative_path)


def validate_batch2_dataset(
    manifest: Batch2Manifest,
    *,
    dataset_dir: Path,
    split: SplitSelector,
    settings: Settings | None = None,
    require_live_ready: bool = False,
    review_methodology: ReviewMethodology | None = None,
    require_unpaid_tier_permission: bool = False,
) -> list[str]:
    """Run preflight validation on split coverage, annotations, formats, and bounds."""
    resolved_settings = settings or get_settings()
    errors: list[str] = []
    resolved_methodology: ReviewMethodology = review_methodology or manifest.review_methodology
    if review_methodology is not None and review_methodology != manifest.review_methodology:
        errors.append(
            f"Requested review_methodology='{review_methodology}' conflicts with manifest "
            f"review_methodology='{manifest.review_methodology}'."
        )
    if require_unpaid_tier_permission and not manifest.unpaid_service_permitted:
        errors.append(
            "Unpaid Google Gemini API service processing is not confirmed on this manifest "
            "(unpaid_service_permitted=false); Google Unpaid Services terms permit logging/human review "
            "and forbid unapproved confidential/personal imagery."
        )
    images_by_id = {img.image_id: img for img in manifest.images}
    refs_by_id = {ref.reference_image_id: ref for ref in manifest.reference_images}
    target_splits = _selected_splits(split)

    for split_name in target_splits:
        split_cases = [c for c in manifest.test_cases if c.split == split_name]
        if not split_cases:
            errors.append(
                f"Split '{split_name}' has 0 test cases in manifest (dataset_status={manifest.dataset_status})."
            )
            continue

        if split_name == "held_out":
            if resolved_methodology == "dual_reviewer":
                pending_cases = [
                    c.case_id for c in split_cases if c.annotation_status != "reconciled"
                ]
                if pending_cases:
                    errors.append(
                        f"Held-out cases pending independent dual-annotator reconciliation: {pending_cases}"
                    )
            else:
                invalid_single_cases = [
                    c.case_id
                    for c in split_cases
                    if c.annotation_status not in {"annotated_single", "reconciled"}
                    or c.expected_outcome is None
                    or c.annotation.annotator_1 is None
                    or c.annotation.annotator_1.status != "submitted"
                    or not (c.annotation.annotator_1.annotator_id or "").strip()
                    or c.annotation.annotator_1.label != c.expected_outcome
                    or (
                        c.annotation_status == "annotated_single"
                        and c.annotation.annotator_2 is not None
                    )
                ]
                if invalid_single_cases:
                    errors.append(
                        "Held-out cases pending verified single-reviewer validation: "
                        f"{invalid_single_cases}"
                    )

        unannotated_cases = [
            c.case_id
            for c in split_cases
            if c.expected_outcome is None
            or c.annotation_status in _PENDING_ANNOTATION_STATUSES
        ]
        if split_name == "dev" and unannotated_cases:
            errors.append(
                f"Split '{split_name}' has unannotated or pending cases without verified expected_outcome: {unannotated_cases}"
            )
        elif split_name == "held_out":
            missing_outcomes = [c.case_id for c in split_cases if c.expected_outcome is None]
            if missing_outcomes:
                errors.append(
                    f"Held-out cases missing verified expected_outcome: {missing_outcomes}"
                )

        referenced_img_ids = {
            img_id for case in split_cases for img_id in case.evidence_image_ids
        }
        referenced_ref_ids = {
            case.reference_image_id
            for case in split_cases
            if case.reference_image_id is not None
        }

        for img_id in sorted(referenced_img_ids):
            record = images_by_id[img_id]
            try:
                file_path = _resolve_safe_dataset_file(dataset_dir, record.filename)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if not file_path.is_file():
                errors.append(f"Missing image file for '{img_id}': {record.filename}")
                continue
            raw_bytes = file_path.read_bytes()
            if not raw_bytes:
                errors.append(f"Empty image file for '{img_id}': {record.filename}")
                continue
            try:
                validate_image_bytes(
                    raw_bytes,
                    declared_media_type=None,
                    max_upload_bytes=resolved_settings.max_upload_bytes,
                    max_image_pixels=resolved_settings.max_image_pixels,
                )
            except ImageValidationError as exc:
                errors.append(f"Invalid image '{img_id}' ({record.filename}): {exc.detail}")

        for ref_id in sorted(referenced_ref_ids):
            ref_record = refs_by_id[ref_id]
            try:
                ref_path = _resolve_safe_dataset_file(dataset_dir, ref_record.filename)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if not ref_path.is_file():
                errors.append(
                    f"Missing reference image file for '{ref_id}': {ref_record.filename}"
                )
                continue
            raw_bytes = ref_path.read_bytes()
            if not raw_bytes:
                errors.append(
                    f"Empty reference image file for '{ref_id}': {ref_record.filename}"
                )
                continue
            try:
                validate_image_bytes(
                    raw_bytes,
                    declared_media_type=None,
                    max_upload_bytes=resolved_settings.max_upload_bytes,
                    max_image_pixels=resolved_settings.max_image_pixels,
                )
            except ImageValidationError as exc:
                errors.append(
                    f"Invalid reference image '{ref_id}' ({ref_record.filename}): {exc.detail}"
                )

    if require_live_ready:
        key = resolved_settings.gemini_api_key
        if not isinstance(key, str) or not key.strip():
            errors.append(
                "AUDITRA_GEMINI_API_KEY must be configured in backend/.env for live evaluation."
            )

    return errors


def _load_image_payload(
    *,
    dataset_dir: Path,
    relative_path: str,
    settings: Settings,
) -> tuple[bytes, AllowedMediaType]:
    file_path = _resolve_safe_dataset_file(dataset_dir, relative_path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Asset file not found: {relative_path}")
    raw_bytes = file_path.read_bytes()
    if not raw_bytes:
        raise ValueError(f"Asset file is empty: {relative_path}")
    validated = validate_image_bytes(
        raw_bytes,
        declared_media_type=None,
        max_upload_bytes=settings.max_upload_bytes,
        max_image_pixels=settings.max_image_pixels,
    )
    return validated.image_bytes, validated.media_type


def _extract_optional_token_usage(
    result: AnalysisJobResult,
) -> tuple[bool, int | None, int | None, int | None, float | None]:
    usage = getattr(result, "token_usage", None)
    if isinstance(usage, TokenUsage):
        in_tok = usage.input_token_count
        out_tok = usage.output_token_count
        tot_tok = usage.total_token_count
        cost_usd = usage.cost_usd
        available = any(val is not None for val in (in_tok, out_tok, tot_tok))
        return available, in_tok, out_tok, tot_tok, cost_usd
    if isinstance(usage, dict):
        in_tok = usage.get("input_token_count", usage.get("input_tokens"))
        out_tok = usage.get("output_token_count", usage.get("output_tokens"))
        tot_tok = usage.get("total_token_count", usage.get("total_tokens"))
        cost_usd = usage.get("cost_usd", usage.get("estimated_cost_usd"))
        available = any(val is not None for val in (in_tok, out_tok, tot_tok))
        return available, in_tok, out_tok, tot_tok, cost_usd
    return False, None, None, None, None


def _evaluate_batch2_case(
    *,
    case: Batch2EvaluationCase,
    manifest: Batch2Manifest,
    dataset_dir: Path,
    service: VisionAnalysisService,
    settings: Settings,
    prompt_version: str,
    model_name: str | None,
) -> Batch2CaseResult:
    images_by_id = {img.image_id: img for img in manifest.images}
    refs_by_id = {ref.reference_image_id: ref for ref in manifest.reference_images}

    if case.expected_outcome is None:
        return Batch2CaseResult(
            case_id=case.case_id,
            split=case.split,
            scene_id=case.scene_id,
            outlet_id=case.outlet_id,
            rule_id=case.rule_id,
            evidence_image_ids=list(case.evidence_image_ids),
            reference_image_id=case.reference_image_id,
            expected_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
            result_category="input_error",
            observation="Case expected_outcome is null (pending human annotation).",
            annotation_status=case.annotation_status,
        )

    evidence_items: list[EvidenceInput] = []
    try:
        for idx, img_id in enumerate(case.evidence_image_ids, start=1):
            img_rec = images_by_id[img_id]
            image_bytes, media_type = _load_image_payload(
                dataset_dir=dataset_dir,
                relative_path=img_rec.filename,
                settings=settings,
            )
            evidence_id = (
                f"ev_{case.case_id}_{idx}_{img_id}"
                if len(case.evidence_image_ids) > 1
                else img_id
            )
            evidence_items.append(
                EvidenceInput(
                    evidence_id=evidence_id,
                    image_bytes=image_bytes,
                    media_type=media_type,
                )
            )

        reference_input: ReferenceImageInput | None = None
        if case.reference_image_id is not None:
            ref_rec = refs_by_id[case.reference_image_id]
            ref_bytes, ref_media = _load_image_payload(
                dataset_dir=dataset_dir,
                relative_path=ref_rec.filename,
                settings=settings,
            )
            reference_input = ReferenceImageInput(
                reference_image_id=case.reference_image_id,
                image_bytes=ref_bytes,
                media_type=ref_media,
            )
    except (FileNotFoundError, ValueError, ImageValidationError) as exc:
        return Batch2CaseResult(
            case_id=case.case_id,
            split=case.split,
            scene_id=case.scene_id,
            outlet_id=case.outlet_id,
            rule_id=case.rule_id,
            evidence_image_ids=list(case.evidence_image_ids),
            reference_image_id=case.reference_image_id,
            expected_outcome=case.expected_outcome,
            result_category="input_error",
            observation=str(getattr(exc, "detail", exc)),
            annotation_status=case.annotation_status,
        )

    job = AnalysisJobInput(
        job_id=f"eval_job_{case.case_id}",
        audit_id=f"eval_audit_{case.scene_id}",
        submission_id=f"eval_sub_{case.case_id}",
        submission_version=1,
        rule_id=case.rule_id,
        rule_version=case.rule_version,
        rule_category=case.rule_category,
        rule_criterion=case.rule_criterion,
        required_view=case.required_view,
        na_eligible=case.na_eligible,
        evidence_items=evidence_items,
        reference_image=reference_input,
        reference_image_required=case.reference_image_required,
        prompt_version=prompt_version,
        model_name=model_name,
    )

    result = service.analyze_job(job)
    finding = result.finding
    usage_available, in_tok, out_tok, tot_tok, cost_usd = _extract_optional_token_usage(
        result
    )
    warning_codes = [w.code.value for w in finding.quality_warnings]

    if finding.processing_status == ProcessingStatus.COMPLETED:
        is_correct = finding.proposed_outcome == case.expected_outcome
        return Batch2CaseResult(
            case_id=case.case_id,
            split=case.split,
            scene_id=case.scene_id,
            outlet_id=case.outlet_id,
            rule_id=case.rule_id,
            evidence_image_ids=list(case.evidence_image_ids),
            reference_image_id=case.reference_image_id,
            expected_outcome=case.expected_outcome,
            finding_id=finding.finding_id,
            processing_status=finding.processing_status.value,
            actual_outcome=finding.proposed_outcome,
            result_category="correct_prediction" if is_correct else "incorrect_prediction",
            outcome_match=is_correct,
            error_code=result.error_code,
            retryable=result.retryable,
            latency_ms=result.latency_ms,
            quality_warning_codes=warning_codes,
            bounding_region_count=len(finding.bounding_regions),
            observation=finding.observation,
            annotation_status=case.annotation_status,
            usage_available=usage_available,
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=tot_tok,
            estimated_cost_usd=cost_usd,
        )

    category: ResultCategory = (
        "provider_error"
        if finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
        else "processing_error"
    )
    return Batch2CaseResult(
        case_id=case.case_id,
        split=case.split,
        scene_id=case.scene_id,
        outlet_id=case.outlet_id,
        rule_id=case.rule_id,
        evidence_image_ids=list(case.evidence_image_ids),
        reference_image_id=case.reference_image_id,
        expected_outcome=case.expected_outcome,
        finding_id=finding.finding_id,
        processing_status=finding.processing_status.value,
        actual_outcome=None,
        result_category=category,
        outcome_match=None,
        error_code=result.error_code,
        retryable=result.retryable,
        latency_ms=result.latency_ms,
        quality_warning_codes=warning_codes,
        bounding_region_count=len(finding.bounding_regions),
        observation=finding.observation,
        annotation_status=case.annotation_status,
        usage_available=usage_available,
        input_tokens=in_tok,
        output_tokens=out_tok,
        total_tokens=tot_tok,
        estimated_cost_usd=cost_usd,
    )


def _compute_batch2_metrics(results: list[Batch2CaseResult]) -> Batch2MetricsSummary:
    total_cases = len(results)
    completed = [
        item
        for item in results
        if item.processing_status == ProcessingStatus.COMPLETED.value
    ]
    completed_cases = len(completed)
    correct_predictions = sum(
        1 for item in results if item.result_category == "correct_prediction"
    )
    incorrect_predictions = sum(
        1 for item in results if item.result_category == "incorrect_prediction"
    )
    provider_failure_count = sum(
        1 for item in results if item.result_category == "provider_error"
    )
    processing_error_count = sum(
        1 for item in results if item.result_category == "processing_error"
    )
    input_error_count = sum(
        1 for item in results if item.result_category == "input_error"
    )

    exact_match_accuracy = (
        round(correct_predictions / completed_cases, 4) if completed_cases > 0 else None
    )
    exact_match_accuracy_percent = (
        round(exact_match_accuracy * 100, 2)
        if exact_match_accuracy is not None
        else None
    )

    matrix: dict[str, dict[str, int]] = {
        expected.value: {actual.value: 0 for actual in OUTCOME_ORDER}
        for expected in OUTCOME_ORDER
    }
    true_positives = 0
    true_negatives = 0
    false_positives = 0
    false_negatives = 0
    insufficient_count = 0
    needs_review_count = 0

    for item in completed:
        if item.actual_outcome is None:
            continue
        matrix[item.expected_outcome.value][item.actual_outcome.value] += 1
        if (
            item.expected_outcome == ProposedOutcome.FAIL
            and item.actual_outcome == ProposedOutcome.FAIL
        ):
            true_positives += 1
        elif (
            item.expected_outcome == ProposedOutcome.PASS
            and item.actual_outcome == ProposedOutcome.PASS
        ):
            true_negatives += 1
        elif (
            item.expected_outcome == ProposedOutcome.PASS
            and item.actual_outcome == ProposedOutcome.FAIL
        ):
            false_positives += 1
        elif (
            item.expected_outcome == ProposedOutcome.FAIL
            and item.actual_outcome == ProposedOutcome.PASS
        ):
            false_negatives += 1
        if item.actual_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE:
            insufficient_count += 1
        if item.actual_outcome == ProposedOutcome.NEEDS_REVIEW:
            needs_review_count += 1

    binary_completed_cases = (
        true_positives + true_negatives + false_positives + false_negatives
    )
    precision_den = true_positives + false_positives
    recall_den = true_positives + false_negatives
    precision = round(true_positives / precision_den, 4) if precision_den > 0 else None
    recall = round(true_positives / recall_den, 4) if recall_den > 0 else None

    if precision is not None and recall is not None:
        if (precision + recall) > 0:
            f1_score: float | None = round(
                (2.0 * precision * recall) / (precision + recall), 4
            )
        else:
            f1_score = 0.0
    else:
        f1_score = None

    binary_notes: list[str] = []
    if precision is None:
        binary_notes.append("precision undefined (tp + fp = 0)")
    if recall is None:
        binary_notes.append("recall undefined (tp + fn = 0)")
    if f1_score is None:
        binary_notes.append("f1_score undefined (requires defined precision and recall)")
    binary_metrics_note = (
        "; ".join(binary_notes)
        if binary_notes
        else (
            f"Binary metrics computed over {binary_completed_cases} completed pass/fail pairs "
            f"(positive='fail', negative='pass'); insufficient_evidence and needs_review kept distinct."
        )
    )

    insufficient_evidence_rate = (
        round(insufficient_count / completed_cases, 4) if completed_cases > 0 else None
    )
    needs_review_rate = (
        round(needs_review_count / completed_cases, 4) if completed_cases > 0 else None
    )

    schema_checked = [
        item
        for item in results
        if item.result_category in {"correct_prediction", "incorrect_prediction"}
        or item.error_code in _SCHEMA_FAILURE_ERROR_CODES
    ]
    schema_failures = sum(
        1 for item in schema_checked if item.error_code in _SCHEMA_FAILURE_ERROR_CODES
    )
    schema_validation_success_rate = (
        round((len(schema_checked) - schema_failures) / len(schema_checked), 4)
        if schema_checked
        else None
    )

    provider_failure_rate = (
        round(provider_failure_count / total_cases, 4) if total_cases > 0 else None
    )

    latencies = [item.latency_ms for item in results if item.latency_ms is not None]
    avg_latency_ms = round(sum(latencies) / len(latencies), 2) if latencies else None
    median_latency_ms = (
        round(float(statistics.median(latencies)), 2) if latencies else None
    )

    input_values = [item.input_tokens for item in results if item.input_tokens is not None]
    output_values = [
        item.output_tokens for item in results if item.output_tokens is not None
    ]
    total_values = [item.total_tokens for item in results if item.total_tokens is not None]
    cases_with_usage = sum(1 for item in results if item.usage_available)
    cases_without_usage = total_cases - cases_with_usage
    token_usage = TokenUsageSummary(
        total_input_tokens=sum(input_values) if input_values else None,
        total_output_tokens=sum(output_values) if output_values else None,
        total_tokens=sum(total_values) if total_values else None,
        cases_with_token_usage=cases_with_usage,
        cases_without_token_usage=cases_without_usage,
    )

    cost_items = [item.estimated_cost_usd for item in results if item.estimated_cost_usd is not None]
    cost_telemetry = (
        CostTelemetrySummary(
            estimated_cost_usd=round(sum(cost_items), 6),
            status="available",
        )
        if cost_items
        else CostTelemetrySummary()
    )

    return Batch2MetricsSummary(
        total_cases=total_cases,
        completed_cases=completed_cases,
        correct_predictions=correct_predictions,
        incorrect_predictions=incorrect_predictions,
        exact_match_accuracy=exact_match_accuracy,
        exact_match_accuracy_percent=exact_match_accuracy_percent,
        binary_completed_cases=binary_completed_cases,
        true_positives=true_positives,
        true_negatives=true_negatives,
        false_positives=false_positives,
        false_negatives=false_negatives,
        precision=precision,
        recall=recall,
        f1_score=f1_score,
        binary_metrics_note=binary_metrics_note,
        insufficient_evidence_rate=insufficient_evidence_rate,
        needs_review_rate=needs_review_rate,
        schema_validation_success_rate=schema_validation_success_rate,
        provider_failure_count=provider_failure_count,
        provider_failure_rate=provider_failure_rate,
        processing_error_count=processing_error_count,
        input_error_count=input_error_count,
        avg_latency_ms=avg_latency_ms,
        median_latency_ms=median_latency_ms,
        token_usage=token_usage,
        cost_telemetry=cost_telemetry,
        confusion_matrix=matrix,
    )


def _build_split_report(
    split_name: SplitName, results: list[Batch2CaseResult]
) -> Batch2SplitReport:
    overall = _compute_batch2_metrics(results)
    per_rule_results: dict[str, list[Batch2CaseResult]] = {}
    for item in results:
        per_rule_results.setdefault(item.rule_id, []).append(item)
    per_rule = {
        rule_id: _compute_batch2_metrics(rule_items)
        for rule_id, rule_items in sorted(per_rule_results.items())
    }
    return Batch2SplitReport(
        split=split_name,
        overall=overall,
        per_rule=per_rule,
        results=results,
    )


_QUOTA_STOP_ERROR_CODES = frozenset(
    {"quota_exhausted", "auth_error", "missing_credentials", "unsupported_model"}
)


def _atomic_write_eval_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _compute_eval_config_fingerprint(
    *,
    manifest_sha256: str,
    dataset_version: str,
    model_name: str,
    prompt_version: str,
    review_methodology: ReviewMethodology,
    canonical_rules: Sequence[str],
) -> str:
    payload = json.dumps(
        {
            "manifest_sha256": manifest_sha256,
            "dataset_version": dataset_version,
            "model_name": model_name,
            "prompt_version": prompt_version,
            "review_methodology": review_methodology,
            "canonical_rules": list(canonical_rules),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run_batch2_evaluation(
    *,
    dataset_dir: Path = DEFAULT_BATCH2_DATASET_DIR,
    manifest_path: Path | None = None,
    split: SplitSelector = "dev",
    service: VisionAnalysisService | None = None,
    analyzer: MultiRuleAnalyzerProtocol | None = None,
    settings: Settings | None = None,
    prompt_version: str = DEFAULT_PROMPT_VERSION,
    model_name: str | None = None,
    live: bool = False,
    allow_unreviewed_held_out: bool = False,
    review_methodology: ReviewMethodology | None = None,
    require_unpaid_tier_permission: bool = False,
    checkpoint_path: Path | None = None,
    resume: bool = False,
    min_request_interval_seconds: float = 0.0,
    rpm_limit: int | None = None,
    max_requests: int | None = None,
    stop_on_quota_exhausted: bool = True,
    freeze_config_path: Path | None = None,
    progress_callback: Callable[[int, int, Batch2CaseResult], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    run_id: str | None = None,
) -> Batch2EvaluationReport:
    """Execute Batch 2 dataset evaluation with optional throttling, checkpointing, resumption, and config freeze."""
    resolved_settings = settings or get_settings()
    resolved_manifest = manifest_path or (dataset_dir / "manifest.json")
    manifest_raw = resolved_manifest.read_text(encoding="utf-8")
    manifest_sha256 = hashlib.sha256(manifest_raw.encode("utf-8")).hexdigest()
    manifest = Batch2Manifest.model_validate_json(manifest_raw)
    resolved_methodology: ReviewMethodology = review_methodology or manifest.review_methodology

    if service is None and analyzer is None and not live:
        raise RuntimeError(
            "Live Gemini evaluation requires explicit live=True / --live opt-in, "
            "or an injected mocked service/analyzer for offline testing."
        )

    validation_errors = validate_batch2_dataset(
        manifest,
        dataset_dir=dataset_dir,
        split=split,
        settings=resolved_settings,
        require_live_ready=live,
        review_methodology=resolved_methodology,
        require_unpaid_tier_permission=require_unpaid_tier_permission,
    )
    if allow_unreviewed_held_out:
        validation_errors = [
            err
            for err in validation_errors
            if not err.startswith("Held-out cases pending independent dual-annotator")
            and not err.startswith("Held-out cases pending verified single-reviewer")
        ]
    if validation_errors:
        raise ValueError("Dataset preflight failed: " + "; ".join(validation_errors))

    active_service = service or VisionAnalysisService(
        settings=resolved_settings,
        analyzer=analyzer,
    )
    effective_model = (
        model_name
        or getattr(getattr(active_service, "_analyzer", None), "_model", None)
        or resolved_settings.gemini_model
    )
    evaluation_mode: Literal["offline_mocked", "live_gemini"] = (
        "live_gemini" if live and service is None and analyzer is None else "offline_mocked"
    )

    config_fingerprint = _compute_eval_config_fingerprint(
        manifest_sha256=manifest_sha256,
        dataset_version=manifest.dataset_version,
        model_name=effective_model,
        prompt_version=prompt_version,
        review_methodology=resolved_methodology,
        canonical_rules=manifest.canonical_rules,
    )

    freeze_verified = False
    if freeze_config_path is not None:
        frozen_payload = {
            "frozen_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "dataset_version": manifest.dataset_version,
            "manifest_sha256": manifest_sha256,
            "model_name": effective_model,
            "prompt_version": prompt_version,
            "review_methodology": resolved_methodology,
            "canonical_rules": list(manifest.canonical_rules),
            "config_fingerprint": config_fingerprint,
        }
        if split in {"held_out", "all"}:
            if not freeze_config_path.is_file():
                raise ValueError(
                    f"Held-out evaluation requires frozen configuration file created from dev run: {freeze_config_path}"
                )
            existing_freeze = json.loads(freeze_config_path.read_text(encoding="utf-8"))
            for key in ("manifest_sha256", "model_name", "prompt_version", "review_methodology"):
                if existing_freeze.get(key) != frozen_payload.get(key):
                    raise ValueError(
                        f"Frozen config mismatch on '{key}': expected '{existing_freeze.get(key)}', "
                        f"got '{frozen_payload.get(key)}'. Held-out must use the exact frozen dev config."
                    )
            freeze_verified = True
        else:
            _atomic_write_eval_text(freeze_config_path, json.dumps(frozen_payload, indent=2) + "\n")
            freeze_verified = True

    effective_interval = max(0.0, float(min_request_interval_seconds))
    if rpm_limit is not None:
        if rpm_limit <= 0:
            raise ValueError("rpm_limit must be positive")
        effective_interval = max(effective_interval, 60.0 / float(rpm_limit))
    if max_requests is not None and max_requests < 0:
        raise ValueError("max_requests must be non-negative")

    completed_cache: dict[str, Batch2CaseResult] = {}
    if checkpoint_path is not None and resume and checkpoint_path.is_file():
        ckpt_raw = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if ckpt_raw.get("config_fingerprint") != config_fingerprint:
            raise ValueError(
                "Checkpoint config_fingerprint does not match current model/prompt/manifest/methodology."
            )
        for cid, rec_dict in (ckpt_raw.get("completed_cases") or {}).items():
            completed_cache[cid] = Batch2CaseResult.model_validate(rec_dict)

    selected_splits = _selected_splits(split)
    all_target_cases = [c for s in selected_splits for c in manifest.test_cases if c.split == s]
    total_target = len(all_target_cases)

    def _save_checkpoint(stopped_quota: bool) -> None:
        if checkpoint_path is None:
            return
        remaining_ids = [c.case_id for c in all_target_cases if c.case_id not in completed_cache]
        ckpt_doc = {
            "updated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "config_fingerprint": config_fingerprint,
            "model_name": effective_model,
            "prompt_version": prompt_version,
            "review_methodology": resolved_methodology,
            "split": split,
            "total_target_cases": total_target,
            "completed_count": len(completed_cache),
            "remaining_count": len(remaining_ids),
            "remaining_case_ids": remaining_ids,
            "quota_exhausted_stopped": stopped_quota,
            "completed_cases": {cid: res.model_dump(mode="json") for cid, res in completed_cache.items()},
        }
        _atomic_write_eval_text(checkpoint_path, json.dumps(ckpt_doc, indent=2) + "\n")

    results_by_split: dict[SplitName, list[Batch2CaseResult]] = {s: [] for s in selected_splits}
    resumed_count = 0
    newly_evaluated = 0
    quota_stopped = False
    processed_total = 0

    for split_name in selected_splits:
        split_cases = [c for c in manifest.test_cases if c.split == split_name]
        for case in split_cases:
            cached = completed_cache.get(case.case_id)
            if cached is not None and cached.processing_status == ProcessingStatus.COMPLETED.value:
                results_by_split[split_name].append(cached)
                resumed_count += 1
                processed_total += 1
                if progress_callback is not None:
                    progress_callback(processed_total, total_target, cached)
                continue

            if quota_stopped or (max_requests is not None and newly_evaluated >= max_requests):
                if max_requests is not None and newly_evaluated >= max_requests:
                    quota_stopped = True
                break

            if newly_evaluated > 0 and effective_interval > 0.0:
                sleep_fn(effective_interval)

            res = _evaluate_batch2_case(
                case=case,
                manifest=manifest,
                dataset_dir=dataset_dir,
                service=active_service,
                settings=resolved_settings,
                prompt_version=prompt_version,
                model_name=effective_model,
            )
            newly_evaluated += 1
            processed_total += 1
            results_by_split[split_name].append(res)

            if res.processing_status == ProcessingStatus.COMPLETED.value:
                completed_cache[case.case_id] = res
            if progress_callback is not None:
                progress_callback(processed_total, total_target, res)

            if stop_on_quota_exhausted and res.error_code in _QUOTA_STOP_ERROR_CODES:
                quota_stopped = True
                _save_checkpoint(True)
                break

            _save_checkpoint(False)

        if quota_stopped:
            break

    _save_checkpoint(quota_stopped)

    splits_out: dict[SplitName, Batch2SplitReport] = {}
    for split_name in selected_splits:
        if results_by_split[split_name]:
            splits_out[split_name] = _build_split_report(split_name, results_by_split[split_name])
        else:
            splits_out[split_name] = _build_split_report(split_name, [])

    remaining_unprocessed = max(0, total_target - sum(len(v) for v in results_by_split.values()))

    limitations: list[str] = []
    if resolved_methodology == "single_reviewer":
        limitations.append(
            "Single-reviewer Batch 2 methodology: ground-truth labels reflect one designated reviewer "
            "(no independent second reviewer, inter-annotator agreement, Cohen's kappa, or adjudication)."
        )
        if manifest.single_reviewer_authorization_note:
            limitations.append(manifest.single_reviewer_authorization_note)
    if quota_stopped and remaining_unprocessed > 0:
        limitations.append(
            f"Evaluation paused gracefully at quota/request cap with {remaining_unprocessed} remaining case(s) "
            "saved safely in checkpoint for resumption without duplicate requests."
        )

    return Batch2EvaluationReport(
        run_id=run_id or f"b2_eval_{uuid4().hex[:12]}",
        evaluation_mode=evaluation_mode,
        evaluation_timestamp=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        dataset_version=manifest.dataset_version,
        dataset_status=_normalize_report_dataset_status(manifest.dataset_status),
        review_methodology=resolved_methodology,
        designated_reviewer_id=manifest.designated_reviewer_id,
        methodology_limitations=limitations,
        split=split,
        model_name=effective_model,
        prompt_version=prompt_version,
        dataset_dir=str(dataset_dir),
        manifest_path=str(resolved_manifest),
        quota_exhausted_stopped=quota_stopped,
        checkpoint_path=str(checkpoint_path) if checkpoint_path is not None else None,
        resumed_from_checkpoint_cases=resumed_count,
        newly_evaluated_cases=newly_evaluated,
        remaining_unprocessed_cases=remaining_unprocessed,
        freeze_config_verified=freeze_verified,
        splits=splits_out,
    )


def write_batch2_reports(
    report: Batch2EvaluationReport, output_dir: Path
) -> tuple[Path, Path]:
    """Persist Batch 2 evaluation results to evaluation_results.json and evaluation_results.csv."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "evaluation_results.json"
    csv_path = output_dir / "evaluation_results.csv"

    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")

    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(BATCH2_CSV_COLUMNS))
        writer.writeheader()
        for split_name in ("dev", "held_out"):
            split_report = report.splits.get(split_name)
            if split_report is None:
                continue
            for item in split_report.results:
                writer.writerow(
                    {
                        "run_id": report.run_id,
                        "evaluation_mode": report.evaluation_mode,
                        "split": item.split,
                        "case_id": item.case_id,
                        "scene_id": item.scene_id,
                        "outlet_id": item.outlet_id,
                        "rule_id": item.rule_id,
                        "evidence_image_ids": "|".join(item.evidence_image_ids),
                        "reference_image_id": item.reference_image_id or "",
                        "expected_outcome": item.expected_outcome.value,
                        "processing_status": item.processing_status or "",
                        "actual_outcome": (
                            item.actual_outcome.value if item.actual_outcome else ""
                        ),
                        "result_category": item.result_category,
                        "outcome_match": (
                            "" if item.outcome_match is None else str(item.outcome_match)
                        ),
                        "error_code": item.error_code or "",
                        "retryable": (
                            "" if item.retryable is None else str(item.retryable)
                        ),
                        "latency_ms": (
                            "" if item.latency_ms is None else str(item.latency_ms)
                        ),
                        "quality_warning_codes": "|".join(item.quality_warning_codes),
                        "bounding_region_count": str(item.bounding_region_count),
                        "finding_id": item.finding_id or "",
                        "annotation_status": item.annotation_status,
                        "usage_available": str(item.usage_available),
                        "input_tokens": (
                            "" if item.input_tokens is None else str(item.input_tokens)
                        ),
                        "output_tokens": (
                            "" if item.output_tokens is None else str(item.output_tokens)
                        ),
                        "total_tokens": (
                            "" if item.total_tokens is None else str(item.total_tokens)
                        ),
                        "estimated_cost_usd": (
                            ""
                            if item.estimated_cost_usd is None
                            else str(item.estimated_cost_usd)
                        ),
                        "observation": item.observation,
                    }
                )

    return json_path, csv_path


# ---------------------------------------------------------------------------
# Unified CLI Entrypoint
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser supporting both Batch 1 and Batch 2 evaluation."""
    parser = argparse.ArgumentParser(
        description="Run Batch 1 counter-photo or Batch 2 multi-rule evaluation."
    )
    parser.add_argument(
        "--photos-dir",
        type=Path,
        default=None,
        help=(
            "Dataset directory for Batch 1 (defaults to evaluation/counter_photos) "
            "or Batch 2 fallback when --dataset-dir is omitted."
        ),
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=None,
        help="Batch 2 pilot dataset directory (enables Batch 2 multi-rule evaluation).",
    )
    parser.add_argument(
        "--split",
        choices=("dev", "held_out", "all"),
        default=None,
        help="Batch 2 dataset split to evaluate ('dev', 'held_out', or 'all').",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Optional explicit path to manifest.json.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory where JSON and CSV reports are written.",
    )
    parser.add_argument(
        "--prompt-version",
        type=str,
        default=DEFAULT_PROMPT_VERSION,
        help="Explicit Batch 2 prompt version.",
    )
    parser.add_argument(
        "--model-name",
        type=str,
        default=None,
        help="Optional model override for Batch 2 evaluation.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Explicit opt-in flag required before sending live Gemini inference requests.",
    )
    parser.add_argument(
        "--confirm-held-out",
        action="store_true",
        help="Explicit safeguard required before live evaluation against held_out.",
    )
    parser.add_argument(
        "--validate-intake",
        action="store_true",
        help="Validate dataset intake, provenance, hashes, split isolation, and annotations and emit an intake report.",
    )
    parser.add_argument(
        "--require-complete",
        action="store_true",
        help="With --validate-intake, exit non-zero if any planned acquisitions remain uncollected.",
    )
    parser.add_argument(
        "--review-methodology",
        choices=("dual_reviewer", "single_reviewer"),
        default=None,
        help="Explicit evaluation review methodology (defaults to manifest.review_methodology).",
    )
    parser.add_argument(
        "--unpaid-tier",
        action="store_true",
        help="Enforce confirmation of Google Unpaid Services terms before live requests.",
    )
    parser.add_argument(
        "--checkpoint-path",
        type=Path,
        default=None,
        help="Checkpoint JSON path to track completed cases atomically and prevent duplicate requests.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from --checkpoint-path skipping already completed cases without duplicate API calls.",
    )
    parser.add_argument(
        "--rpm-limit",
        type=int,
        default=None,
        help="Maximum requests per minute for automatic throttling (e.g., 12 for free tier).",
    )
    parser.add_argument(
        "--min-interval-seconds",
        type=float,
        default=0.0,
        help="Minimum delay in seconds between consecutive evaluation requests.",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=None,
        help="Optional cap on newly executed API requests in a single run.",
    )
    parser.add_argument(
        "--freeze-config-path",
        type=Path,
        default=None,
        help="Write frozen model/prompt/manifest config on dev and verify strict equality on held_out.",
    )
    return parser


def _run_batch1_cli(
    args: argparse.Namespace, *, analyzer: VisionAnalyzer | None
) -> int:
    photos_dir: Path = args.photos_dir or DEFAULT_PHOTOS_DIR
    manifest_path: Path = args.manifest or (photos_dir / "manifest.json")
    output_dir: Path = args.output_dir or DEFAULT_REPORTS_DIR

    if not manifest_path.is_file():
        print(f"Error: manifest file not found: {manifest_path}", file=sys.stderr)
        return 1

    report = run_evaluation(
        photos_dir=photos_dir,
        manifest_path=manifest_path,
        analyzer=analyzer,
    )
    json_path, csv_path = write_reports(report, output_dir)

    summary = report.summary
    accuracy_display = (
        f"{summary.accuracy_percent:.2f}% ({summary.correct_predictions}/{summary.completed_cases})"
        if summary.accuracy_percent is not None
        else "N/A (0 completed cases)"
    )

    print(f"Model: {report.model}")
    print(f"Total cases: {summary.total_cases}")
    print(f"Completed cases: {summary.completed_cases}")
    print(f"Accuracy (completed only): {accuracy_display}")
    print(
        f"Errors -> provider: {summary.provider_errors}, "
        f"processing: {summary.processing_errors}, input: {summary.input_errors}"
    )
    for item in report.results:
        actual = item.actual_outcome.value if item.actual_outcome else "null"
        status = item.processing_status or "missing"
        print(
            f"- {item.case_id} ({item.image}): "
            f"expected={item.expected_outcome.value}, actual={actual}, "
            f"status={status}, category={item.result_category}"
        )
    print(f"JSON report: {json_path}")
    print(f"CSV report: {csv_path}")

    has_execution_errors = (
        summary.provider_errors > 0
        or summary.processing_errors > 0
        or summary.input_errors > 0
    )
    return 1 if has_execution_errors else 0


def _run_intake_cli(args: argparse.Namespace) -> int:
    dataset_dir: Path = (
        args.dataset_dir or args.photos_dir or DEFAULT_BATCH2_DATASET_DIR
    )
    manifest_path: Path = args.manifest or (dataset_dir / "manifest.json")
    output_dir: Path = args.output_dir or (dataset_dir / "reports")
    report = validate_batch2_intake(
        dataset_dir=dataset_dir,
        manifest_path=manifest_path,
        review_methodology=args.review_methodology,
    )
    report_path = write_intake_report(report, output_dir)
    print(format_intake_summary(report))
    print(f"Intake report: {report_path}")
    if not report.integrity_passed:
        return 1
    if args.require_complete and report.remaining_needed_count > 0:
        return 1
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    analyzer: Any | None = None,
    service: VisionAnalysisService | None = None,
) -> int:
    """Execute Batch 1 evaluation, Batch 2 evaluation, or Batch 2 intake validation."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.validate_intake:
        return _run_intake_cli(args)

    is_batch2 = args.dataset_dir is not None or args.split is not None
    if not is_batch2:
        return _run_batch1_cli(args, analyzer=analyzer)

    dataset_dir: Path = (
        args.dataset_dir or args.photos_dir or DEFAULT_BATCH2_DATASET_DIR
    )
    split: SplitSelector = args.split or "dev"
    manifest_path: Path = args.manifest or (dataset_dir / "manifest.json")
    output_dir: Path = args.output_dir or (dataset_dir / "reports")

    if not manifest_path.is_file():
        print(f"Error: manifest file not found: {manifest_path}", file=sys.stderr)
        return 1

    if args.live and split in {"held_out", "all"} and not args.confirm_held_out:
        print(
            "Error: live held_out evaluation requires frozen prompt/model confirmation "
            "(--confirm-held-out).",
            file=sys.stderr,
        )
        return 1

    try:
        report = run_batch2_evaluation(
            dataset_dir=dataset_dir,
            manifest_path=manifest_path,
            split=split,
            service=service,
            analyzer=analyzer,
            prompt_version=args.prompt_version,
            model_name=args.model_name,
            live=bool(args.live),
            review_methodology=args.review_methodology,
            require_unpaid_tier_permission=bool(args.unpaid_tier),
            checkpoint_path=args.checkpoint_path,
            resume=bool(args.resume),
            min_request_interval_seconds=float(args.min_interval_seconds),
            rpm_limit=args.rpm_limit,
            max_requests=args.max_requests,
            freeze_config_path=args.freeze_config_path,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    json_path, csv_path = write_batch2_reports(report, output_dir)

    print(f"Run ID: {report.run_id} ({report.evaluation_mode})")
    print(
        f"Dataset: {report.dataset_version} ({report.dataset_status}), "
        f"split={report.split}, review_methodology={report.review_methodology}"
    )
    print(f"Model: {report.model_name}, prompt_version={report.prompt_version}")
    if report.checkpoint_path:
        print(
            f"Checkpoint: {report.checkpoint_path} "
            f"(resumed={report.resumed_from_checkpoint_cases}, "
            f"new={report.newly_evaluated_cases}, remaining={report.remaining_unprocessed_cases})"
        )
    if report.quota_exhausted_stopped and report.remaining_unprocessed_cases > 0:
        ckpt_flag = f"--checkpoint-path \"{report.checkpoint_path}\" --resume" if report.checkpoint_path else ""
        print(
            f"QUOTA/CAP PAUSE: {report.remaining_unprocessed_cases} case(s) remaining. "
            f"Resume with: python -m auditra.vision.evaluate --dataset-dir \"{dataset_dir}\" "
            f"--split {split} --model-name {report.model_name} --prompt-version {report.prompt_version} "
            f"--review-methodology {report.review_methodology} --live {ckpt_flag}".strip()
        )

    has_errors = False
    for split_name in ("dev", "held_out"):
        split_report = report.splits.get(split_name)
        if split_report is None:
            continue
        overall = split_report.overall
        acc = (
            f"{overall.exact_match_accuracy_percent:.2f}% "
            f"({overall.correct_predictions}/{overall.completed_cases})"
            if overall.exact_match_accuracy_percent is not None
            else "N/A (0 completed cases)"
        )
        print(
            f"[{split_name}] total={overall.total_cases}, completed={overall.completed_cases}, "
            f"accuracy={acc}, fp={overall.false_positives}, fn={overall.false_negatives}, "
            f"provider_failures={overall.provider_failure_count}, "
            f"processing_errors={overall.processing_error_count}, input_errors={overall.input_error_count}"
        )
        if (
            overall.provider_failure_count > 0
            or overall.processing_error_count > 0
            or overall.input_error_count > 0
        ):
            has_errors = True

    print(f"JSON report: {json_path}")
    print(f"CSV report: {csv_path}")
    return 1 if has_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
