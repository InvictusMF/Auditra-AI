"""Regression tests for the Batch 2 pilot dataset intake and validation workflow."""

from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from auditra.config import Settings
from auditra.vision.evaluate import (
    DEFAULT_BATCH2_DATASET_DIR,
    DEFAULT_BATCH2_MANIFEST_PATH,
    main as evaluate_main,
)
from auditra.vision.intake import (
    DEFAULT_INTAKE_REPORT_FILENAME,
    validate_batch2_intake,
)


def _write_jpeg(path: Path, *, seed_offset: int = 0) -> tuple[bytes, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (720, 540), (145, 145, 145))
    draw = ImageDraw.Draw(img)
    for x in range(20 + seed_offset, 700, 36):
        draw.rectangle([x, 40, x + 14, 500], fill=(30 + (seed_offset % 40), 35, 45))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    raw = buf.getvalue()
    path.write_bytes(raw)
    return raw, hashlib.sha256(raw).hexdigest()


def _base_manifest(
    *,
    slots: list[dict] | None = None,
    images: list[dict] | None = None,
    refs: list[dict] | None = None,
    cases: list[dict] | None = None,
) -> dict:
    return {
        "dataset_version": "b2-intake-test",
        "dataset_status": "incomplete",
        "target_image_count_min": 60,
        "target_image_count_max": 100,
        "present_image_count": len(images or []),
        "canonical_rules": ["rule_counter_unobstructed", "rule_reference_display_match"],
        "planned_acquisitions": slots or [],
        "images": images or [],
        "reference_images": refs or [],
        "test_cases": cases or [],
        "missing_assets": [],
    }


def _dev_annotation(outcome: str = "pass") -> dict:
    return {
        "expected_outcome": outcome,
        "supporting_evidence": "Counter surface and approach lane visibly verified.",
        "known_visual_limitations": "Side aisle outside frame boundaries.",
        "annotation_source": "internal_dev_reviewer",
    }


def _slot_dict(
    acq_id: str,
    *,
    rule_id: str = "rule_counter_unobstructed",
    split: str = "dev",
    scene_id: str = "scene_dev_01",
    outlet_id: str = "outlet_dev_01",
    collection_status: str = "collected",
    collected_image_id: str | None = "img_1",
) -> dict:
    return {
        "acquisition_id": acq_id,
        "rule_id": rule_id,
        "split": split,
        "target_scene_id": scene_id,
        "target_outlet_id": outlet_id,
        "required_scenario": "Compliant counter capture",
        "required_view": "Full counter and customer approach",
        "reference_image_required": rule_id == "rule_reference_display_match",
        "collection_status": collection_status,
        "collected_image_id": collected_image_id,
    }


def _image_dict(
    image_id: str = "img_1",
    *,
    acquisition_id: str | None = "acq_dev_01",
    filename: str = "dev/s1/photo.jpg",
    split: str = "dev",
    rule_id: str = "rule_counter_unobstructed",
    scene_id: str = "scene_dev_01",
    outlet_id: str = "outlet_dev_01",
    image_type: str = "real",
    provenance: str = "Staged dealership capture with anonymized bay signage.",
    license_val: str = "dealership-release-2026",
    permission_reference: str | None = "perm_form_001",
    permission_granted: bool | None = True,
    annotation_status: str = "annotated_single",
    annotation: dict | None = None,
    expected_outcome: str = "pass",
    sha256_hex: str | None = None,
    related_image_ids: list[str] | None = None,
    reference_image_id: str | None = None,
    is_duplicate_submission: bool = False,
) -> dict:
    return {
        "image_id": image_id,
        "acquisition_id": acquisition_id,
        "filename": filename,
        "scene_id": scene_id,
        "outlet_id": outlet_id,
        "rule_id": rule_id,
        "expected_outcome": expected_outcome,
        "split": split,
        "provenance": provenance,
        "license": license_val,
        "image_type": image_type,
        "permission_reference": permission_reference,
        "permission_granted": permission_granted,
        "sha256_hex": sha256_hex,
        "related_image_ids": related_image_ids or [],
        "reference_image_id": reference_image_id,
        "is_duplicate_submission": is_duplicate_submission,
        "annotation_status": annotation_status,
        "annotation": annotation if annotation is not None else _dev_annotation(expected_outcome),
    }


def test_intake_valid_collected_image_computes_hash_and_dimensions(tmp_path: Path) -> None:
    _, sha = _write_jpeg(tmp_path / "dev/s1/photo.jpg", seed_offset=1)
    manifest = _base_manifest(
        slots=[_slot_dict("acq_dev_01")],
        images=[_image_dict(sha256_hex=sha)],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(
        dataset_dir=tmp_path,
        settings=Settings(environment="test"),
    )
    assert report.integrity_passed is True
    assert report.planned_image_count == 1
    assert report.actual_collected_image_count == 1
    assert report.collected_from_planned_count == 1
    assert report.remaining_needed_count == 0
    rec = report.image_records[0]
    assert rec.sha256_hex == sha
    assert rec.width == 720
    assert rec.height == 540
    assert rec.media_type == "image/jpeg"
    assert rec.lifecycle_stage == "evaluation_ready"


def test_intake_detects_missing_image_and_never_counts_needed_slot_as_collected(tmp_path: Path) -> None:
    manifest = _base_manifest(
        slots=[
            _slot_dict("acq_dev_01", collection_status="collected", collected_image_id="img_missing"),
            _slot_dict("acq_dev_02", collection_status="needed", collected_image_id=None),
        ],
        images=[_image_dict("img_missing", filename="dev/s1/does_not_exist.jpg")],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert report.planned_image_count == 2
    assert report.actual_collected_image_count == 0
    assert report.remaining_needed_count == 2
    assert "img_missing" in report.invalid_or_unreadable_images
    assert any(i.category == "missing_image" for i in report.issues)
    assert report.image_records[0].lifecycle_stage == "needed"


def test_intake_detects_corrupt_image(tmp_path: Path) -> None:
    bad_path = tmp_path / "dev/s1/corrupt.jpg"
    bad_path.parent.mkdir(parents=True, exist_ok=True)
    bad_path.write_bytes(b"not-a-valid-jpeg-payload")

    manifest = _base_manifest(
        slots=[_slot_dict("acq_dev_01")],
        images=[_image_dict(filename="dev/s1/corrupt.jpg")],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert "img_1" in report.invalid_or_unreadable_images
    assert any(i.category == "corrupt_image" for i in report.issues)


def test_intake_detects_missing_provenance(tmp_path: Path) -> None:
    _write_jpeg(tmp_path / "dev/s1/photo.jpg", seed_offset=2)
    manifest = _base_manifest(
        slots=[_slot_dict("acq_dev_01")],
        images=[_image_dict(provenance="   ")],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert "img_1" in report.missing_provenance_or_permission
    assert any(i.category == "missing_provenance" for i in report.issues)
    assert report.image_records[0].lifecycle_stage != "evaluation_ready"


def test_intake_detects_missing_license_or_permission(tmp_path: Path) -> None:
    _write_jpeg(tmp_path / "dev/s1/a.jpg", seed_offset=3)
    _write_jpeg(tmp_path / "dev/s2/b.jpg", seed_offset=4)
    manifest = _base_manifest(
        slots=[
            _slot_dict("acq_1", collected_image_id="img_no_lic"),
            _slot_dict("acq_2", scene_id="scene_dev_02", outlet_id="outlet_dev_02", collected_image_id="img_no_perm"),
        ],
        images=[
            _image_dict("img_no_lic", acquisition_id="acq_1", filename="dev/s1/a.jpg", license_val=""),
            _image_dict(
                "img_no_perm",
                acquisition_id="acq_2",
                filename="dev/s2/b.jpg",
                scene_id="scene_dev_02",
                outlet_id="outlet_dev_02",
                permission_reference=None,
                permission_granted=None,
            ),
        ],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert "img_no_lic" in report.missing_provenance_or_permission
    assert "img_no_perm" in report.missing_provenance_or_permission
    assert sum(1 for i in report.issues if i.category == "missing_license_or_permission") >= 2


def test_intake_detects_duplicate_image_hash_and_excludes_from_independent_count(tmp_path: Path) -> None:
    raw, sha = _write_jpeg(tmp_path / "dev/s1/orig.jpg", seed_offset=5)
    dup_path = tmp_path / "dev/s1/dup_copy.jpg"
    dup_path.write_bytes(raw)

    manifest = _base_manifest(
        slots=[
            _slot_dict("acq_1", collected_image_id="img_orig"),
            _slot_dict("acq_2", collected_image_id="img_dup"),
        ],
        images=[
            _image_dict("img_orig", acquisition_id="acq_1", filename="dev/s1/orig.jpg", sha256_hex=sha),
            _image_dict("img_dup", acquisition_id="acq_2", filename="dev/s1/dup_copy.jpg", sha256_hex=sha),
        ],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert report.actual_collected_image_count == 2
    assert report.independent_collected_image_count == 1
    assert len(report.duplicate_hashes) == 1
    assert set(report.duplicate_hashes[0].image_ids) == {"img_orig", "img_dup"}
    assert any(i.category == "duplicate_hash" for i in report.issues)


def test_intake_detects_scene_and_outlet_split_leakage(tmp_path: Path) -> None:
    _write_jpeg(tmp_path / "dev/s1/a.jpg", seed_offset=6)
    _write_jpeg(tmp_path / "held_out/s1/b.jpg", seed_offset=7)

    ho_ann = {
        "expected_outcome": "fail",
        "supporting_evidence": "Visible clutter.",
        "known_visual_limitations": "None.",
        "annotation_source": "dual_review",
        "annotator_1": {"annotator_id": "rev_a", "label": "fail", "status": "submitted"},
        "annotator_2": {"annotator_id": "rev_b", "label": "fail", "status": "submitted"},
        "agreement": "agree",
        "reconciliation_decision": "fail",
        "reconciliation_rationale": "Both reviewers agree obstruction is present.",
    }
    manifest = _base_manifest(
        images=[
            _image_dict("img_d", acquisition_id=None, filename="dev/s1/a.jpg", split="dev", scene_id="shared_scene", outlet_id="shared_outlet"),
            _image_dict(
                "img_h",
                acquisition_id=None,
                filename="held_out/s1/b.jpg",
                split="held_out",
                scene_id="shared_scene",
                outlet_id="shared_outlet",
                expected_outcome="fail",
                annotation_status="reconciled",
                annotation=ho_ann,
                related_image_ids=["img_d"],
            ),
        ]
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert report.scene_split_violations == ["shared_scene"]
    assert report.outlet_split_violations == ["shared_outlet"]
    assert "img_h" in report.related_split_violations


def test_intake_detects_missing_approved_reference_image(tmp_path: Path) -> None:
    _write_jpeg(tmp_path / "dev/r1/evidence.jpg", seed_offset=8)
    manifest = _base_manifest(
        images=[
            _image_dict(
                "img_ref_ev",
                acquisition_id=None,
                filename="dev/r1/evidence.jpg",
                rule_id="rule_reference_display_match",
                reference_image_id=None,
            )
        ],
        cases=[
            {
                "case_id": "case_ref_missing",
                "split": "dev",
                "scene_id": "scene_dev_01",
                "outlet_id": "outlet_dev_01",
                "rule_id": "rule_reference_display_match",
                "rule_category": "visual_merchandising",
                "rule_criterion": "Display must match approved planogram reference.",
                "required_view": "Front display matching reference angle.",
                "evidence_image_ids": ["img_ref_ev"],
                "reference_image_id": None,
                "reference_image_required": True,
                "expected_outcome": "pass",
                "annotation_status": "annotated_single",
                "annotation": _dev_annotation("pass"),
            }
        ],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert "case_ref_missing" in report.missing_reference_baselines
    assert any(i.category == "missing_reference_baseline" for i in report.issues)


def test_intake_detects_missing_first_and_second_annotators_on_held_out(tmp_path: Path) -> None:
    _write_jpeg(tmp_path / "held_out/s1/a.jpg", seed_offset=9)
    _write_jpeg(tmp_path / "held_out/s2/b.jpg", seed_offset=10)

    ann_no_first = {
        "expected_outcome": "pass",
        "supporting_evidence": "Clean bay.",
        "known_visual_limitations": "None.",
        "annotation_source": "dual_review",
        "annotator_1": {"annotator_id": None, "label": None, "status": "pending"},
        "annotator_2": {"annotator_id": "rev_b", "label": "pass", "status": "submitted"},
        "agreement": "pending",
        "reconciliation_decision": None,
        "reconciliation_rationale": None,
    }
    ann_no_second = {
        "expected_outcome": "pass",
        "supporting_evidence": "Clean bay.",
        "known_visual_limitations": "None.",
        "annotation_source": "dual_review",
        "annotator_1": {"annotator_id": "rev_a", "label": "pass", "status": "submitted"},
        "annotator_2": {"annotator_id": None, "label": None, "status": "pending"},
        "agreement": "pending",
        "reconciliation_decision": None,
        "reconciliation_rationale": None,
    }
    manifest = _base_manifest(
        images=[
            _image_dict(
                "img_ho_1",
                acquisition_id=None,
                filename="held_out/s1/a.jpg",
                split="held_out",
                scene_id="scene_ho_1",
                outlet_id="outlet_ho_1",
                annotation_status="pending",
                annotation=ann_no_first,
            ),
            _image_dict(
                "img_ho_2",
                acquisition_id=None,
                filename="held_out/s2/b.jpg",
                split="held_out",
                scene_id="scene_ho_2",
                outlet_id="outlet_ho_2",
                annotation_status="pending",
                annotation=ann_no_second,
            ),
        ]
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    categories = {(i.entity_id, i.category) for i in report.issues}
    assert ("img_ho_1", "missing_first_annotator") in categories
    assert ("img_ho_2", "missing_second_annotator") in categories


def test_intake_detects_unreconciled_disagreement(tmp_path: Path) -> None:
    _write_jpeg(tmp_path / "held_out/s1/disagree.jpg", seed_offset=11)
    disagree_ann = {
        "expected_outcome": "fail",
        "supporting_evidence": "Borderline standee corner near aisle edge.",
        "known_visual_limitations": "Slight perspective foreshortening.",
        "annotation_source": "dual_review",
        "annotator_1": {"annotator_id": "rev_a", "label": "pass", "status": "submitted"},
        "annotator_2": {"annotator_id": "rev_b", "label": "fail", "status": "submitted"},
        "agreement": "disagree",
        "reconciliation_decision": None,
        "reconciliation_rationale": None,
    }
    manifest = _base_manifest(
        images=[
            _image_dict(
                "img_disagree",
                acquisition_id=None,
                filename="held_out/s1/disagree.jpg",
                split="held_out",
                scene_id="scene_ho_1",
                outlet_id="outlet_ho_1",
                expected_outcome="fail",
                annotation_status="pending",
                annotation=disagree_ann,
            )
        ]
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    report = validate_batch2_intake(dataset_dir=tmp_path, settings=Settings(environment="test"))
    assert report.integrity_passed is False
    assert "img_disagree" in report.unreconciled_disagreements
    assert any(i.category == "unreconciled_disagreement" for i in report.issues)


def test_intake_validates_fully_ready_dev_and_reconciled_held_out_reference_case(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, ref_sha = _write_jpeg(tmp_path / "held_out/r1/ref_baseline.jpg", seed_offset=12)
    _, ev_sha = _write_jpeg(tmp_path / "held_out/r1/store_display.jpg", seed_offset=13)

    reconciled_disagree_preserved = {
        "expected_outcome": "fail",
        "supporting_evidence": "Lower header topper does not match approved reference layout.",
        "known_visual_limitations": "Overhead reflections on glass.",
        "annotation_source": "dual_review_v1",
        "annotator_1": {"annotator_id": "rev_a", "label": "needs_review", "status": "submitted"},
        "annotator_2": {"annotator_id": "rev_b", "label": "fail", "status": "submitted"},
        "agreement": "disagree",
        "reconciliation_decision": "fail",
        "reconciliation_rationale": "Lead auditor verified header mismatch against ref_ho_01.",
    }
    manifest = _base_manifest(
        slots=[
            _slot_dict(
                "acq_ho_ref_01",
                rule_id="rule_reference_display_match",
                split="held_out",
                scene_id="scene_ho_r1",
                outlet_id="outlet_ho_r1",
                collection_status="collected",
                collected_image_id="img_ho_ref_01",
            )
        ],
        refs=[
            {
                "reference_image_id": "ref_ho_01",
                "filename": "held_out/r1/ref_baseline.jpg",
                "scene_id": "scene_ho_r1",
                "outlet_id": "outlet_ho_r1",
                "split": "held_out",
                "provenance": "Approved brand campaign reference display board.",
                "license": "dealership-release-2026",
                "image_type": "staged",
                "permission_reference": "perm_ref_001",
                "permission_granted": True,
                "sha256_hex": ref_sha,
            }
        ],
        images=[
            _image_dict(
                "img_ho_ref_01",
                acquisition_id="acq_ho_ref_01",
                filename="held_out/r1/store_display.jpg",
                split="held_out",
                rule_id="rule_reference_display_match",
                scene_id="scene_ho_r1",
                outlet_id="outlet_ho_r1",
                expected_outcome="fail",
                annotation_status="reconciled",
                annotation=reconciled_disagree_preserved,
                sha256_hex=ev_sha,
                reference_image_id="ref_ho_01",
            )
        ],
        cases=[
            {
                "case_id": "case_ho_ref_01",
                "split": "held_out",
                "scene_id": "scene_ho_r1",
                "outlet_id": "outlet_ho_r1",
                "rule_id": "rule_reference_display_match",
                "rule_category": "visual_merchandising",
                "rule_criterion": "Display must match approved planogram reference.",
                "required_view": "Front display view matching reference angle.",
                "evidence_image_ids": ["img_ho_ref_01"],
                "reference_image_id": "ref_ho_01",
                "reference_image_required": True,
                "expected_outcome": "fail",
                "annotation_status": "reconciled",
                "annotation": reconciled_disagree_preserved,
            }
        ],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    exit_code = evaluate_main(
        ["--dataset-dir", str(tmp_path), "--validate-intake", "--require-complete"]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Evaluation-ready cases: 1/1" in captured.out
    written_report = json.loads(
        (tmp_path / "reports" / DEFAULT_INTAKE_REPORT_FILENAME).read_text(encoding="utf-8")
    )
    assert written_report["evaluation_ready_cases"] == ["case_ho_ref_01"]
    assert written_report["image_records"][0]["lifecycle_stage"] == "evaluation_ready"
    # Verify original conflicting annotations remained preserved, not overwritten
    assert manifest["images"][0]["annotation"]["annotator_1"]["label"] == "needs_review"


def test_committed_batch2_pilot_repository_intake_report_reflects_75_needed_slots() -> None:
    report = validate_batch2_intake(
        dataset_dir=DEFAULT_BATCH2_DATASET_DIR,
        manifest_path=DEFAULT_BATCH2_MANIFEST_PATH,
    )
    assert report.integrity_passed is True
    assert report.planned_image_count == 75
    assert report.existing_synthetic_seed_count == 6
    assert report.actual_collected_image_count == 6
    assert report.collected_from_planned_count == 0
    assert report.remaining_needed_count == 75
    assert report.evaluation_ready_case_count == 7

    by_rule_split = {(g.rule_id, g.split): g for g in report.missing_assets_by_rule_split}
    assert by_rule_split[("rule_counter_unobstructed", "dev")].needed_count == 8
    assert by_rule_split[("rule_counter_unobstructed", "held_out")].needed_count == 8
    assert by_rule_split[("rule_promo_signage_visible", "dev")].needed_count == 6
    assert by_rule_split[("rule_promo_signage_visible", "held_out")].needed_count == 6
    assert by_rule_split[("rule_product_display_organized", "dev")].needed_count == 6
    assert by_rule_split[("rule_product_display_organized", "held_out")].needed_count == 6
    assert by_rule_split[("rule_promotional_material_present", "dev")].needed_count == 6
    assert by_rule_split[("rule_promotional_material_present", "held_out")].needed_count == 6
    assert by_rule_split[("rule_inspection_area_clean", "dev")].needed_count == 5
    assert by_rule_split[("rule_inspection_area_clean", "held_out")].needed_count == 6
    assert by_rule_split[("rule_reference_display_match", "dev")].needed_count == 6
    assert by_rule_split[("rule_reference_display_match", "held_out")].needed_count == 6
