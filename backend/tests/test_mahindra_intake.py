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


def _build_synthetic_structured_xlsx(xlsx_path: Path) -> Path:
    shared_strings = [
        "S no.",
        "Group",
        "Focus Area",
        "Norms for Audit",
        "Audit Questions",
        "Answer Type",
        "Photo Label",
        "Exterior Access",
        "Brand Signage",
        "Clean Fascia",
        "Is brand signage illuminated and intact?",
        "Yes/No",
        "Facade Photo",
        "Showroom Floor",
        "Is the floor free of clutter and spills?",
    ]
    ss_xml = "".join(
        f"<si><t>{s}</t></si>" for s in shared_strings
    )
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{ss_xml}</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1">'
        '<c r="A1" t="s"><v>0</v></c>'
        '<c r="B1" t="s"><v>1</v></c>'
        '<c r="D1" t="s"><v>2</v></c>'
        '<c r="E1" t="s"><v>3</v></c>'
        '<c r="G1" t="s"><v>4</v></c>'
        '<c r="H1" t="s"><v>5</v></c>'
        '<c r="I1" t="s"><v>6</v></c>'
        "</row>"
        '<row r="2">'
        '<c r="B2" t="s"><v>7</v></c>'
        '<c r="D2" t="s"><v>8</v></c>'
        '<c r="E2" t="s"><v>9</v></c>'
        '<c r="G2" t="s"><v>10</v></c>'
        '<c r="H2" t="s"><v>11</v></c>'
        '<c r="I2" t="s"><v>12</v></c>'
        "</row>"
        '<row r="3">'
        '<c r="D3" t="s"><v>13</v></c>'
        '<c r="G3" t="s"><v>14</v></c>'
        '<c r="H3" t="s"><v>11</v></c>'
        "</row>"
        "</sheetData>"
        "</worksheet>"
    )
    with zipfile.ZipFile(xlsx_path, "w") as zf:
        zf.writestr("xl/sharedStrings.xml", shared_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml.encode("utf-8"))
    return xlsx_path


def test_mahindra_intake_rejects_duplicate_archive_entries_and_parses_structured_xlsx(
    tmp_path: Path,
) -> None:
    dup_zip = tmp_path / "dup_entry.zip"
    src_zip = _build_synthetic_dealership_zip(tmp_path / "base.zip")
    with zipfile.ZipFile(src_zip, "r") as zin, zipfile.ZipFile(dup_zip, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item.filename, zin.read(item.filename))
        zout.writestr("sample_images/images/img_1.jpg", _jpeg_bytes((100, 100, 100)))

    with pytest.raises(ValueError, match="Duplicate archive entry"):
        run_mahindra_intake(zip_path=dup_zip, output_dir=tmp_path / "out_dup", dry_run=True)

    xlsx_path = _build_synthetic_structured_xlsx(tmp_path / "Project.xlsx")
    out_dir = tmp_path / "xlsx_eval"
    rep = run_mahindra_intake(zip_path=src_zip, xlsx_path=xlsx_path, output_dir=out_dir, dry_run=False)
    assert rep.xlsx_traceability_count == 2  # Header row 1 excluded
    linkage = json.loads((out_dir / "private_only" / "private_linkage_do_not_publish.json").read_text(encoding="utf-8"))
    trace = linkage["xlsx_traceability"]
    assert trace[0]["section"] == "Exterior Access > Brand Signage"
    assert trace[1]["section"] == "Exterior Access > Showroom Floor"  # Group carried forward cleanly
    assert "Photo: Facade Photo" in trace[0]["requirement"]


def test_pending_and_reconciled_mahindra_manifests_are_compatible_with_batch2_manifest(
    tmp_path: Path,
) -> None:
    from auditra.config import Settings
    from auditra.vision.evaluate import load_batch2_manifest, validate_batch2_dataset
    from auditra.vision.intake import validate_batch2_intake

    src_zip = _build_synthetic_dealership_zip(tmp_path / "sample.zip")
    out_dir = tmp_path / "compat_eval"
    run_mahindra_intake(zip_path=src_zip, output_dir=out_dir, dry_run=False)

    # Structural validation succeeds on pending manifest, while evaluation preflight fails closed
    manifest = load_batch2_manifest(out_dir / "manifest.json")
    assert len(manifest.test_cases) == 3
    dev_errs = validate_batch2_dataset(
        manifest, dataset_dir=out_dir, split="dev", settings=Settings(environment="test")
    )
    ho_errs = validate_batch2_dataset(
        manifest, dataset_dir=out_dir, split="held_out", settings=Settings(environment="test")
    )
    assert any("expected_outcome" in e or "pending" in e for e in dev_errs)
    assert any("reconciliation" in e for e in ho_errs)

    # Complete independent dual annotations on both sheets & verify Batch2Manifest + intake compatibility
    sheet1_path = out_dir / "private_only" / "blinded_annotator_1.csv"
    sheet2_path = out_dir / "private_only" / "blinded_annotator_2.csv"
    for p, ann_id in ((sheet1_path, "reviewer_one"), (sheet2_path, "reviewer_two")):
        with p.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        for r in rows:
            r["annotator_id"] = ann_id
            r["expected_outcome"] = "pass"
            r["supporting_evidence"] = "Visibly clean and unobstructed area."
            r["known_visual_limitations"] = "Synthetic unit test capture."
        with p.open("w", encoding="utf-8", newline="") as handle:
            w = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    rec = reconcile_blinded_annotations(
        dataset_dir=out_dir, annotator1_csv=sheet1_path, annotator2_csv=sheet2_path
    )
    assert rec.reconciled_count == 3
    assert rec.disagreement_count == 0
    reconciled_manifest = load_batch2_manifest(out_dir / "manifest.json")
    assert validate_batch2_dataset(
        reconciled_manifest, dataset_dir=out_dir, split="all", settings=Settings(environment="test")
    ) == []

    # Add synthetic release permission metadata and confirm full intake validator passes cleanly
    raw_manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    for img in raw_manifest["images"]:
        img["permission_granted"] = True
        img["permission_reference"] = "synthetic-test-release"
    (out_dir / "manifest.json").write_text(json.dumps(raw_manifest, indent=2), encoding="utf-8")
    intake_rep = validate_batch2_intake(dataset_dir=out_dir, settings=Settings(environment="test"))
    assert intake_rep.integrity_passed is True
    assert intake_rep.evaluation_ready_case_count == 3


def test_validation_agreement_and_multi_rule_case_reconciliation_preserve_distinct_rule_outcomes(
    tmp_path: Path,
) -> None:
    from auditra.vision.mahindra_intake import (
        compute_inter_annotator_agreement,
        validate_annotator_submission,
    )

    src_zip = _build_synthetic_dealership_zip(tmp_path / "sample.zip")
    out_dir = tmp_path / "multi_rule_eval"
    run_mahindra_intake(zip_path=src_zip, output_dir=out_dir, dry_run=False)

    # Add a second rule case on existing image mh_img_0001 (signage image also tested for counter/promo)
    raw_manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    base_case = dict(raw_manifest["test_cases"][0])
    second_case = {
        **base_case,
        "case_id": "mh_case_mh_img_0001_promo_mat",
        "rule_id": "rule_promotional_material_present",
        "rule_category": "brand_merchandising",
        "rule_criterion": "Required promo standee present.",
        "required_view": "Designated promo zone.",
    }
    raw_manifest["test_cases"].append(second_case)
    (out_dir / "manifest.json").write_text(json.dumps(raw_manifest, indent=2), encoding="utf-8")

    # Build two complete blinded sheets where mh_case_mh_img_0001 = pass & mh_case_mh_img_0001_promo_mat = fail
    sheet1 = out_dir / "private_only" / "sheet1_done.csv"
    sheet2 = out_dir / "private_only" / "sheet2_done.csv"
    rows1 = []
    rows2 = []
    for c in raw_manifest["test_cases"]:
        cid = c["case_id"]
        outcome_1 = "fail" if cid == "mh_case_mh_img_0001_promo_mat" else "pass"
        outcome_2 = "fail" if cid == "mh_case_mh_img_0001_promo_mat" else "pass"
        rows1.append(
            {
                "case_id": cid,
                "split": c["split"],
                "recommended_rule_id": c["rule_id"],
                "criterion_version": c.get("rule_version", "1.0"),
                "annotator_id": "rev_a",
                "expected_outcome": outcome_1,
                "supporting_evidence": "Visible scene details verified.",
                "known_visual_limitations": "Synthetic frame boundary.",
            }
        )
        rows2.append(
            {
                "case_id": cid,
                "split": c["split"],
                "recommended_rule_id": c["rule_id"],
                "criterion_version": c.get("rule_version", "1.0"),
                "annotator_id": "rev_b",
                "expected_outcome": outcome_2,
                "supporting_evidence": "Independent inspection completed.",
                "known_visual_limitations": "Synthetic frame boundary.",
            }
        )

    for p, rlist in ((sheet1, rows1), (sheet2, rows2)):
        with p.open("w", encoding="utf-8", newline="") as handle:
            w = csv.DictWriter(handle, fieldnames=list(rlist[0].keys()))
            w.writeheader()
            w.writerows(rlist)

    v1 = validate_annotator_submission(dataset_dir=out_dir, csv_path=sheet1)
    assert v1.is_valid is True
    assert v1.valid_row_count == 4

    # Invalid CSV with duplicate case_id & wrong split must fail cleanly
    bad_sheet = out_dir / "private_only" / "bad_sheet.csv"
    bad_rows = [rows1[0], {**rows1[0], "split": "held_out"}, {**rows1[1], "recommended_rule_id": "rule_counter_unobstructed"}]
    with bad_sheet.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(bad_rows[0].keys()))
        w.writeheader()
        w.writerows(bad_rows)
    vbad = validate_annotator_submission(dataset_dir=out_dir, csv_path=bad_sheet)
    assert vbad.is_valid is False
    assert rows1[0]["case_id"] in vbad.duplicate_case_ids
    assert len(vbad.missing_case_ids) == 2

    agree_rep = compute_inter_annotator_agreement(
        dataset_dir=out_dir, annotator1_csv=sheet1, annotator2_csv=sheet2
    )
    assert agree_rep.jointly_annotated_cases == 4
    assert agree_rep.exact_agreement_count == 4
    assert agree_rep.exact_agreement_percent == 100.0
    assert agree_rep.cohens_kappa == pytest.approx(1.0)

    rec = reconcile_blinded_annotations(
        dataset_dir=out_dir, annotator1_csv=sheet1, annotator2_csv=sheet2
    )
    assert rec.reconciled_count == 4
    updated = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    by_case = {c["case_id"]: c for c in updated["test_cases"]}
    # Distinct cases sharing mh_img_0001 retain their separate reconciled outcomes cleanly
    assert by_case["mh_case_mh_img_0001"]["expected_outcome"] == "pass"
    assert by_case["mh_case_mh_img_0001_promo_mat"]["expected_outcome"] == "fail"
    # Primary image mh_img_0001 preserves primary rule (rule_promo_signage_visible) -> pass
    by_img = {i["image_id"]: i for i in updated["images"]}
    assert by_img["mh_img_0001"]["expected_outcome"] == "pass"
    assert (out_dir / "reconciled_ground_truth.json").is_file()
    assert (out_dir / "reconciled_ground_truth.csv").is_file()


def test_single_reviewer_provisional_ground_truth_preserves_held_out_safeguard_and_allows_future_reconciliation(
    tmp_path: Path,
) -> None:
    from auditra.config import Settings
    from auditra.vision.evaluate import load_batch2_manifest, validate_batch2_dataset
    from auditra.vision.mahindra_intake import apply_single_reviewer_annotations

    src_zip = _build_synthetic_dealership_zip(tmp_path / "sample.zip")
    out_dir = tmp_path / "single_rev_eval"
    run_mahindra_intake(zip_path=src_zip, output_dir=out_dir, dry_run=False)

    sheet1 = out_dir / "private_only" / "blinded_annotator_1.csv"
    with sheet1.open("r", encoding="utf-8", newline="") as handle:
        rows1 = list(csv.DictReader(handle))
    for r in rows1:
        r["annotator_id"] = "reviewer_one"
        r["expected_outcome"] = "pass" if r["split"] == "dev" else "fail"
        r["supporting_evidence"] = "good"
    with sheet1.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows1[0].keys()))
        w.writeheader()
        w.writerows(rows1)

    sr = apply_single_reviewer_annotations(dataset_dir=out_dir, annotator1_csv=sheet1)
    assert sr.annotated_dev_count == 2
    assert sr.provisional_held_out_count == 1
    assert sr.missing_field_counts["known_visual_limitations"] == 3
    assert sr.missing_field_counts["brief_or_minimal_supporting_evidence"] == 3
    assert (out_dir / "provisional_single_reviewer_ground_truth.json").is_file()
    assert (out_dir / "provisional_single_reviewer_ground_truth.csv").is_file()

    # dev passes Batch2Dataset validation, while held_out strictly stays blocked!
    loaded = load_batch2_manifest(out_dir / "manifest.json")
    assert loaded.dataset_status == "incomplete"
    assert validate_batch2_dataset(loaded, dataset_dir=out_dir, split="dev", settings=Settings(environment="test")) == []
    ho_errs = validate_batch2_dataset(loaded, dataset_dir=out_dir, split="held_out", settings=Settings(environment="test"))
    assert any("pending independent dual-annotator reconciliation" in e for e in ho_errs)

    # Later when Reviewer 2 contributes, --reconcile cleanly produces final reconciled dataset!
    sheet2 = out_dir / "private_only" / "blinded_annotator_2.csv"
    with sheet2.open("r", encoding="utf-8", newline="") as handle:
        rows2 = list(csv.DictReader(handle))
    for r in rows2:
        r["annotator_id"] = "reviewer_two"
        r["expected_outcome"] = "pass" if r["split"] == "dev" else "fail"
        r["supporting_evidence"] = "Verified second review."
        r["known_visual_limitations"] = "None noted."
    with sheet2.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows2[0].keys()))
        w.writeheader()
        w.writerows(rows2)

    rec = reconcile_blinded_annotations(
        dataset_dir=out_dir, annotator1_csv=sheet1, annotator2_csv=sheet2
    )
    assert rec.reconciled_count == 3
    assert rec.ready_for_held_out_eval_count == 1


def test_near_duplicate_adjudication_validator_tracks_leakage_and_blank_metadata(
    tmp_path: Path,
) -> None:
    from auditra.vision.mahindra_intake import validate_near_duplicate_adjudication

    clean_csv = tmp_path / "near_dup_clean.csv"
    clean_rows = [
        {
            "pair_id": "dup_pair_01",
            "image_id_a": "mh_img_0021",
            "image_id_b": "mh_img_0134",
            "cross_split": "True",
            "adjudication_decision": "unrelated_visually_similar",
            "reviewer_id": "",
            "justification": "",
        }
    ]
    with clean_csv.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(clean_rows[0].keys()))
        w.writeheader()
        w.writerows(clean_rows)

    rep_clean = validate_near_duplicate_adjudication(csv_path=clean_csv)
    assert rep_clean.is_valid is True
    assert rep_clean.adjudicated_pairs == 1
    assert rep_clean.unresolved_leakage_remaining is False
    assert rep_clean.missing_metadata_counts == {"justification": 1, "reviewer_id": 1}

    leak_csv = tmp_path / "near_dup_leak.csv"
    leak_rows = [
        {
            "pair_id": "dup_pair_04",
            "image_id_a": "mh_img_0069",
            "image_id_b": "mh_img_0091",
            "cross_split": "True",
            "adjudication_decision": "same_scene_related",
            "reviewer_id": "rev_1",
            "justification": "Same corner pillar visible.",
        }
    ]
    with leak_csv.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(leak_rows[0].keys()))
        w.writeheader()
        w.writerows(leak_rows)

    rep_leak = validate_near_duplicate_adjudication(csv_path=leak_csv)
    assert rep_leak.is_valid is True
    assert rep_leak.unresolved_leakage_remaining is True
    assert rep_leak.confirmed_cross_split_leakage_pairs == ["dup_pair_04"]


def test_supplemental_manifest_path_override_preserves_primary_manifest(
    tmp_path: Path,
) -> None:
    from auditra.vision.mahindra_intake import (
        apply_single_reviewer_annotations,
        validate_annotator_submission,
    )

    src_zip = _build_synthetic_dealership_zip(tmp_path / "sample.zip")
    out_dir = tmp_path / "base_and_supp"
    run_mahindra_intake(zip_path=src_zip, output_dir=out_dir, dry_run=False)

    # Create a separate supplemental manifest with 1 additional rule case without mutating manifest.json
    base_raw = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    supp_manifest_path = out_dir / "supplemental_manifest.json"
    supp_case = {
        **base_raw["test_cases"][0],
        "case_id": "supp_case_1",
        "rule_id": "rule_counter_unobstructed",
    }
    supp_payload = {**base_raw, "test_cases": [supp_case]}
    supp_manifest_path.write_text(json.dumps(supp_payload, indent=2), encoding="utf-8")

    supp_csv = out_dir / "private_only" / "supp_r1.csv"
    with supp_csv.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(
            handle,
            fieldnames=["case_id", "split", "recommended_rule_id", "annotator_id", "expected_outcome", "supporting_evidence", "known_visual_limitations"],
        )
        w.writeheader()
        w.writerow(
            {
                "case_id": "supp_case_1",
                "split": supp_case["split"],
                "recommended_rule_id": "rule_counter_unobstructed",
                "annotator_id": "reviewer_one",
                "expected_outcome": "insufficient_evidence",
                "supporting_evidence": "Counter not visible in framing.",
                "known_visual_limitations": "Framing shows signage only.",
            }
        )

    v = validate_annotator_submission(
        dataset_dir=out_dir, csv_path=supp_csv, manifest_path=supp_manifest_path
    )
    assert v.is_valid is True
    assert v.total_manifest_cases == 1

    sr = apply_single_reviewer_annotations(
        dataset_dir=out_dir, annotator1_csv=supp_csv, manifest_path=supp_manifest_path
    )
    assert sr.total_cases == 1
    assert len(json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))["test_cases"]) == 3


def test_integrate_supplemental_annotations_preserves_provenance_and_checks_applicability(
    tmp_path: Path,
) -> None:
    import pytest
    from auditra.vision.mahindra_intake import (
        apply_single_reviewer_annotations,
        integrate_supplemental_single_reviewer_annotations,
    )

    src_zip = _build_synthetic_dealership_zip(tmp_path / "sample.zip")
    out_dir = tmp_path / "integrated_supp"
    run_mahindra_intake(zip_path=src_zip, output_dir=out_dir, dry_run=False)

    # Annotate primary cases (both dev and held_out) first
    sheet1 = out_dir / "private_only" / "blinded_annotator_1.csv"
    rows = list(csv.DictReader(sheet1.open("r", encoding="utf-8")))
    for r in rows:
        r["annotator_id"] = "reviewer_uchit"
        r["expected_outcome"] = "pass"
        r["supporting_evidence"] = "Clear primary judgment."
    with sheet1.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    apply_single_reviewer_annotations(dataset_dir=out_dir, annotator1_csv=sheet1)

    base_manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    # Synthetic fixture has one signage (dev) and one interior_showroom (held_out)
    supp_case = {
        **base_manifest["test_cases"][0],
        "case_id": "supp_case_anchor",
        "rule_id": "rule_promotional_material_present",
    }
    supp_manifest_path = out_dir / "supplemental_manifest.json"
    supp_manifest_path.write_text(
        json.dumps(
            {
                **base_manifest,
                "images": [base_manifest["images"][0]],
                "present_image_count": 1,
                "test_cases": [supp_case],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    supp_csv = out_dir / "private_only" / "blinded_supp.csv"
    with supp_csv.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(
            handle,
            fieldnames=["case_id", "split", "recommended_rule_id", "annotator_id", "expected_outcome", "supporting_evidence", "known_visual_limitations"],
        )
        w.writeheader()
        w.writerow(
            {
                "case_id": "supp_case_anchor",
                "split": supp_case["split"],
                "recommended_rule_id": "rule_promotional_material_present",
                "annotator_id": "",
                "expected_outcome": "fail",
                "supporting_evidence": "bad",
                "known_visual_limitations": "",
            }
        )

    # Rejects blank annotator_id unless explicit fallback_annotator_id is provided
    with pytest.raises(ValueError, match="missing annotator_id"):
        integrate_supplemental_single_reviewer_annotations(
            dataset_dir=out_dir,
            supplemental_manifest_path=supp_manifest_path,
            supplemental_annotator1_csv=supp_csv,
        )

    # Rejects invalid category/rule applicability without explicit cue override
    bad_supp_manifest_path = out_dir / "bad_supp_manifest.json"
    bad_case = {
        **base_manifest["test_cases"][0],
        "case_id": "supp_bad_rule",
        "rule_id": "rule_counter_unobstructed",
    }
    bad_supp_manifest_path.write_text(
        json.dumps(
            {
                **base_manifest,
                "images": [base_manifest["images"][0]],
                "present_image_count": 1,
                "test_cases": [bad_case],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    bad_csv = out_dir / "private_only" / "bad_supp.csv"
    with bad_csv.open("w", encoding="utf-8", newline="") as handle:
        w = csv.DictWriter(
            handle,
            fieldnames=["case_id", "split", "recommended_rule_id", "annotator_id", "expected_outcome", "supporting_evidence"],
        )
        w.writeheader()
        w.writerow(
            {
                "case_id": "supp_bad_rule",
                "split": bad_case["split"],
                "recommended_rule_id": "rule_counter_unobstructed",
                "annotator_id": "reviewer_uchit",
                "expected_outcome": "pass",
                "supporting_evidence": "good",
            }
        )
    if base_manifest["images"][0]["scenario_tags"][0] == "signage":
        with pytest.raises(ValueError, match="not applicable"):
            integrate_supplemental_single_reviewer_annotations(
                dataset_dir=out_dir,
                supplemental_manifest_path=bad_supp_manifest_path,
                supplemental_annotator1_csv=bad_csv,
            )

    rep = integrate_supplemental_single_reviewer_annotations(
        dataset_dir=out_dir,
        supplemental_manifest_path=supp_manifest_path,
        supplemental_annotator1_csv=supp_csv,
        fallback_annotator_id="reviewer_uchit",
    )
    assert rep.raw_csv_valid is False
    assert rep.raw_missing_field_counts["annotator_id"] == 1
    assert rep.preserved_primary_cases_count == len(rows)
    assert rep.added_supplemental_cases_count == 1
    assert rep.total_cases_count == len(rows) + 1
    assert rep.total_unique_images_count == len(base_manifest["images"])

    prov = json.loads((out_dir / "provisional_single_reviewer_ground_truth.json").read_text(encoding="utf-8"))
    by_id = {c["case_id"]: c for c in prov["cases"]}
    assert by_id["supp_case_anchor"]["intake_batch"] == "supplemental_41"
    assert "annotator_id_blank_in_raw_export" in by_id["supp_case_anchor"]["missing_or_minimal_fields"]
    assert by_id[rows[0]["case_id"]]["intake_batch"] == "initial_84"
    assert "annotator_id_blank_in_raw_export" not in by_id[rows[0]["case_id"]]["missing_or_minimal_fields"]
