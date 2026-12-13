"""Standalone batch evaluation runner for the four labeled counter photos."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Literal, Sequence

from pydantic import BaseModel, Field

from auditra.config import BACKEND_DIR, get_settings
from auditra.vision.cli import detect_media_type
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedOutcome,
    VisionAnalyzer,
)
from auditra.vision.gemini import GeminiVisionAnalyzer

DEFAULT_PHOTOS_DIR = BACKEND_DIR / "evaluation" / "counter_photos"
DEFAULT_MANIFEST_PATH = DEFAULT_PHOTOS_DIR / "manifest.json"
DEFAULT_REPORTS_DIR = BACKEND_DIR / "evaluation" / "reports"

ResultCategory = Literal[
    "correct_prediction",
    "incorrect_prediction",
    "provider_error",
    "processing_error",
    "input_error",
]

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


class EvaluationCase(BaseModel):
    """Single labeled evaluation case from `manifest.json`."""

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
    """Recorded outcome and error classification for one evaluation image."""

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
    """Aggregate metrics separating API/input errors from model predictions."""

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
    """Full JSON-serializable batch evaluation report."""

    generated_at: str
    model: str
    manifest_path: str
    photos_dir: str
    summary: EvaluationSummary
    results: list[CaseEvaluationResult]


def load_manifest(manifest_path: Path) -> EvaluationManifest:
    """Load and validate the counter-photo evaluation manifest."""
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
    """Evaluate all cases in the manifest and return a structured report."""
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
    """Persist evaluation results as JSON and CSV reports."""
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


def build_parser() -> argparse.ArgumentParser:
    """Build argument parser for batch evaluation."""
    parser = argparse.ArgumentParser(
        description="Run four-photo batch evaluation with GeminiVisionAnalyzer."
    )
    parser.add_argument(
        "--photos-dir",
        type=Path,
        default=DEFAULT_PHOTOS_DIR,
        help="Directory containing the four counter photos and manifest.json.",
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
        default=DEFAULT_REPORTS_DIR,
        help="Directory where evaluation_report.json and evaluation_report.csv are written.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    analyzer: VisionAnalyzer | None = None,
) -> int:
    """Execute batch evaluation, save JSON/CSV reports, and print a summary."""
    parser = build_parser()
    args = parser.parse_args(argv)
    photos_dir: Path = args.photos_dir
    manifest_path: Path = args.manifest or (photos_dir / "manifest.json")

    if not manifest_path.is_file():
        print(f"Error: manifest file not found: {manifest_path}", file=sys.stderr)
        return 1

    report = run_evaluation(
        photos_dir=photos_dir,
        manifest_path=manifest_path,
        analyzer=analyzer,
    )
    json_path, csv_path = write_reports(report, args.output_dir)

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


if __name__ == "__main__":
    raise SystemExit(main())
