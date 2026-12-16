"""Synthetic tests for reusable private dealership archive intake and blinded reconciliation."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
import zipfile

from PIL import Image, ImageDraw
import pytest

from auditra.vision.mahindra_intake import (
    DEFAULT_PILOT_MANIFEST_PATH,
    reconcile_blinded_annotations,
    run_mahindra_intake,
)


def _jpeg_bytes(color: tuple[int, int, int], *, width: int = 800, height: int = 1200, stripe: bool = False) -> bytes:
    img = Image.new("RGB", (width, height), color)
    if stripe:
        draw = ImageDraw.Draw(img)
        draw.rectangle([100, 100, width - 100, height - 100], fill=(250, 250, 250))
        draw.line([0, 0, width, height], fill=(20, 20, 20), width=12)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _build_synthetic_dealership_zip(
    zip_path: Path,
    *,
    include_traversal: bool = False,
    missing_member: bool = False,
) -> Path:
    rows = [
        {
            "dealership_code": "DL01",
            "dealership_name": "Secret Outlet One",
            "category": "signage",
            "file": "images/img_1.jpg",
            "captured_at": "2026-12-16T05:00:00Z",
            "lat": "19.0760",
            "lon": "72.8777",
            "lighting": "",
            "note": "Private plate DL-01-AB-1234",
            "label": "good",
            "gemini_label": json.dumps({"status": "compliant", "reason": "Clear sign"}),
        },
        {
            "dealership_code": "DL01",
            "dealership_name": "Secret Outlet One",
            "category": "delivery_vehicle",
            "file": "images/img_2.jpg",
            "captured_at": "2026-12-16T05:01:00Z",
            "lat": "19.0761",
            "lon": "72.8778",
            "lighting": "",
            "note": "Delivery bay shot",
            "label": "bad",
            "gemini_label": json.dumps({"status": "non_compliant", "reason": "Clutter"}),
        },
        {
            "dealership_code": "DL01",
            "dealership_name": "Secret Outlet One",
            "category": "interior_showroom",
            "file": "images/img_3.jpg",
            "captured_at": "2026-12-16T05:02:00Z",
            "lat": "19.0762",
            "lon": "72.8779",
            "lighting": "",
            "note": "Very dark floor corner",
            "label": "bad",
            "gemini_label": json.dumps({"status": "non_compliant", "reason": "Dark"}),
        },
        {
            "dealership_code": "DL02",
            "dealership_name": "Secret Outlet Two",
            "category": "customer_area",
            "file": "images/img_4.jpg",
            "captured_at": "2026-12-16T06:00:00Z",
            "lat": "18.5204",
            "lon": "73.8567",
            "lighting": "",
            "note": "Reception lounge",
            "label": "good",
            "gemini_label": json.dumps({"status": "compliant", "reason": "Neat lounge"}),
        },
        {
            "dealership_code": "DL02",
            "dealership_name": "Secret Outlet Two",
            "category": "parking",
            "file": "images/img_5.jpg",
            "captured_at": "2026-12-16T06:01:00Z",
            "lat": "18.5205",
            "lon": "73.8568",
            "lighting": "",
            "note": "Parking bay",
            "label": "good",
            "gemini_label": json.dumps({"status": "compliant", "reason": "Clean parking"}),
        },
    ]

    csv_buf = io.StringIO()
    writer = csv.DictWriter(csv_buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)

    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("sample_images/manifest.csv", csv_buf.getvalue().encode("utf-8"))
        zf.writestr("sample_images/images/img_1.jpg", _jpeg_bytes((120, 140, 160), stripe=True))
        zf.writestr("sample_images/images/img_2.jpg", _jpeg_bytes((40, 180, 90)))
        zf.writestr("sample_images/images/img_3.jpg", _jpeg_bytes((10, 10, 12)))
        zf.writestr("sample_images/images/img_4.jpg", _jpeg_bytes((200, 200, 190), stripe=True))
        if not missing_member:
            zf.writestr("sample_images/images/img_5.jpg", _jpeg_bytes((80, 90, 100)))
        if include_traversal:
            zf.writestr("../escape.jpg", b"bad")

    return zip_path


def test_mahindra_intake_rejects_zip_traversal_and_missing_members(tmp_path: Path) -> None:
    bad_zip = _build_synthetic_dealership_zip(tmp_path / "traversal.zip", include_traversal=True)
    with pytest.raises(ValueError, match="Parent traversal"):
        run_mahindra_intake(zip_path=bad_zip, output_dir=tmp_path / "out_bad", dry_run=True)

    missing_zip = _build_synthetic_dealership_zip(tmp_path / "missing.zip", missing_member=True)
    report = run_mahindra_intake(zip_path=missing_zip, output_dir=tmp_path / "out_miss", dry_run=True)
    assert report.missing_archive_images == 1
    assert report.valid_image_count == 4


def test_mahindra_intake_pseudonymizes_isolates_splits_and_never_auto_maps_labels(
    tmp_path: Path,
) -> None:
    src_zip = _build_synthetic_dealership_zip(tmp_path / "sample.zip")
    out_dir = tmp_path / "private_eval"

    # Dry run creates no output directory
    dry_report = run_mahindra_intake(
        zip_path=src_zip,
        output_dir=out_dir,
        pilot_manifest_path=DEFAULT_PILOT_MANIFEST_PATH,
        dry_run=True,
    )
    assert dry_report.dry_run is True
    assert not out_dir.exists()
    assert dry_report.valid_image_count == 5
    assert dry_report.unmatched_category_count == 2  # delivery_vehicle + parking never auto-mapped
    assert dry_report.slot_reassessment.slots_filled_now == 0

    # Real run writes isolated pseudonymized manifest & blinded annotator sheets
    report = run_mahindra_intake(
        zip_path=src_zip,
        output_dir=out_dir,
        pilot_manifest_path=DEFAULT_PILOT_MANIFEST_PATH,
        dry_run=False,
    )
    assert report.split_counts == {"dev": 3, "held_out": 2}
    assert report.cross_split_exact_leakage is False
    # Darkness flag checked strictly on dev images (img_3 dark rectangle triggers too_dark)
    assert report.dev_quality_diagnostics["scope"] == "dev_split_only"
    assert report.dev_quality_diagnostics["dev_images_checked"] == 3
    assert report.dev_quality_diagnostics["warning_code_counts"].get("too_dark", 0) >= 1

    manifest_text = (out_dir / "manifest.json").read_text(encoding="utf-8")
    # Secret dealership names, raw plate numbers, GPS coords, and unverified labels must NEVER appear
    for secret_str in ("Secret Outlet", "19.0760", "DL-01-AB-1234", "compliant", "Clear sign"):
        assert secret_str not in manifest_text

    manifest = json.loads(manifest_text)
    assert manifest["dataset_status"] == "pending_human_annotation"
    assert len(manifest["test_cases"]) == 3  # only signage, interior_showroom, customer_area
    assert all(c["expected_outcome"] is None for c in manifest["test_cases"])
    assert all(c["annotation_status"] == "pending_annotation" for c in manifest["test_cases"])

    # Cannot overwrite silently without --overwrite
    with pytest.raises(FileExistsError):
        run_mahindra_intake(zip_path=src_zip, output_dir=out_dir, dry_run=False, overwrite=False)


def test_blinded_annotation_reconciliation_enforces_distinct_reviewers_and_handles_disagreements(
    tmp_path: Path,
) -> None:
    src_zip = _build_synthetic_dealership_zip(tmp_path / "sample.zip")
    out_dir = tmp_path / "private_eval"
    run_mahindra_intake(zip_path=src_zip, output_dir=out_dir, dry_run=False)

    sheet1_path = out_dir / "private_only" / "blinded_annotator_1.csv"
    sheet2_path = out_dir / "private_only" / "blinded_annotator_2.csv"

    with sheet1_path.open("r", encoding="utf-8", newline="") as handle:
        rows1 = list(csv.DictReader(handle))
    with sheet2_path.open("r", encoding="utf-8", newline="") as handle:
        rows2 = list(csv.DictReader(handle))

    # Same annotator impersonation must fail closed
    for r in rows1:
        r["annotator_id"] = "same_person"
        r["expected_outcome"] = "pass"
        r["supporting_evidence"] = "Looks good."
    for r in rows2:
        r["annotator_id"] = "same_person"
        r["expected_outcome"] = "pass"
        r["supporting_evidence"] = "Looks good."
    with sheet1_path.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows1[0].keys()))
        w.writeheader()
        w.writerows(rows1)
    with sheet2_path.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows2[0].keys()))
        w.writeheader()
        w.writerows(rows2)

    with pytest.raises(ValueError, match="same annotator_id"):
        reconcile_blinded_annotations(
            dataset_dir=out_dir, annotator1_csv=sheet1_path, annotator2_csv=sheet2_path
        )

    # Now supply distinct reviewers: 1 agreed, 1 disagreed, 1 left blank (honestly preserved missing)
    for idx, r in enumerate(rows1):
        r["annotator_id"] = "reviewer_alpha"
        if idx == 0:
            r["expected_outcome"] = "pass"
            r["supporting_evidence"] = "Main fascia sign legible."
        elif idx == 1:
            r["expected_outcome"] = "fail"
            r["supporting_evidence"] = "Floor area is dusty."
        else:
            r["annotator_id"] = ""
            r["expected_outcome"] = ""
            r["supporting_evidence"] = ""
    for idx, r in enumerate(rows2):
        r["annotator_id"] = "reviewer_beta"
        if idx == 0:
            r["expected_outcome"] = "pass"
            r["supporting_evidence"] = "Signage unobstructed."
        elif idx == 1:
            r["expected_outcome"] = "insufficient_evidence"
            r["supporting_evidence"] = "Too dark to judge clearly."
        else:
            r["annotator_id"] = ""
            r["expected_outcome"] = ""
            r["supporting_evidence"] = ""

    with sheet1_path.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows1[0].keys()))
        w.writeheader()
        w.writerows(rows1)
    with sheet2_path.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows2[0].keys()))
        w.writeheader()
        w.writerows(rows2)

    rec = reconcile_blinded_annotations(
        dataset_dir=out_dir, annotator1_csv=sheet1_path, annotator2_csv=sheet2_path
    )
    assert rec.reconciled_count == 1
    assert rec.disagreement_count == 1
    assert rec.missing_or_incomplete_count == 1
