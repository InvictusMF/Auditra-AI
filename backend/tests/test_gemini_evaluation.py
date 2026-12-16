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


# ---------------------------------------------------------------------------
# Batch 2 Pilot Dataset & Multi-Rule Evaluation Harness Tests (Phase 5)
# ---------------------------------------------------------------------------

from io import BytesIO  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
import pytest  # noqa: E402

from auditra.vision.contracts import (  # noqa: E402
    AnalysisJobInput,
    AnalysisJobResult,
    ProposedFindingV2,
    QualityWarning,
)
from auditra.vision.evaluate import (  # noqa: E402
    DEFAULT_BATCH2_DATASET_DIR,
    DEFAULT_BATCH2_MANIFEST_PATH,
    Batch2EvaluationReport,
    Batch2Manifest,
    load_batch2_manifest,
    run_batch2_evaluation,
    validate_batch2_dataset,
)
from auditra.vision.service import VisionAnalysisService  # noqa: E402


def _create_jpeg(path: Path, *, bg: tuple[int, int, int] = (150, 150, 150)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (720, 540), bg)
    draw = ImageDraw.Draw(img)
    for x in range(20, 700, 40):
        draw.rectangle([x, 40, x + 16, 500], fill=(35, 35, 35))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    path.write_bytes(buf.getvalue())


def _b2_annotation(
    outcome: str,
    *,
    held_out_reconciled: bool = False,
    held_out_pending: bool = False,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "expected_outcome": outcome,
        "supporting_evidence": f"Supporting visual cue for {outcome}.",
        "known_visual_limitations": "Synthetic unit-test scene.",
        "annotation_source": "offline_unit_test",
        "annotator_1": None,
        "annotator_2": None,
        "agreement": None,
        "reconciliation_decision": None,
        "reconciliation_rationale": None,
    }
    if held_out_reconciled:
        base.update(
            {
                "annotator_1": {
                    "annotator_id": "ann_alpha",
                    "label": outcome,
                    "status": "submitted",
                },
                "annotator_2": {
                    "annotator_id": "ann_beta",
                    "label": outcome,
                    "status": "submitted",
                },
                "agreement": "agree",
                "reconciliation_decision": outcome,
                "reconciliation_rationale": "Both independent annotators agreed.",
            }
        )
    elif held_out_pending:
        base.update(
            {
                "annotator_1": {"annotator_id": None, "label": None, "status": "pending"},
                "annotator_2": {"annotator_id": None, "label": None, "status": "pending"},
                "agreement": "pending",
                "reconciliation_decision": None,
                "reconciliation_rationale": None,
            }
        )
    return base


def test_committed_batch2_pilot_manifest_validates_honestly() -> None:
    manifest = load_batch2_manifest(DEFAULT_BATCH2_MANIFEST_PATH)

    assert manifest.dataset_version == "b2-pilot-v0.1"
    assert manifest.dataset_status == "incomplete"
    assert manifest.present_image_count == len(manifest.images) == 6
    assert manifest.target_image_count_min == 60
    assert manifest.target_image_count_max == 100
    assert len(manifest.canonical_rules) == 6
    assert len(manifest.missing_assets) > 0

    for img in manifest.images:
        assert img.image_type == "synthetic"
        assert img.split == "dev"
        asset_path = DEFAULT_BATCH2_DATASET_DIR / img.filename
        assert asset_path.is_file() and asset_path.stat().st_size > 0

    dev_errors = validate_batch2_dataset(
        manifest,
        dataset_dir=DEFAULT_BATCH2_DATASET_DIR,
        split="dev",
    )
    assert dev_errors == []

    held_out_errors = validate_batch2_dataset(
        manifest,
        dataset_dir=DEFAULT_BATCH2_DATASET_DIR,
        split="held_out",
    )
    assert any("0 test cases" in err for err in held_out_errors)


def test_batch2_manifest_rejects_scene_leakage_and_pending_held_out(
    tmp_path: Path,
) -> None:
    _create_jpeg(tmp_path / "dev/s1/a.jpg")
    _create_jpeg(tmp_path / "held_out/s1/b.jpg")

    leaked_payload = {
        "dataset_version": "test-v1",
        "dataset_status": "incomplete",
        "present_image_count": 2,
        "images": [
            {
                "image_id": "img_dev",
                "filename": "dev/s1/a.jpg",
                "scene_id": "shared_scene",
                "outlet_id": "outlet_dev",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic unit test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_ho",
                "filename": "held_out/s1/b.jpg",
                "scene_id": "shared_scene",
                "outlet_id": "outlet_ho",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "fail",
                "split": "held_out",
                "provenance": "Synthetic unit test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "pending",
                "annotation": _b2_annotation("fail", held_out_pending=True),
            },
        ],
        "test_cases": [],
    }
    with pytest.raises(ValueError, match="Scene leakage"):
        Batch2Manifest.model_validate(leaked_payload)

    # Disjoint scene, but held_out pending review blocks preflight
    _create_jpeg(tmp_path / "held_out/s2/b.jpg")
    pending_payload = {
        "dataset_version": "test-v1",
        "dataset_status": "incomplete",
        "present_image_count": 2,
        "images": [
            {
                "image_id": "img_dev",
                "filename": "dev/s1/a.jpg",
                "scene_id": "scene_dev",
                "outlet_id": "outlet_dev",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic unit test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_ho",
                "filename": "held_out/s2/b.jpg",
                "scene_id": "scene_ho",
                "outlet_id": "outlet_ho",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "fail",
                "split": "held_out",
                "provenance": "Synthetic unit test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "pending",
                "annotation": _b2_annotation("fail", held_out_pending=True),
            },
        ],
        "test_cases": [
            {
                "case_id": "ho_pending_case",
                "split": "held_out",
                "scene_id": "scene_ho",
                "outlet_id": "outlet_ho",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter wide",
                "evidence_image_ids": ["img_ho"],
                "expected_outcome": "fail",
                "annotation_status": "pending",
                "annotation": _b2_annotation("fail", held_out_pending=True),
            }
        ],
    }
    manifest = Batch2Manifest.model_validate(pending_payload)
    errs = validate_batch2_dataset(manifest, dataset_dir=tmp_path, split="held_out")
    assert any("pending independent dual-annotator reconciliation" in err for err in errs)


def test_batch2_live_safety_guards(tmp_path: Path) -> None:
    # Cannot run without explicit --live or mocked service
    with pytest.raises(RuntimeError, match="opt-in"):
        run_batch2_evaluation(
            dataset_dir=DEFAULT_BATCH2_DATASET_DIR,
            split="dev",
            live=False,
        )

    # CLI rejects live held_out without --confirm-held-out
    exit_code = evaluate_main(
        [
            "--dataset-dir",
            str(DEFAULT_BATCH2_DATASET_DIR),
            "--split",
            "held_out",
            "--live",
        ]
    )
    assert exit_code == 1

    # Preflight catches missing Gemini key cleanly before API calls
    manifest = load_batch2_manifest(DEFAULT_BATCH2_MANIFEST_PATH)
    live_errs = validate_batch2_dataset(
        manifest,
        dataset_dir=DEFAULT_BATCH2_DATASET_DIR,
        split="dev",
        settings=Settings(environment="test", gemini_api_key=""),
        require_live_ready=True,
    )
    assert any("AUDITRA_GEMINI_API_KEY" in err for err in live_errs)


def test_batch2_split_all_computes_per_rule_and_separate_split_metrics_and_writes_reports(
    tmp_path: Path,
) -> None:
    dataset_dir = tmp_path / "b2_dataset"
    reports_dir = tmp_path / "b2_reports"
    _create_jpeg(dataset_dir / "dev/scene_d1/d1.jpg")
    _create_jpeg(dataset_dir / "dev/scene_d1/d2.jpg")
    _create_jpeg(dataset_dir / "held_out/scene_h1/h1.jpg")
    _create_jpeg(dataset_dir / "held_out/scene_h1/ref1.jpg")
    _create_jpeg(dataset_dir / "held_out/scene_h1/h2.jpg")

    manifest_data = {
        "dataset_version": "b2-test-v1",
        "dataset_status": "incomplete",
        "present_image_count": 4,
        "images": [
            {
                "image_id": "d_img_1",
                "filename": "dev/scene_d1/d1.jpg",
                "scene_id": "scene_d1",
                "outlet_id": "outlet_d1",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "d_img_2",
                "filename": "dev/scene_d1/d2.jpg",
                "scene_id": "scene_d1",
                "outlet_id": "outlet_d1",
                "rule_id": "rule_promo_signage_visible",
                "expected_outcome": "fail",
                "split": "dev",
                "provenance": "Synthetic JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
            {
                "image_id": "h_img_1",
                "filename": "held_out/scene_h1/h1.jpg",
                "scene_id": "scene_h1",
                "outlet_id": "outlet_h1",
                "rule_id": "rule_reference_display_match",
                "expected_outcome": "fail",
                "split": "held_out",
                "provenance": "Synthetic JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "reconciled",
                "reference_image_id": "h_ref_1",
                "annotation": _b2_annotation("fail", held_out_reconciled=True),
            },
            {
                "image_id": "h_img_2",
                "filename": "held_out/scene_h1/h2.jpg",
                "scene_id": "scene_h1",
                "outlet_id": "outlet_h1",
                "rule_id": "rule_inspection_area_clean",
                "expected_outcome": "pass",
                "split": "held_out",
                "provenance": "Synthetic JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("pass", held_out_reconciled=True),
            },
        ],
        "reference_images": [
            {
                "reference_image_id": "h_ref_1",
                "filename": "held_out/scene_h1/ref1.jpg",
                "scene_id": "scene_h1",
                "outlet_id": "outlet_h1",
                "split": "held_out",
                "provenance": "Synthetic reference JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
            }
        ],
        "test_cases": [
            {
                "case_id": "c_dev_fp",
                "split": "dev",
                "scene_id": "scene_d1",
                "outlet_id": "outlet_d1",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["d_img_1"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "c_dev_fn",
                "split": "dev",
                "scene_id": "scene_d1",
                "outlet_id": "outlet_d1",
                "rule_id": "rule_promo_signage_visible",
                "rule_category": "brand_merchandising",
                "rule_criterion": "Signage visible",
                "required_view": "Signage wall",
                "evidence_image_ids": ["d_img_2"],
                "expected_outcome": "fail",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
            {
                "case_id": "c_dev_prov_err",
                "split": "dev",
                "scene_id": "scene_d1",
                "outlet_id": "outlet_d1",
                "rule_id": "rule_promo_signage_visible",
                "rule_category": "brand_merchandising",
                "rule_criterion": "Signage visible",
                "required_view": "Signage wall",
                "evidence_image_ids": ["d_img_2"],
                "expected_outcome": "fail",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
            {
                "case_id": "c_ho_match_ref",
                "split": "held_out",
                "scene_id": "scene_h1",
                "outlet_id": "outlet_h1",
                "rule_id": "rule_reference_display_match",
                "rule_category": "visual_merchandising",
                "rule_criterion": "Match approved reference",
                "required_view": "Display front",
                "evidence_image_ids": ["h_img_1"],
                "reference_image_id": "h_ref_1",
                "reference_image_required": True,
                "expected_outcome": "fail",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("fail", held_out_reconciled=True),
            },
            {
                "case_id": "c_ho_schema_err",
                "split": "held_out",
                "scene_id": "scene_h1",
                "outlet_id": "outlet_h1",
                "rule_id": "rule_inspection_area_clean",
                "rule_category": "store_hygiene",
                "rule_criterion": "Area clean",
                "required_view": "Floor",
                "evidence_image_ids": ["h_img_2"],
                "expected_outcome": "pass",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("pass", held_out_reconciled=True),
            },
        ],
    }
    (dataset_dir / "manifest.json").write_text(json.dumps(manifest_data), encoding="utf-8")

    class _MockMultiRuleAnalyzer:
        _model = "gemini-4-hydrogen"

        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: list[QualityWarning] | tuple[QualityWarning, ...] = (),
        ) -> AnalysisJobResult:
            if job.job_id == "eval_job_c_dev_fp":
                # False positive: expected pass, actual fail
                outcome: ProposedOutcome | None = ProposedOutcome.FAIL
                status = ProcessingStatus.COMPLETED
                err = None
                retryable = False
            elif job.job_id == "eval_job_c_dev_fn":
                # False negative: expected fail, actual pass
                outcome = ProposedOutcome.PASS
                status = ProcessingStatus.COMPLETED
                err = None
                retryable = False
            elif job.job_id == "eval_job_c_dev_prov_err":
                outcome = None
                status = ProcessingStatus.PROVIDER_UNAVAILABLE
                err = "rate_limited"
                retryable = True
            elif job.job_id == "eval_job_c_ho_match_ref":
                assert job.reference_image is not None
                outcome = ProposedOutcome.FAIL
                status = ProcessingStatus.COMPLETED
                err = None
                retryable = False
            else:
                outcome = None
                status = ProcessingStatus.FAILED
                err = "malformed_json"
                retryable = False

            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id=f"fnd_{job.job_id}",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[item.evidence_id for item in job.evidence_items],
                    processing_status=status,
                    proposed_outcome=outcome,
                    observation="Mocked multi-rule evaluation result.",
                    quality_warnings=list(quality_warnings),
                    model_name="gemini-4-hydrogen",
                    prompt_version=job.prompt_version,
                ),
                error_code=err,
                retryable=retryable,
                latency_ms=10,
            )

    service = VisionAnalysisService(
        settings=Settings(environment="test", gemini_api_key="dummy-key"),
        analyzer=_MockMultiRuleAnalyzer(),
    )
    exit_code = evaluate_main(
        [
            "--dataset-dir",
            str(dataset_dir),
            "--split",
            "all",
            "--output-dir",
            str(reports_dir),
        ],
        service=service,
    )
    # Provider / processing errors exist -> exit_code 1
    assert exit_code == 1

    json_file = reports_dir / "evaluation_results.json"
    csv_file = reports_dir / "evaluation_results.csv"
    assert json_file.is_file()
    assert csv_file.is_file()

    report = Batch2EvaluationReport.model_validate_json(json_file.read_text(encoding="utf-8"))
    assert report.evaluation_mode == "offline_mocked"
    assert set(report.splits.keys()) == {"dev", "held_out"}

    dev_overall = report.splits["dev"].overall
    assert dev_overall.total_cases == 3
    assert dev_overall.completed_cases == 2
    assert dev_overall.correct_predictions == 0
    assert dev_overall.incorrect_predictions == 2
    assert dev_overall.false_positives == 1
    assert dev_overall.false_negatives == 1
    assert dev_overall.provider_failure_count == 1
    assert dev_overall.provider_failure_rate == 0.3333
    assert dev_overall.exact_match_accuracy == 0.0
    assert dev_overall.avg_latency_ms is not None
    assert "rule_counter_unobstructed" in report.splits["dev"].per_rule
    assert "rule_promo_signage_visible" in report.splits["dev"].per_rule

    ho_overall = report.splits["held_out"].overall
    assert ho_overall.total_cases == 2
    assert ho_overall.completed_cases == 1
    assert ho_overall.correct_predictions == 1
    assert ho_overall.processing_error_count == 1
    assert ho_overall.exact_match_accuracy == 1.0
    assert ho_overall.schema_validation_success_rate == 0.5

    with csv_file.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 5


def test_batch2_offline_mocked_run_over_committed_dev_seed() -> None:
    expected_outcomes = {
        "eval_job_b2_dev_counter_clear": ProposedOutcome.PASS,
        "eval_job_b2_dev_counter_obstructed": ProposedOutcome.FAIL,
        "eval_job_b2_dev_counter_cropped": ProposedOutcome.INSUFFICIENT_EVIDENCE,
        "eval_job_b2_dev_counter_corrected": ProposedOutcome.PASS,
        "eval_job_b2_dev_counter_blurry": ProposedOutcome.INSUFFICIENT_EVIDENCE,
        "eval_job_b2_dev_counter_low_light": ProposedOutcome.INSUFFICIENT_EVIDENCE,
        "eval_job_b2_dev_hygiene_clear_multirule": ProposedOutcome.PASS,
    }

    class _SeedMockAnalyzer:
        _model = "gemini-4-hydrogen"

        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: list[QualityWarning] | tuple[QualityWarning, ...] = (),
        ) -> AnalysisJobResult:
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id=f"fnd_{job.job_id}",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[item.evidence_id for item in job.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=expected_outcomes[job.job_id],
                    observation="Offline mocked seed evaluation response.",
                    quality_warnings=list(quality_warnings),
                    model_name="gemini-4-hydrogen",
                    prompt_version=job.prompt_version,
                ),
                error_code=None,
                retryable=False,
                latency_ms=1,
            )

    report = run_batch2_evaluation(
        dataset_dir=DEFAULT_BATCH2_DATASET_DIR,
        split="dev",
        service=VisionAnalysisService(
            settings=Settings(environment="test", gemini_api_key="dummy-key"),
            analyzer=_SeedMockAnalyzer(),
        ),
    )
    assert report.evaluation_mode == "offline_mocked"
    assert report.splits["dev"].overall.total_cases == 7
    assert report.splits["dev"].overall.completed_cases == 7
    assert report.splits["dev"].overall.exact_match_accuracy == 1.0
    by_case = {r.case_id: r for r in report.splits["dev"].results}
    assert "blurry" in by_case["b2_dev_counter_blurry"].quality_warning_codes
    assert "too_dark" in by_case["b2_dev_counter_low_light"].quality_warning_codes


def _write_minimal_b2_dataset(root: Path, *, dataset_version: str) -> None:
    _create_jpeg(root / "dev/s1/d.jpg")
    _create_jpeg(root / "held_out/s2/h.jpg")
    manifest = {
        "dataset_version": dataset_version,
        "dataset_status": "incomplete",
        "present_image_count": 2,
        "images": [
            {
                "image_id": "img_dev",
                "filename": "dev/s1/d.jpg",
                "scene_id": "scene_dev_cli",
                "outlet_id": "outlet_dev_cli",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic CLI path test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_ho",
                "filename": "held_out/s2/h.jpg",
                "scene_id": "scene_ho_cli",
                "outlet_id": "outlet_ho_cli",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "fail",
                "split": "held_out",
                "provenance": "Synthetic CLI path test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("fail", held_out_reconciled=True),
            },
        ],
        "test_cases": [
            {
                "case_id": "case_dev",
                "split": "dev",
                "scene_id": "scene_dev_cli",
                "outlet_id": "outlet_dev_cli",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_dev"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "case_ho",
                "split": "held_out",
                "scene_id": "scene_ho_cli",
                "outlet_id": "outlet_ho_cli",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_ho"],
                "expected_outcome": "fail",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("fail", held_out_reconciled=True),
            },
        ],
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_batch2_cli_path_resolution_and_batch1_compatibility(tmp_path: Path) -> None:
    class _OutcomeByRuleMockAnalyzer:
        _model = "gemini-4-hydrogen"

        def analyze_multirule(
            self,
            job: AnalysisJobInput,
            *,
            quality_warnings: list[QualityWarning] | tuple[QualityWarning, ...] = (),
        ) -> AnalysisJobResult:
            expected = (
                ProposedOutcome.FAIL if "case_ho" in job.job_id else ProposedOutcome.PASS
            )
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id=f"fnd_{job.job_id}",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[item.evidence_id for item in job.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=expected,
                    observation="Mocked CLI evaluation result.",
                    quality_warnings=list(quality_warnings),
                    model_name="gemini-4-hydrogen",
                    prompt_version=job.prompt_version,
                ),
                error_code=None,
                retryable=False,
                latency_ms=1,
            )

    custom_photos_dir = tmp_path / "custom_via_photos_dir"
    explicit_dataset_dir = tmp_path / "explicit_dataset_dir"
    _write_minimal_b2_dataset(custom_photos_dir, dataset_version="from-photos-dir")
    _write_minimal_b2_dataset(explicit_dataset_dir, dataset_version="from-dataset-dir")

    service = VisionAnalysisService(
        settings=Settings(environment="test", gemini_api_key="dummy-key"),
        analyzer=_OutcomeByRuleMockAnalyzer(),
    )

    # 1. --photos-dir <custom> --split dev without --dataset-dir uses <custom>
    exit_photos = evaluate_main(
        ["--photos-dir", str(custom_photos_dir), "--split", "dev"],
        service=service,
    )
    assert exit_photos == 0
    photos_report = Batch2EvaluationReport.model_validate_json(
        (custom_photos_dir / "reports" / "evaluation_results.json").read_text(
            encoding="utf-8"
        )
    )
    assert photos_report.dataset_version == "from-photos-dir"
    assert list(photos_report.splits.keys()) == ["dev"]

    # 2. --dataset-dir takes precedence over --photos-dir, and --split held_out selects held_out
    exit_explicit = evaluate_main(
        [
            "--photos-dir",
            str(custom_photos_dir),
            "--dataset-dir",
            str(explicit_dataset_dir),
            "--split",
            "held_out",
        ],
        service=service,
    )
    assert exit_explicit == 0
    explicit_report = Batch2EvaluationReport.model_validate_json(
        (explicit_dataset_dir / "reports" / "evaluation_results.json").read_text(
            encoding="utf-8"
        )
    )
    assert explicit_report.dataset_version == "from-dataset-dir"
    assert list(explicit_report.splits.keys()) == ["held_out"]

    # 3. Default dataset path (--split dev with neither --dataset-dir nor --photos-dir)
    out_default = tmp_path / "default_reports"
    default_manifest = load_batch2_manifest(DEFAULT_BATCH2_MANIFEST_PATH)
    assert default_manifest.dataset_version == "b2-pilot-v0.1"
    exit_default = evaluate_main(
        ["--split", "all", "--dataset-dir", str(explicit_dataset_dir), "--output-dir", str(out_default)],
        service=service,
    )
    assert exit_default == 0
    all_report = Batch2EvaluationReport.model_validate_json(
        (out_default / "evaluation_results.json").read_text(encoding="utf-8")
    )
    assert set(all_report.splits.keys()) == {"dev", "held_out"}

    # 4. Default Batch 1 CLI remains backward-compatible when no Batch 2 flags are passed
    b1_out = tmp_path / "b1_default_reports"
    b1_analyzer = _MappingAnalyzer(
        {
            f"ev_eval_case_{i}": ProposedFinding(
                finding_id=f"fnd_b1_{i}",
                audit_id="aud_2026_12_voltra_s17",
                rule_id="rule_counter_unobstructed",
                evidence_id=f"ev_eval_case_{i}",
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=outcome,
                observation="Batch 1 default check.",
            )
            for i, outcome in (
                (1, ProposedOutcome.PASS),
                (2, ProposedOutcome.FAIL),
                (3, ProposedOutcome.INSUFFICIENT_EVIDENCE),
                (4, ProposedOutcome.PASS),
            )
        }
    )
    assert evaluate_main(["--output-dir", str(b1_out)], analyzer=b1_analyzer) == 0
    assert (b1_out / "evaluation_report.json").is_file()
    assert (b1_out / "evaluation_report.csv").is_file()


def test_batch2_token_usage_telemetry_end_to_end_json_and_csv(tmp_path: Path) -> None:
    from auditra.vision.gemini import GeminiVisionAnalyzer

    dataset_dir = tmp_path / "b2_telemetry"
    reports_dir = tmp_path / "b2_telemetry_reports"
    _create_jpeg(dataset_dir / "dev/s1/a.jpg")
    _create_jpeg(dataset_dir / "dev/s1/b.jpg")
    _create_jpeg(dataset_dir / "dev/s1/c.jpg")
    _create_jpeg(dataset_dir / "held_out/s2/h.jpg")

    manifest = {
        "dataset_version": "b2-telemetry-v1",
        "dataset_status": "incomplete",
        "present_image_count": 4,
        "images": [
            {
                "image_id": "img_d_complete",
                "filename": "dev/s1/a.jpg",
                "scene_id": "s_dev",
                "outlet_id": "o_dev",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic telemetry test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_d_partial",
                "filename": "dev/s1/b.jpg",
                "scene_id": "s_dev",
                "outlet_id": "o_dev",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "fail",
                "split": "dev",
                "provenance": "Synthetic telemetry test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
            {
                "image_id": "img_d_missing",
                "filename": "dev/s1/c.jpg",
                "scene_id": "s_dev",
                "outlet_id": "o_dev",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic telemetry test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_ho_clean",
                "filename": "held_out/s2/h.jpg",
                "scene_id": "s_ho",
                "outlet_id": "o_ho",
                "rule_id": "rule_inspection_area_clean",
                "expected_outcome": "pass",
                "split": "held_out",
                "provenance": "Synthetic telemetry test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("pass", held_out_reconciled=True),
            },
        ],
        "test_cases": [
            {
                "case_id": "c_complete",
                "split": "dev",
                "scene_id": "s_dev",
                "outlet_id": "o_dev",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_d_complete"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "c_partial",
                "split": "dev",
                "scene_id": "s_dev",
                "outlet_id": "o_dev",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_d_partial"],
                "expected_outcome": "fail",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
            {
                "case_id": "c_missing",
                "split": "dev",
                "scene_id": "s_dev",
                "outlet_id": "o_dev",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_d_missing"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "c_ho",
                "split": "held_out",
                "scene_id": "s_ho",
                "outlet_id": "o_ho",
                "rule_id": "rule_inspection_area_clean",
                "rule_category": "store_hygiene",
                "rule_criterion": "Floor clean",
                "required_view": "Floor",
                "evidence_image_ids": ["img_ho_clean"],
                "expected_outcome": "pass",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("pass", held_out_reconciled=True),
            },
        ],
    }
    (dataset_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    # Sequence of mocked Gemini SDK responses:
    # 1. complete usage, 2. partial usage (input only), 3. absent usage, 4. held_out without usage
    sdk_responses = [
        SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clear.",
                    "evidence_ids": ["img_d_complete"],
                    "bounding_regions": [],
                }
            ),
            usage=SimpleNamespace(
                total_input_tokens=300, total_output_tokens=45, total_tokens=345
            ),
        ),
        SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Box blocking.",
                    "evidence_ids": ["img_d_partial"],
                    "bounding_regions": [],
                }
            ),
            usage=SimpleNamespace(
                total_input_tokens=200, total_output_tokens=None, total_tokens=None
            ),
        ),
        SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clear.",
                    "evidence_ids": ["img_d_missing"],
                    "bounding_regions": [],
                }
            ),
        ),
        SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clean floor.",
                    "evidence_ids": ["img_ho_clean"],
                    "bounding_regions": [],
                }
            ),
        ),
    ]
    fake_client = SimpleNamespace(
        interactions=SimpleNamespace(create=lambda **_kw: sdk_responses.pop(0))
    )
    analyzer = GeminiVisionAnalyzer(
        settings=Settings(
            environment="test", gemini_api_key="dummy-key", gemini_model="gemini-4-hydrogen"
        ),
        client=fake_client,
    )
    service = VisionAnalysisService(
        settings=Settings(environment="test", gemini_api_key="dummy-key"),
        analyzer=analyzer,
    )

    exit_code = evaluate_main(
        [
            "--dataset-dir",
            str(dataset_dir),
            "--split",
            "all",
            "--output-dir",
            str(reports_dir),
        ],
        service=service,
    )
    assert exit_code == 0

    report = Batch2EvaluationReport.model_validate_json(
        (reports_dir / "evaluation_results.json").read_text(encoding="utf-8")
    )
    dev_usage = report.splits["dev"].overall.token_usage
    assert dev_usage.total_input_tokens == 500
    assert dev_usage.total_output_tokens == 45
    assert dev_usage.total_tokens == 345
    assert dev_usage.cases_with_token_usage == 2
    assert dev_usage.cases_without_token_usage == 1
    assert report.splits["dev"].overall.cost_telemetry.status == "unavailable"
    assert report.splits["dev"].overall.cost_telemetry.estimated_cost_usd is None

    # Held-out remained isolated and reports None rather than fabricated zero tokens
    ho_usage = report.splits["held_out"].overall.token_usage
    assert ho_usage.total_input_tokens is None
    assert ho_usage.total_output_tokens is None
    assert ho_usage.total_tokens is None
    assert ho_usage.cases_with_token_usage == 0
    assert ho_usage.cases_without_token_usage == 1

    with (reports_dir / "evaluation_results.csv").open(
        "r", encoding="utf-8", newline=""
    ) as handle:
        csv_rows = {row["case_id"]: row for row in csv.DictReader(handle)}

    assert csv_rows["c_complete"]["usage_available"] == "True"
    assert csv_rows["c_complete"]["input_tokens"] == "300"
    assert csv_rows["c_complete"]["output_tokens"] == "45"
    assert csv_rows["c_complete"]["total_tokens"] == "345"
    assert csv_rows["c_complete"]["estimated_cost_usd"] == ""

    assert csv_rows["c_partial"]["usage_available"] == "True"
    assert csv_rows["c_partial"]["input_tokens"] == "200"
    assert csv_rows["c_partial"]["output_tokens"] == ""
    assert csv_rows["c_partial"]["total_tokens"] == ""

    assert csv_rows["c_missing"]["usage_available"] == "False"
    assert csv_rows["c_missing"]["input_tokens"] == ""
    assert csv_rows["c_ho"]["usage_available"] == "False"
    assert csv_rows["c_ho"]["total_tokens"] == ""


def test_evaluate_reports_zero_and_supplied_cost_telemetry_in_json_and_csv(tmp_path) -> None:
    from auditra.vision.gemini import GeminiVisionAnalyzer

    dataset_dir = tmp_path / "dataset_cost"
    reports_dir = tmp_path / "reports_cost"
    _create_jpeg(dataset_dir / "dev/s1/zero.jpg")
    _create_jpeg(dataset_dir / "dev/s1/paid.jpg")
    _create_jpeg(dataset_dir / "held_out/s2/zero_only.jpg")

    manifest = {
        "dataset_version": "b2-cost-telemetry-v1",
        "dataset_status": "incomplete",
        "present_image_count": 3,
        "images": [
            {
                "image_id": "img_d_zero",
                "filename": "dev/s1/zero.jpg",
                "scene_id": "s_dev_cost",
                "outlet_id": "o_dev_cost",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic cost test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_d_paid",
                "filename": "dev/s1/paid.jpg",
                "scene_id": "s_dev_cost",
                "outlet_id": "o_dev_cost",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "fail",
                "split": "dev",
                "provenance": "Synthetic cost test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
            {
                "image_id": "img_ho_zero_only",
                "filename": "held_out/s2/zero_only.jpg",
                "scene_id": "s_ho_cost",
                "outlet_id": "o_ho_cost",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "held_out",
                "provenance": "Synthetic cost test JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("pass", held_out_reconciled=True),
            },
        ],
        "test_cases": [
            {
                "case_id": "c_zero",
                "split": "dev",
                "scene_id": "s_dev_cost",
                "outlet_id": "o_dev_cost",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_d_zero"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "c_paid",
                "split": "dev",
                "scene_id": "s_dev_cost",
                "outlet_id": "o_dev_cost",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_d_paid"],
                "expected_outcome": "fail",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
            {
                "case_id": "c_ho_zero_only",
                "split": "held_out",
                "scene_id": "s_ho_cost",
                "outlet_id": "o_ho_cost",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Counter",
                "evidence_image_ids": ["img_ho_zero_only"],
                "expected_outcome": "pass",
                "annotation_status": "reconciled",
                "annotation": _b2_annotation("pass", held_out_reconciled=True),
            },
        ],
    }
    (dataset_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    sdk_responses = [
        SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clear.",
                    "evidence_ids": ["img_d_zero"],
                    "bounding_regions": [],
                }
            ),
            usage=SimpleNamespace(
                total_input_tokens=100,
                total_output_tokens=20,
                total_tokens=120,
                cost_usd=0.0,
            ),
        ),
        SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "fail",
                    "observation": "Box blocking.",
                    "evidence_ids": ["img_d_paid"],
                    "bounding_regions": [],
                }
            ),
            usage=SimpleNamespace(
                total_input_tokens=200,
                total_output_tokens=25,
                total_tokens=225,
                cost_usd=0.00125,
            ),
        ),
        SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clear held-out counter.",
                    "evidence_ids": ["img_ho_zero_only"],
                    "bounding_regions": [],
                }
            ),
            usage=SimpleNamespace(
                total_input_tokens=90,
                total_output_tokens=10,
                total_tokens=100,
                cost_usd=0.0,
            ),
        ),
    ]

    fake_client = SimpleNamespace(
        interactions=SimpleNamespace(create=lambda **_kw: sdk_responses.pop(0))
    )
    analyzer = GeminiVisionAnalyzer(
        settings=Settings(environment="test", gemini_api_key="dummy-key", gemini_model="gemini-4-hydrogen"),
        client=fake_client,
    )
    service = VisionAnalysisService(
        settings=Settings(environment="test", gemini_api_key="dummy-key"),
        analyzer=analyzer,
    )

    exit_code = evaluate_main(
        ["--dataset-dir", str(dataset_dir), "--split", "all", "--output-dir", str(reports_dir)],
        service=service,
    )
    assert exit_code == 0

    report = Batch2EvaluationReport.model_validate_json(
        (reports_dir / "evaluation_results.json").read_text(encoding="utf-8")
    )
    dev_summary = report.splits["dev"].overall
    assert dev_summary.token_usage.total_tokens == 345
    assert dev_summary.cost_telemetry.status == "available"
    assert dev_summary.cost_telemetry.estimated_cost_usd == pytest.approx(0.00125)

    ho_summary = report.splits["held_out"].overall
    assert ho_summary.cost_telemetry.status == "available"
    assert ho_summary.cost_telemetry.estimated_cost_usd == pytest.approx(0.0)

    with (reports_dir / "evaluation_results.csv").open("r", encoding="utf-8", newline="") as handle:
        csv_rows = {row["case_id"]: row for row in csv.DictReader(handle)}

    assert csv_rows["c_zero"]["estimated_cost_usd"] == "0.0"
    assert csv_rows["c_paid"]["estimated_cost_usd"] == "0.00125"
    assert csv_rows["c_ho_zero_only"]["estimated_cost_usd"] == "0.0"
    assert csv_rows["c_zero"]["total_tokens"] == "120"
    assert csv_rows["c_paid"]["total_tokens"] == "225"


def test_batch2_precision_recall_f1_zero_denominators_and_multicase_isolation(
    tmp_path: Path,
) -> None:
    from auditra.vision.evaluate import Batch2CaseResult, _compute_batch2_metrics

    def _res(
        cid: str,
        *,
        expected: ProposedOutcome,
        actual: ProposedOutcome | None,
        status: str = "completed",
        cat: str | None = None,
        err: str | None = None,
        rule_id: str = "rule_counter_unobstructed",
    ) -> Batch2CaseResult:
        if cat is None:
            cat = "correct_prediction" if actual == expected else "incorrect_prediction"
        return Batch2CaseResult(
            case_id=cid,
            split="dev",
            scene_id="s1",
            outlet_id="o1",
            rule_id=rule_id,
            evidence_image_ids=["img_1"],
            expected_outcome=expected,
            processing_status=status,
            actual_outcome=actual,
            result_category=cat,  # type: ignore[arg-type]
            outcome_match=(actual == expected) if status == "completed" else None,
            error_code=err,
            observation="obs",
            annotation_status="annotated_single",
        )

    # TP=2 (fail->fail), TN=1 (pass->pass), FP=1 (pass->fail), FN=1 (fail->pass),
    # insufficient=1, needs_review=1, provider_error=1, schema_error=1
    mixed = [
        _res("c1", expected=ProposedOutcome.FAIL, actual=ProposedOutcome.FAIL),
        _res("c2", expected=ProposedOutcome.FAIL, actual=ProposedOutcome.FAIL),
        _res("c3", expected=ProposedOutcome.PASS, actual=ProposedOutcome.PASS),
        _res("c4", expected=ProposedOutcome.PASS, actual=ProposedOutcome.FAIL),
        _res("c5", expected=ProposedOutcome.FAIL, actual=ProposedOutcome.PASS),
        _res("c6", expected=ProposedOutcome.INSUFFICIENT_EVIDENCE, actual=ProposedOutcome.INSUFFICIENT_EVIDENCE),
        _res("c7", expected=ProposedOutcome.PASS, actual=ProposedOutcome.NEEDS_REVIEW),
        _res(
            "c8",
            expected=ProposedOutcome.PASS,
            actual=None,
            status="provider_unavailable",
            cat="provider_error",
            err="rate_limited",
        ),
        _res(
            "c9",
            expected=ProposedOutcome.FAIL,
            actual=None,
            status="failed",
            cat="processing_error",
            err="malformed_json",
        ),
    ]
    summary = _compute_batch2_metrics(mixed)
    assert summary.total_cases == 9
    assert summary.completed_cases == 7
    assert summary.correct_predictions == 4
    assert summary.true_positives == 2
    assert summary.true_negatives == 1
    assert summary.false_positives == 1
    assert summary.false_negatives == 1
    assert summary.binary_completed_cases == 5
    # precision = 2 / (2 + 1) = 0.6667, recall = 2 / (2 + 1) = 0.6667, f1 = 0.6667
    assert summary.precision == pytest.approx(0.6667)
    assert summary.recall == pytest.approx(0.6667)
    assert summary.f1_score == pytest.approx(0.6667)
    assert summary.insufficient_evidence_rate == pytest.approx(round(1 / 7, 4))
    assert summary.needs_review_rate == pytest.approx(round(1 / 7, 4))
    assert summary.provider_failure_count == 1
    assert summary.provider_failure_rate == pytest.approx(round(1 / 9, 4))
    # schema_checked includes 7 predictions + 1 malformed_json = 8
    assert summary.schema_validation_success_rate == pytest.approx(round(7 / 8, 4))

    # Zero-denominator precision & recall case (only insufficient_evidence & pass->pass)
    zero_den = _compute_batch2_metrics(
        [
            _res("z1", expected=ProposedOutcome.PASS, actual=ProposedOutcome.PASS),
            _res("z2", expected=ProposedOutcome.INSUFFICIENT_EVIDENCE, actual=ProposedOutcome.INSUFFICIENT_EVIDENCE),
        ]
    )
    assert zero_den.precision is None
    assert zero_den.recall is None
    assert zero_den.f1_score is None
    assert "undefined" in (zero_den.binary_metrics_note or "")

    # Empty list produces null rates and zero counts
    empty_sum = _compute_batch2_metrics([])
    assert empty_sum.total_cases == 0
    assert empty_sum.exact_match_accuracy is None
    assert empty_sum.precision is None
    assert empty_sum.recall is None
    assert empty_sum.f1_score is None
    assert empty_sum.cost_telemetry.status == "unavailable"

    # Full CLI evaluation with 1 image shared across 2 rules + 1 multi-image case (offline mocked)
    ds = tmp_path / "multi_case_ds"
    rep = tmp_path / "multi_case_rep"
    _create_jpeg(ds / "dev/s1/shared.jpg")
    _create_jpeg(ds / "dev/s1/extra.jpg")
    manifest_payload = {
        "dataset_version": "b2-multi-test",
        "dataset_status": "complete",
        "present_image_count": 2,
        "images": [
            {
                "image_id": "img_shared",
                "filename": "dev/s1/shared.jpg",
                "scene_id": "s1",
                "outlet_id": "o1",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "Synthetic JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_extra",
                "filename": "dev/s1/extra.jpg",
                "scene_id": "s1",
                "outlet_id": "o1",
                "rule_id": "rule_inspection_area_clean",
                "expected_outcome": "fail",
                "split": "dev",
                "provenance": "Synthetic JPEG.",
                "license": "internal-test",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
        ],
        "test_cases": [
            {
                "case_id": "case_counter",
                "split": "dev",
                "scene_id": "s1",
                "outlet_id": "o1",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Full counter",
                "evidence_image_ids": ["img_shared"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "case_multi_ev_clean",
                "split": "dev",
                "scene_id": "s1",
                "outlet_id": "o1",
                "rule_id": "rule_inspection_area_clean",
                "rule_category": "store_hygiene",
                "rule_criterion": "Floor clean",
                "required_view": "Wide floor",
                "evidence_image_ids": ["img_shared", "img_extra"],
                "expected_outcome": "fail",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("fail"),
            },
        ],
    }
    (ds / "manifest.json").write_text(json.dumps(manifest_payload), encoding="utf-8")

    fake_outcomes = {"rule_counter_unobstructed": "pass", "rule_inspection_area_clean": "fail"}

    class _MockMultiRuleAnalyzer:
        def analyze_multirule(self, job, *, quality_warnings=()):
            from auditra.vision.contracts import AnalysisJobResult, ProposedFindingV2

            out = ProposedOutcome(fake_outcomes[job.rule_id])
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id=f"fnd_{job.job_id}",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[ev.evidence_id for ev in job.evidence_items],
                    processing_status="completed",
                    proposed_outcome=out,
                    observation=f"Checked {len(job.evidence_items)} evidence image(s).",
                    quality_warnings=list(quality_warnings),
                    model_name="mock-offline",
                    prompt_version=job.prompt_version,
                ),
                error_code=None,
                retryable=False,
                latency_ms=15,
            )

    code = evaluate_main(
        ["--dataset-dir", str(ds), "--split", "dev", "--output-dir", str(rep)],
        service=VisionAnalysisService(
            settings=Settings(environment="test"),
            analyzer=_MockMultiRuleAnalyzer(),
        ),
    )
    assert code == 0
    ev_report = Batch2EvaluationReport.model_validate_json(
        (rep / "evaluation_results.json").read_text(encoding="utf-8")
    )
    dev_overall = ev_report.splits["dev"].overall
    assert dev_overall.total_cases == 2
    assert dev_overall.exact_match_accuracy == 1.0
    assert dev_overall.precision == 1.0
    assert dev_overall.recall == 1.0
    assert dev_overall.f1_score == 1.0
    assert len(ev_report.splits["dev"].results[1].evidence_image_ids) == 2


def test_batch2_throttling_checkpoint_resume_freeze_and_unpaid_tier_gate(tmp_path: Path) -> None:
    ds = tmp_path / "ds_ckpt"
    _create_jpeg(ds / "dev/s1/a.jpg")
    _create_jpeg(ds / "held_out/s2/b.jpg")
    manifest_payload = {
        "dataset_version": "b2-ckpt-v1",
        "dataset_status": "complete",
        "review_methodology": "single_reviewer",
        "designated_reviewer_id": "reviewer_uchit",
        "present_image_count": 2,
        "unpaid_service_permitted": False,
        "images": [
            {
                "image_id": "img_dev_1",
                "filename": "dev/s1/a.jpg",
                "scene_id": "s1",
                "outlet_id": "o1",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "pass",
                "split": "dev",
                "provenance": "synthetic",
                "license": "synthetic",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "image_id": "img_ho_1",
                "filename": "held_out/s2/b.jpg",
                "scene_id": "s2",
                "outlet_id": "o2",
                "rule_id": "rule_counter_unobstructed",
                "expected_outcome": "fail",
                "split": "held_out",
                "provenance": "synthetic",
                "license": "synthetic",
                "image_type": "synthetic",
                "annotation_status": "annotated_single",
                "annotation": {
                    **_b2_annotation("fail"),
                    "annotator_1": {
                        "annotator_id": "reviewer_uchit",
                        "label": "fail",
                        "status": "submitted",
                    },
                    "agreement": "not_applicable_single_reviewer",
                },
            },
        ],
        "test_cases": [
            {
                "case_id": "case_dev_1",
                "split": "dev",
                "scene_id": "s1",
                "outlet_id": "o1",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Full counter",
                "evidence_image_ids": ["img_dev_1"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "case_dev_2",
                "split": "dev",
                "scene_id": "s1",
                "outlet_id": "o1",
                "rule_id": "rule_inspection_area_clean",
                "rule_category": "store_hygiene",
                "rule_criterion": "Area clean",
                "required_view": "Floor view",
                "evidence_image_ids": ["img_dev_1"],
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _b2_annotation("pass"),
            },
            {
                "case_id": "case_ho_1",
                "split": "held_out",
                "scene_id": "s2",
                "outlet_id": "o2",
                "rule_id": "rule_counter_unobstructed",
                "rule_category": "store_operations",
                "rule_criterion": "Counter clear",
                "required_view": "Full counter",
                "evidence_image_ids": ["img_ho_1"],
                "expected_outcome": "fail",
                "annotation_status": "annotated_single",
                "annotation": {
                    **_b2_annotation("fail"),
                    "annotator_1": {
                        "annotator_id": "reviewer_uchit",
                        "label": "fail",
                        "status": "submitted",
                    },
                    "agreement": "not_applicable_single_reviewer",
                },
            },
        ],
    }
    (ds / "manifest.json").write_text(json.dumps(manifest_payload), encoding="utf-8")

    # Unpaid-tier permission gate blocks live run unless unpaid_service_permitted=True
    with pytest.raises(ValueError, match="Unpaid Google Gemini API service processing is not confirmed"):
        run_batch2_evaluation(
            dataset_dir=ds,
            split="dev",
            analyzer=object(),
            settings=Settings(environment="test"),
            require_unpaid_tier_permission=True,
        )

    calls: list[str] = []
    sleeps: list[float] = []
    quota_fail_second = {"active": True}

    class _QuotaThenRecoverAnalyzer:
        def analyze_multirule(self, job, *, quality_warnings=()):
            from auditra.vision.contracts import AnalysisJobResult, ProposedFindingV2

            cid = job.job_id.removeprefix("eval_job_")
            calls.append(cid)
            if cid == "case_dev_2" and quota_fail_second["active"]:
                return AnalysisJobResult(
                    finding=ProposedFindingV2(
                        finding_id=f"fnd_{cid}",
                        job_id=job.job_id,
                        audit_id=job.audit_id,
                        rule_id=job.rule_id,
                        submission_id=job.submission_id,
                        submission_version=job.submission_version,
                        evidence_ids=[ev.evidence_id for ev in job.evidence_items],
                        processing_status="provider_unavailable",
                        proposed_outcome=None,
                        observation="Free tier daily RPD limit reached.",
                        model_name=job.model_name or "gemini-3.5-flash-lite",
                        prompt_version=job.prompt_version,
                    ),
                    error_code="quota_exhausted",
                    retryable=False,
                    latency_ms=10,
                )
            expected = "fail" if cid == "case_ho_1" else "pass"
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id=f"fnd_{cid}",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[ev.evidence_id for ev in job.evidence_items],
                    processing_status="completed",
                    proposed_outcome=ProposedOutcome(expected),
                    observation="Measured clean finding.",
                    model_name=job.model_name or "gemini-3.5-flash-lite",
                    prompt_version=job.prompt_version,
                ),
                error_code=None,
                retryable=False,
                latency_ms=10,
            )

    ckpt = ds / "ckpt_dev.json"
    freeze = ds / "frozen.json"
    rep1 = run_batch2_evaluation(
        dataset_dir=ds,
        split="dev",
        analyzer=_QuotaThenRecoverAnalyzer(),
        settings=Settings(environment="test"),
        model_name="gemini-3.5-flash-lite",
        checkpoint_path=ckpt,
        resume=True,
        rpm_limit=12,
        freeze_config_path=freeze,
        sleep_fn=sleeps.append,
    )
    assert rep1.quota_exhausted_stopped is True
    assert rep1.resumed_from_checkpoint_cases == 0
    assert rep1.newly_evaluated_cases == 2
    assert rep1.freeze_config_verified is True
    assert sleeps == [5.0]  # 60s / 12 RPM between request 1 and request 2

    # Resume after quota reset: case_dev_1 is skipped (zero duplicate call!), only case_dev_2 executes!
    calls.clear()
    sleeps.clear()
    quota_fail_second["active"] = False
    rep2 = run_batch2_evaluation(
        dataset_dir=ds,
        split="dev",
        analyzer=_QuotaThenRecoverAnalyzer(),
        settings=Settings(environment="test"),
        model_name="gemini-3.5-flash-lite",
        checkpoint_path=ckpt,
        resume=True,
        rpm_limit=12,
        freeze_config_path=freeze,
        sleep_fn=sleeps.append,
    )
    assert rep2.quota_exhausted_stopped is False
    assert rep2.resumed_from_checkpoint_cases == 1
    assert rep2.newly_evaluated_cases == 1
    assert calls == ["case_dev_2"]

    # Held-out refuses a mismatched model against frozen config
    with pytest.raises(ValueError, match="Frozen config mismatch on 'model_name'"):
        run_batch2_evaluation(
            dataset_dir=ds,
            split="held_out",
            analyzer=_QuotaThenRecoverAnalyzer(),
            settings=Settings(environment="test"),
            model_name="gemini-2.5-flash",
            freeze_config_path=freeze,
        )

    # Held-out runs cleanly with identical frozen model/prompt
    calls.clear()
    rep_ho = run_batch2_evaluation(
        dataset_dir=ds,
        split="held_out",
        analyzer=_QuotaThenRecoverAnalyzer(),
        settings=Settings(environment="test"),
        model_name="gemini-3.5-flash-lite",
        freeze_config_path=freeze,
    )
    assert rep_ho.freeze_config_verified is True
    assert rep_ho.splits["held_out"].overall.exact_match_accuracy == 1.0
    assert calls == ["case_ho_1"]
