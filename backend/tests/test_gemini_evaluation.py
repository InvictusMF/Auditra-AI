"""Offline tests for the four-photo batch evaluation manifest and runner."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from auditra.config import Settings
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
)
from auditra.vision.evaluate import (
    DEFAULT_MANIFEST_PATH,
    EvaluationReport,
    load_manifest,
    main as evaluate_main,
    run_evaluation,
)
from auditra.vision.gemini import GeminiVisionAnalyzer


def _write_sample_photos(photos_dir: Path, names: list[str]) -> None:
    photos_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        (photos_dir / name).write_bytes(b"\xff\xd8\xff\xe0sample-counter-jpeg")


def _write_manifest(photos_dir: Path, cases: list[dict[str, str]]) -> Path:
    manifest_path = photos_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "audit_id": "aud_2026_12_voltra_s17",
                "rule_id": "rule_counter_unobstructed",
                "rule_criterion": "Counter and approach must remain clear.",
                "required_view": "Full checkout counter and approach in one frame.",
                "cases": cases,
            }
        ),
        encoding="utf-8",
    )
    return manifest_path


class _MappingAnalyzer:
    def __init__(self, responses_by_evidence_id: dict[str, ProposedFinding]) -> None:
        self._responses = responses_by_evidence_id
        self._model = "gemini-4-hydrogen"

    def analyze(self, request: AnalysisRequest) -> ProposedFinding:
        return self._responses[request.evidence_id]


def test_committed_manifest_defines_four_expected_counter_cases() -> None:
    manifest = load_manifest(DEFAULT_MANIFEST_PATH)

    assert manifest.audit_id == "aud_2026_12_voltra_s17"
    assert manifest.rule_id == "rule_counter_unobstructed"
    assert [(c.image, c.expected_outcome) for c in manifest.cases] == [
        ("clear_counter.jpg", ProposedOutcome.PASS),
        ("obstructed_counter.jpg", ProposedOutcome.FAIL),
        ("cropped_approach.jpg", ProposedOutcome.INSUFFICIENT_EVIDENCE),
        ("corrected_counter.jpg", ProposedOutcome.PASS),
    ]


def test_evaluate_cli_records_full_accuracy_and_writes_json_and_csv(
    tmp_path: Path,
) -> None:
    photos_dir = tmp_path / "counter_photos"
    reports_dir = tmp_path / "reports"
    cases = [
        {
            "case_id": "case_1",
            "image": "clear_counter.jpg",
            "expected_outcome": "pass",
            "description": "Clear counter.",
        },
        {
            "case_id": "case_2",
            "image": "obstructed_counter.jpg",
            "expected_outcome": "fail",
            "description": "Obstructed counter.",
        },
        {
            "case_id": "case_3",
            "image": "cropped_approach.jpg",
            "expected_outcome": "insufficient_evidence",
            "description": "Cropped approach.",
        },
        {
            "case_id": "case_4",
            "image": "corrected_counter.jpg",
            "expected_outcome": "pass",
            "description": "Corrected counter.",
        },
    ]
    _write_sample_photos(photos_dir, [c["image"] for c in cases])
    _write_manifest(photos_dir, cases)

    expected_by_evidence = {
        "ev_eval_case_1": (ProposedOutcome.PASS, "Counter and approach clear."),
        "ev_eval_case_2": (ProposedOutcome.FAIL, "Box blocks customer approach."),
        "ev_eval_case_3": (
            ProposedOutcome.INSUFFICIENT_EVIDENCE,
            "Cropped above floor level.",
        ),
        "ev_eval_case_4": (ProposedOutcome.PASS, "Obstruction removed."),
    }

    class _FakeClient:
        def __init__(self) -> None:
            self.index = 0
            self.outcomes = [
                expected_by_evidence["ev_eval_case_1"],
                expected_by_evidence["ev_eval_case_2"],
                expected_by_evidence["ev_eval_case_3"],
                expected_by_evidence["ev_eval_case_4"],
            ]
            self.interactions = SimpleNamespace(create=self._create)

        def _create(self, **_kwargs: Any) -> Any:
            outcome, obs = self.outcomes[self.index]
            self.index += 1
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {"proposed_outcome": outcome.value, "observation": obs}
                ),
            )

    analyzer = GeminiVisionAnalyzer(
        settings=Settings(
            environment="test",
            gemini_api_key="dummy-key",
            gemini_model="gemini-4-hydrogen",
        ),
        client=_FakeClient(),
    )

    exit_code = evaluate_main(
        ["--photos-dir", str(photos_dir), "--output-dir", str(reports_dir)],
        analyzer=analyzer,
    )

    assert exit_code == 0
    json_report = reports_dir / "evaluation_report.json"
    csv_report = reports_dir / "evaluation_report.csv"
    assert json_report.is_file()
    assert csv_report.is_file()

    parsed = EvaluationReport.model_validate_json(json_report.read_text(encoding="utf-8"))
    assert parsed.summary.total_cases == 4
    assert parsed.summary.completed_cases == 4
    assert parsed.summary.correct_predictions == 4
    assert parsed.summary.incorrect_predictions == 0
    assert parsed.summary.provider_errors == 0
    assert parsed.summary.processing_errors == 0
    assert parsed.summary.input_errors == 0
    assert parsed.summary.accuracy_on_completed == 1.0
    assert parsed.summary.accuracy_percent == 100.0

    with csv_report.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4
    assert all(row["result_category"] == "correct_prediction" for row in rows)
    assert all(row["outcome_match"] == "True" for row in rows)


def test_evaluate_distinguishes_provider_errors_from_incorrect_predictions(
    tmp_path: Path,
) -> None:
    photos_dir = tmp_path / "counter_photos"
    reports_dir = tmp_path / "reports"
    cases = [
        {
            "case_id": "case_1",
            "image": "clear_counter.jpg",
            "expected_outcome": "pass",
            "description": "Clear counter.",
        },
        {
            "case_id": "case_2",
            "image": "obstructed_counter.jpg",
            "expected_outcome": "fail",
            "description": "Obstructed counter.",
        },
        {
            "case_id": "case_3",
            "image": "cropped_approach.jpg",
            "expected_outcome": "insufficient_evidence",
            "description": "Cropped approach.",
        },
        {
            "case_id": "case_4",
            "image": "corrected_counter.jpg",
            "expected_outcome": "pass",
            "description": "Corrected counter.",
        },
    ]
    _write_sample_photos(photos_dir, [c["image"] for c in cases])
    _write_manifest(photos_dir, cases)

    analyzer = _MappingAnalyzer(
        {
            "ev_eval_case_1": ProposedFinding(
                finding_id="fnd_1",
                audit_id="aud_2026_12_voltra_s17",
                rule_id="rule_counter_unobstructed",
                evidence_id="ev_eval_case_1",
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Clear.",
            ),
            "ev_eval_case_2": ProposedFinding(
                finding_id="fnd_2",
                audit_id="aud_2026_12_voltra_s17",
                rule_id="rule_counter_unobstructed",
                evidence_id="ev_eval_case_2",
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Missed small box.",
            ),
            "ev_eval_case_3": ProposedFinding(
                finding_id="fnd_3",
                audit_id="aud_2026_12_voltra_s17",
                rule_id="rule_counter_unobstructed",
                evidence_id="ev_eval_case_3",
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
                observation="Cropped floor.",
            ),
            "ev_eval_case_4": ProposedFinding(
                finding_id="fnd_4",
                audit_id="aud_2026_12_voltra_s17",
                rule_id="rule_counter_unobstructed",
                evidence_id="ev_eval_case_4",
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation="Quota exceeded.",
            ),
        }
    )

    exit_code = evaluate_main(
        ["--photos-dir", str(photos_dir), "--output-dir", str(reports_dir)],
        analyzer=analyzer,
    )

    assert exit_code == 1
    report = EvaluationReport.model_validate_json(
        (reports_dir / "evaluation_report.json").read_text(encoding="utf-8")
    )
    assert report.summary.total_cases == 4
    assert report.summary.completed_cases == 3
    assert report.summary.correct_predictions == 2
    assert report.summary.incorrect_predictions == 1
    assert report.summary.provider_errors == 1
    assert report.summary.accuracy_on_completed == 0.6667
    assert report.summary.accuracy_percent == 66.67

    by_id = {r.case_id: r for r in report.results}
    assert by_id["case_2"].result_category == "incorrect_prediction"
    assert by_id["case_2"].outcome_match is False
    assert by_id["case_4"].result_category == "provider_error"
    assert by_id["case_4"].actual_outcome is None
    assert by_id["case_4"].outcome_match is None


def test_evaluate_handles_missing_images_and_processing_failures(tmp_path: Path) -> None:
    photos_dir = tmp_path / "counter_photos"
    cases = [
        {
            "case_id": "case_1",
            "image": "missing.jpg",
            "expected_outcome": "pass",
            "description": "Missing photo.",
        },
        {
            "case_id": "case_2",
            "image": "broken.jpg",
            "expected_outcome": "fail",
            "description": "Failed processing.",
        },
        {
            "case_id": "case_3",
            "image": "../outside.jpg",
            "expected_outcome": "pass",
            "description": "Path traversal attempt.",
        },
    ]
    _write_sample_photos(photos_dir, ["broken.jpg"])
    _write_manifest(photos_dir, cases)

    analyzer = _MappingAnalyzer(
        {
            "ev_eval_case_2": ProposedFinding(
                finding_id="fnd_bad",
                audit_id="aud_2026_12_voltra_s17",
                rule_id="rule_counter_unobstructed",
                evidence_id="ev_eval_case_2",
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Malformed JSON response.",
            )
        }
    )

    report = run_evaluation(photos_dir=photos_dir, analyzer=analyzer)

    assert report.summary.total_cases == 3
    assert report.summary.completed_cases == 0
    assert report.summary.input_errors == 2
    assert report.summary.processing_errors == 1
    assert report.summary.accuracy_on_completed is None
    assert report.summary.accuracy_percent is None
