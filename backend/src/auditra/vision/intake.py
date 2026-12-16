"""Dataset intake, provenance, split-isolation, and lifecycle validation for Batch 2 pilot assets."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from auditra.config import BACKEND_DIR, Settings, get_settings
from auditra.services.image_validation import ImageValidationError, validate_image_bytes
from auditra.vision.contracts import AllowedMediaType, ProposedOutcome

DEFAULT_BATCH2_DATASET_DIR = BACKEND_DIR / "evaluation" / "batch2_pilot"
DEFAULT_BATCH2_MANIFEST_PATH = DEFAULT_BATCH2_DATASET_DIR / "manifest.json"
DEFAULT_INTAKE_REPORT_FILENAME = "intake_validation_report.json"

SplitName = Literal["dev", "held_out"]
ReviewMethodology = Literal["dual_reviewer", "single_reviewer"]
LifecycleStage = Literal[
    "needed",
    "collected",
    "annotated",
    "reconciled",
    "evaluation_ready",
]
IntakeIssueCategory = Literal[
    "manifest_schema_error",
    "unknown_acquisition_id",
    "duplicate_acquisition_claim",
    "missing_image",
    "corrupt_image",
    "hash_mismatch",
    "dimension_mismatch",
    "media_type_mismatch",
    "missing_provenance",
    "missing_license_or_permission",
    "duplicate_hash",
    "scene_split_leakage",
    "outlet_split_leakage",
    "related_split_violation",
    "missing_reference_baseline",
    "reference_split_violation",
    "missing_annotation",
    "missing_first_annotator",
    "missing_second_annotator",
    "duplicate_annotator",
    "unreconciled_disagreement",
    "pending_held_out_reconciliation",
    "annotation_overwritten_or_mismatch",
]

_VALID_OUTCOMES = {item.value for item in ProposedOutcome}
_VALID_IMAGE_TYPES = {"real", "staged", "synthetic"}
_VALID_SPLITS = {"dev", "held_out"}
_PENDING_SENTINELS = {"", "pending", "tbd", "unknown", "none", "n/a"}


def resolve_safe_dataset_file(dataset_dir: Path, relative_path: str) -> Path:
    """Resolve a dataset asset path safely inside `dataset_dir`."""
    root = dataset_dir.resolve()
    candidate = (root / relative_path).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"Asset path resolves outside dataset directory: {relative_path}")
    return candidate


def _is_non_blank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_meaningful_metadata(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower() not in _PENDING_SENTINELS


class IntakeIssue(BaseModel):
    """Single actionable intake or dataset integrity issue."""

    category: IntakeIssueCategory
    severity: Literal["error", "warning"] = "error"
    entity_type: Literal["slot", "image", "reference_image", "case", "manifest"]
    entity_id: str
    split: str | None = None
    rule_id: str | None = None
    message: str


class MissingByRuleSplit(BaseModel):
    """Planned vs. collected asset gaps grouped by rule and split."""

    rule_id: str
    split: SplitName
    planned_count: int
    collected_count: int
    needed_count: int


class DuplicateHashGroup(BaseModel):
    """Group of cataloged images or reference images sharing the same SHA-256 hash."""

    sha256_hex: str
    image_ids: list[str]
    tracked_duplicate_ids: list[str] = Field(default_factory=list)
    untracked_duplicate_ids: list[str] = Field(default_factory=list)


class ImageIntakeRecord(BaseModel):
    """Per-image validation and lifecycle record produced from disk & manifest inspection."""

    image_id: str
    acquisition_id: str | None = None
    filename: str
    split: str | None = None
    rule_id: str | None = None
    image_type: str | None = None
    scene_id: str | None = None
    outlet_id: str | None = None
    file_exists: bool
    readable: bool
    sha256_hex: str | None = None
    width: int | None = None
    height: int | None = None
    media_type: AllowedMediaType | None = None
    provenance_valid: bool
    permission_valid: bool
    is_duplicate_hash: bool = False
    is_duplicate_submission: bool = False
    annotation_valid: bool
    lifecycle_stage: LifecycleStage
    issues: list[str] = Field(default_factory=list)


class CaseIntakeRecord(BaseModel):
    """Per-test-case readiness and lifecycle state."""

    case_id: str
    split: str | None = None
    rule_id: str | None = None
    scene_id: str | None = None
    outlet_id: str | None = None
    evidence_image_ids: list[str] = Field(default_factory=list)
    reference_image_id: str | None = None
    lifecycle_stage: LifecycleStage
    evaluation_ready: bool
    issues: list[str] = Field(default_factory=list)


class LifecycleCounts(BaseModel):
    """Counts across the five Batch 2 dataset lifecycle stages."""

    needed: int = 0
    collected: int = 0
    annotated: int = 0
    reconciled: int = 0
    evaluation_ready: int = 0


class Batch2IntakeReport(BaseModel):
    """Complete reproducible dataset intake validation report."""

    generated_at: str
    dataset_dir: str
    manifest_path: str
    dataset_version: str | None = None
    dataset_status: str | None = None
    review_methodology: ReviewMethodology = "dual_reviewer"
    planned_image_count: int
    actual_collected_image_count: int
    collected_from_planned_count: int
    existing_synthetic_seed_count: int
    independent_collected_image_count: int
    remaining_needed_count: int
    missing_assets_by_rule_split: list[MissingByRuleSplit] = Field(default_factory=list)
    invalid_or_unreadable_images: list[str] = Field(default_factory=list)
    missing_provenance_or_permission: list[str] = Field(default_factory=list)
    duplicate_hashes: list[DuplicateHashGroup] = Field(default_factory=list)
    scene_split_violations: list[str] = Field(default_factory=list)
    outlet_split_violations: list[str] = Field(default_factory=list)
    related_split_violations: list[str] = Field(default_factory=list)
    missing_reference_baselines: list[str] = Field(default_factory=list)
    missing_annotations: list[str] = Field(default_factory=list)
    pending_held_out_reconciliation: list[str] = Field(default_factory=list)
    unreconciled_disagreements: list[str] = Field(default_factory=list)
    evaluation_ready_cases: list[str] = Field(default_factory=list)
    evaluation_ready_case_count: int
    total_case_count: int
    image_lifecycle_counts: LifecycleCounts
    case_lifecycle_counts: LifecycleCounts
    image_records: list[ImageIntakeRecord] = Field(default_factory=list)
    case_records: list[CaseIntakeRecord] = Field(default_factory=list)
    issues: list[IntakeIssue] = Field(default_factory=list)
    integrity_passed: bool


def _add_issue(
    issues: list[IntakeIssue],
    per_entity_msgs: dict[str, list[str]],
    *,
    category: IntakeIssueCategory,
    entity_type: Literal["slot", "image", "reference_image", "case", "manifest"],
    entity_id: str,
    split: str | None,
    rule_id: str | None,
    message: str,
    severity: Literal["error", "warning"] = "error",
) -> None:
    issues.append(
        IntakeIssue(
            category=category,
            severity=severity,
            entity_type=entity_type,
            entity_id=entity_id,
            split=split,
            rule_id=rule_id,
            message=message,
        )
    )
    per_entity_msgs[f"{entity_type}:{entity_id}"].append(message)


def _validate_asset_file(
    *,
    dataset_dir: Path,
    relative_path: Any,
    declared_media_type: Any,
    declared_sha256: Any,
    declared_width: Any,
    declared_height: Any,
    settings: Settings,
) -> tuple[bool, bool, str | None, int | None, int | None, AllowedMediaType | None, list[tuple[IntakeIssueCategory, str]]]:
    problems: list[tuple[IntakeIssueCategory, str]] = []
    if not _is_non_blank(relative_path):
        problems.append(("missing_image", "Image filename must be a non-blank relative path."))
        return False, False, None, None, None, None, problems

    rel_str = str(relative_path)
    try:
        file_path = resolve_safe_dataset_file(dataset_dir, rel_str)
    except ValueError as exc:
        problems.append(("corrupt_image", str(exc)))
        return False, False, None, None, None, None, problems

    if not file_path.is_file():
        problems.append(("missing_image", f"Image file not found on disk: {rel_str}"))
        return False, False, None, None, None, None, problems

    raw_bytes = file_path.read_bytes()
    if not raw_bytes:
        problems.append(("corrupt_image", f"Image file is empty (0 bytes): {rel_str}"))
        return True, False, None, None, None, None, problems

    normalized_declared: str | None = (
        str(declared_media_type) if _is_non_blank(declared_media_type) else None
    )
    try:
        validated = validate_image_bytes(
            raw_bytes,
            declared_media_type=normalized_declared,
            max_upload_bytes=settings.max_upload_bytes,
            max_image_pixels=settings.max_image_pixels,
        )
    except ImageValidationError as exc:
        category: IntakeIssueCategory = (
            "media_type_mismatch"
            if "Declared media type" in exc.detail or "Unsupported" in exc.detail
            else "corrupt_image"
        )
        problems.append((category, f"Unreadable/invalid image ({rel_str}): {exc.detail}"))
        return True, False, None, None, None, None, problems

    if _is_non_blank(declared_sha256) and str(declared_sha256).lower() != validated.sha256_hex:
        problems.append(
            (
                "hash_mismatch",
                f"SHA-256 mismatch for {rel_str}: declared {declared_sha256}, actual {validated.sha256_hex}.",
            )
        )
    if declared_width is not None and declared_width != validated.width:
        problems.append(
            (
                "dimension_mismatch",
                f"Width mismatch for {rel_str}: declared {declared_width}, actual {validated.width}.",
            )
        )
    if declared_height is not None and declared_height != validated.height:
        problems.append(
            (
                "dimension_mismatch",
                f"Height mismatch for {rel_str}: declared {declared_height}, actual {validated.height}.",
            )
        )

    return (
        True,
        True,
        validated.sha256_hex,
        validated.width,
        validated.height,
        validated.media_type,
        problems,
    )


def _check_provenance_and_permission(entry: dict[str, Any]) -> tuple[bool, bool, list[tuple[IntakeIssueCategory, str]]]:
    problems: list[tuple[IntakeIssueCategory, str]] = []
    image_type = entry.get("image_type")
    provenance = entry.get("provenance")
    license_val = entry.get("license")
    permission_ref = entry.get("permission_reference")
    permission_granted = entry.get("permission_granted")

    provenance_ok = _is_meaningful_metadata(provenance)
    if not provenance_ok:
        problems.append(("missing_provenance", "Missing or placeholder image provenance description."))

    if image_type not in _VALID_IMAGE_TYPES:
        problems.append(
            ("missing_provenance", f"Unsupported or missing image_type '{image_type}'; expected real, staged, or synthetic.")
        )

    if not _is_non_blank(entry.get("scene_id")) or not _is_non_blank(entry.get("outlet_id")):
        problems.append(("missing_provenance", "Both pseudonymous scene_id and outlet_id are required."))

    license_ok = _is_meaningful_metadata(license_val)
    if not license_ok:
        problems.append(("missing_license_or_permission", "Missing or pending license metadata."))

    permission_ok = license_ok
    if permission_granted is False:
        permission_ok = False
        problems.append(("missing_license_or_permission", "Explicit permission_granted=False; asset is not permitted."))
    elif image_type in {"real", "staged"}:
        has_perm = permission_granted is True or _is_meaningful_metadata(permission_ref)
        if not has_perm:
            permission_ok = False
            problems.append(
                (
                    "missing_license_or_permission",
                    "Real or staged dealership photo requires permission_granted=True or a non-pending permission_reference.",
                )
            )

    return provenance_ok, permission_ok, problems


def _check_annotation_integrity(
    *,
    entry: dict[str, Any],
    split: Any,
    review_methodology: ReviewMethodology = "dual_reviewer",
) -> tuple[bool, bool, bool, list[tuple[IntakeIssueCategory, str]]]:
    """Return `(annotation_valid, has_submitted_annotation, is_reconciled, problems)`."""
    problems: list[tuple[IntakeIssueCategory, str]] = []
    annotation = entry.get("annotation")
    annotation_status = entry.get("annotation_status")
    expected_outcome = entry.get("expected_outcome")

    if not isinstance(annotation, dict):
        problems.append(("missing_annotation", "Missing structured annotation object."))
        return False, False, False, problems

    ann_outcome = annotation.get("expected_outcome")
    if expected_outcome not in _VALID_OUTCOMES or ann_outcome not in _VALID_OUTCOMES:
        problems.append(("missing_annotation", "Missing or invalid expected_outcome on entry or annotation."))
    elif expected_outcome != ann_outcome:
        problems.append(
            (
                "annotation_overwritten_or_mismatch",
                "Entry expected_outcome differs from annotation.expected_outcome.",
            )
        )

    for req_field in ("supporting_evidence", "known_visual_limitations", "annotation_source"):
        if not _is_non_blank(annotation.get(req_field)):
            problems.append(("missing_annotation", f"Annotation field '{req_field}' must be non-blank."))

    if split == "dev":
        if annotation_status not in {"annotated_single", "reconciled"}:
            problems.append(
                (
                    "missing_annotation",
                    f"Development entry has incomplete annotation_status '{annotation_status}'.",
                )
            )
            return False, False, False, problems
        return len(problems) == 0, True, annotation_status == "reconciled", problems

    if split != "held_out":
        problems.append(("manifest_schema_error", f"Unsupported split '{split}'."))
        return False, False, False, problems

    ann1 = annotation.get("annotator_1")
    ann2 = annotation.get("annotator_2")
    a1_ok = (
        isinstance(ann1, dict)
        and _is_non_blank(ann1.get("annotator_id"))
        and ann1.get("status") == "submitted"
        and ann1.get("label") in _VALID_OUTCOMES
    )
    a2_ok = (
        isinstance(ann2, dict)
        and _is_non_blank(ann2.get("annotator_id"))
        and ann2.get("status") == "submitted"
        and ann2.get("label") in _VALID_OUTCOMES
    )

    if review_methodology == "single_reviewer":
        if annotation_status == "reconciled":
            # Optional dual-reviewer reconciled entry still valid when complete
            pass
        elif annotation_status == "annotated_single":
            if not a1_ok:
                problems.append(
                    (
                        "missing_first_annotator",
                        "Single-reviewer held-out entry requires a submitted annotator_1 record with annotator_id and label.",
                    )
                )
            elif ann1["label"] != expected_outcome:
                problems.append(
                    (
                        "annotation_overwritten_or_mismatch",
                        "annotator_1 label differs from expected_outcome.",
                    )
                )
            if ann2 is not None:
                problems.append(
                    (
                        "annotation_overwritten_or_mismatch",
                        "Single-reviewer held-out entry must not fabricate annotator_2.",
                    )
                )
            if annotation.get("agreement") not in {None, "pending", "not_applicable_single_reviewer"}:
                problems.append(
                    (
                        "annotation_overwritten_or_mismatch",
                        "Single-reviewer held-out entry cannot record dual-reviewer agreement.",
                    )
                )
            if annotation.get("reconciliation_decision") is not None or _is_non_blank(
                annotation.get("reconciliation_rationale")
            ):
                problems.append(
                    (
                        "annotation_overwritten_or_mismatch",
                        "Single-reviewer held-out entry must not fabricate reconciliation fields.",
                    )
                )
            return len(problems) == 0, a1_ok, False, problems
        else:
            problems.append(
                (
                    "pending_held_out_reconciliation",
                    "Held-out entry is pending single-reviewer validation.",
                )
            )
            return False, a1_ok, False, problems

    if not a1_ok:
        problems.append(("missing_first_annotator", "Held-out entry requires a submitted annotator_1 record with annotator_id and label."))
    if not a2_ok:
        problems.append(("missing_second_annotator", "Held-out entry requires a submitted annotator_2 record with annotator_id and label."))
    if (
        isinstance(ann1, dict)
        and isinstance(ann2, dict)
        and _is_non_blank(ann1.get("annotator_id"))
        and _is_non_blank(ann2.get("annotator_id"))
        and str(ann1.get("annotator_id")).strip().casefold()
        == str(ann2.get("annotator_id")).strip().casefold()
    ):
        problems.append(("duplicate_annotator", "Held-out annotator_1 and annotator_2 must be two distinct reviewers."))

    has_any_submitted = a1_ok or a2_ok
    agreement = annotation.get("agreement")
    rec_decision = annotation.get("reconciliation_decision")
    rec_rationale = annotation.get("reconciliation_rationale")

    if a1_ok and a2_ok:
        l1 = ann1["label"]
        l2 = ann2["label"]
        labels_disagree = l1 != l2
        if labels_disagree and agreement == "agree":
            problems.append(
                (
                    "annotation_overwritten_or_mismatch",
                    "annotator_1 and annotator_2 labels differ, but agreement is marked 'agree'.",
                )
            )
        elif not labels_disagree and agreement == "disagree":
            problems.append(
                (
                    "annotation_overwritten_or_mismatch",
                    "agreement is marked 'disagree' while annotator_1 and annotator_2 hold identical labels.",
                )
            )

        reconciled_ok = (
            annotation_status == "reconciled"
            and rec_decision in _VALID_OUTCOMES
            and _is_non_blank(rec_rationale)
            and expected_outcome == rec_decision
        )
        if labels_disagree or agreement == "disagree":
            if not reconciled_ok:
                problems.append(
                    (
                        "unreconciled_disagreement",
                        "Held-out annotator disagreement requires separate reconciliation_decision, non-blank reconciliation_rationale, matching expected_outcome, and annotation_status='reconciled' without overwriting original annotator labels.",
                    )
                )
        elif not reconciled_ok:
            problems.append(
                (
                    "pending_held_out_reconciliation",
                    "Held-out dual annotations are submitted but final reconciliation fields are incomplete.",
                )
            )
        return len(problems) == 0, True, reconciled_ok and len(problems) == 0, problems

    if annotation_status == "pending":
        problems.append(
            (
                "pending_held_out_reconciliation",
                "Held-out entry is pending dual-annotator review and reconciliation.",
            )
        )
    return False, has_any_submitted, False, problems


def validate_batch2_intake(
    *,
    dataset_dir: Path = DEFAULT_BATCH2_DATASET_DIR,
    manifest_path: Path | None = None,
    settings: Settings | None = None,
    review_methodology: ReviewMethodology | None = None,
) -> Batch2IntakeReport:
    """Validate dataset assets, provenance, split isolation, reference baselines, and annotations."""
    resolved_settings = settings or get_settings()
    resolved_dir = dataset_dir.resolve()
    resolved_manifest = (manifest_path or (resolved_dir / "manifest.json")).resolve()

    issues: list[IntakeIssue] = []
    per_entity_msgs: dict[str, list[str]] = defaultdict(list)

    if not resolved_manifest.is_file():
        _add_issue(
            issues,
            per_entity_msgs,
            category="manifest_schema_error",
            entity_type="manifest",
            entity_id="manifest",
            split=None,
            rule_id=None,
            message=f"Manifest file not found: {resolved_manifest}",
        )
        return Batch2IntakeReport(
            generated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            dataset_dir=str(resolved_dir),
            manifest_path=str(resolved_manifest),
            planned_image_count=0,
            actual_collected_image_count=0,
            collected_from_planned_count=0,
            existing_synthetic_seed_count=0,
            independent_collected_image_count=0,
            remaining_needed_count=0,
            evaluation_ready_case_count=0,
            total_case_count=0,
            image_lifecycle_counts=LifecycleCounts(),
            case_lifecycle_counts=LifecycleCounts(),
            issues=issues,
            integrity_passed=False,
        )

    raw_data = json.loads(resolved_manifest.read_text(encoding="utf-8"))
    manifest_methodology_raw = str(raw_data.get("review_methodology") or "dual_reviewer")
    manifest_methodology: ReviewMethodology = (
        "single_reviewer" if manifest_methodology_raw == "single_reviewer" else "dual_reviewer"
    )
    if review_methodology is not None and review_methodology != manifest_methodology:
        _add_issue(
            issues,
            per_entity_msgs,
            category="manifest_schema_error",
            entity_type="manifest",
            entity_id="manifest",
            split=None,
            rule_id=None,
            message=(
                f"Requested review_methodology='{review_methodology}' conflicts with manifest "
                f"review_methodology='{manifest_methodology}'."
            ),
        )
    resolved_methodology: ReviewMethodology = review_methodology or manifest_methodology
    raw_slots: list[dict[str, Any]] = list(raw_data.get("planned_acquisitions") or [])
    raw_images: list[dict[str, Any]] = list(raw_data.get("images") or [])
    raw_refs: list[dict[str, Any]] = list(raw_data.get("reference_images") or [])
    raw_cases: list[dict[str, Any]] = list(raw_data.get("test_cases") or [])
    raw_missing_gaps: list[dict[str, Any]] = list(raw_data.get("missing_assets") or [])

    # 1. Index planned acquisition slots
    slots_by_id: dict[str, dict[str, Any]] = {}
    slot_claims: dict[str, list[str]] = defaultdict(list)
    for slot in raw_slots:
        acq_id = str(slot.get("acquisition_id") or "")
        if not acq_id:
            _add_issue(
                issues,
                per_entity_msgs,
                category="manifest_schema_error",
                entity_type="slot",
                entity_id="<empty>",
                split=slot.get("split"),
                rule_id=slot.get("rule_id"),
                message="Planned acquisition slot is missing acquisition_id.",
            )
            continue
        if acq_id in slots_by_id:
            _add_issue(
                issues,
                per_entity_msgs,
                category="manifest_schema_error",
                entity_type="slot",
                entity_id=acq_id,
                split=slot.get("split"),
                rule_id=slot.get("rule_id"),
                message=f"Duplicate planned acquisition_id: {acq_id}",
            )
        slots_by_id[acq_id] = slot

    # 2. Split isolation across all entities
    dev_scenes: set[str] = set()
    ho_scenes: set[str] = set()
    dev_outlets: set[str] = set()
    ho_outlets: set[str] = set()
    entity_split_lookup: dict[str, str] = {}

    for collection in (raw_images, raw_refs, raw_cases):
        for entry in collection:
            split = entry.get("split")
            scene = entry.get("scene_id")
            outlet = entry.get("outlet_id")
            if split == "dev":
                if _is_non_blank(scene):
                    dev_scenes.add(str(scene))
                if _is_non_blank(outlet):
                    dev_outlets.add(str(outlet))
            elif split == "held_out":
                if _is_non_blank(scene):
                    ho_scenes.add(str(scene))
                if _is_non_blank(outlet):
                    ho_outlets.add(str(outlet))

    for slot in raw_slots:
        split = slot.get("split")
        scene = slot.get("target_scene_id")
        outlet = slot.get("target_outlet_id")
        if split == "dev":
            if _is_non_blank(scene):
                dev_scenes.add(str(scene))
            if _is_non_blank(outlet):
                dev_outlets.add(str(outlet))
        elif split == "held_out":
            if _is_non_blank(scene):
                ho_scenes.add(str(scene))
            if _is_non_blank(outlet):
                ho_outlets.add(str(outlet))

    scene_violations = sorted(dev_scenes & ho_scenes)
    outlet_violations = sorted(dev_outlets & ho_outlets)
    for scene in scene_violations:
        _add_issue(
            issues,
            per_entity_msgs,
            category="scene_split_leakage",
            entity_type="manifest",
            entity_id=scene,
            split=None,
            rule_id=None,
            message=f"Scene '{scene}' appears in both dev and held_out splits.",
        )
    for outlet in outlet_violations:
        _add_issue(
            issues,
            per_entity_msgs,
            category="outlet_split_leakage",
            entity_type="manifest",
            entity_id=outlet,
            split=None,
            rule_id=None,
            message=f"Outlet '{outlet}' appears in both dev and held_out splits.",
        )

    # 3. Validate reference images first so case checks can inspect their readiness
    refs_by_id: dict[str, dict[str, Any]] = {}
    ref_valid_map: dict[str, bool] = {}
    hash_to_ids: dict[str, list[str]] = defaultdict(list)

    for ref in raw_refs:
        ref_id = str(ref.get("reference_image_id") or "<unknown_ref>")
        split = ref.get("split")
        refs_by_id[ref_id] = ref
        file_exists, readable, sha256, _w, _h, _mt, file_probs = _validate_asset_file(
            dataset_dir=resolved_dir,
            relative_path=ref.get("filename"),
            declared_media_type=ref.get("media_type"),
            declared_sha256=ref.get("sha256_hex"),
            declared_width=ref.get("width"),
            declared_height=ref.get("height"),
            settings=resolved_settings,
        )
        for cat, msg in file_probs:
            _add_issue(
                issues,
                per_entity_msgs,
                category=cat,
                entity_type="reference_image",
                entity_id=ref_id,
                split=split,
                rule_id="rule_reference_display_match",
                message=msg,
            )
        prov_ok, perm_ok, prov_probs = _check_provenance_and_permission(ref)
        for cat, msg in prov_probs:
            _add_issue(
                issues,
                per_entity_msgs,
                category=cat,
                entity_type="reference_image",
                entity_id=ref_id,
                split=split,
                rule_id="rule_reference_display_match",
                message=msg,
            )
        if readable and sha256 is not None:
            hash_to_ids[sha256].append(f"ref:{ref_id}")
        ref_valid_map[ref_id] = file_exists and readable and prov_ok and perm_ok and len(file_probs) == 0

    # 4. Validate images
    images_by_id: dict[str, dict[str, Any]] = {}
    image_record_map: dict[str, ImageIntakeRecord] = {}
    missing_prov_perm: list[str] = []
    invalid_images: list[str] = []
    missing_ann_entities: list[str] = []
    pending_ho_entities: list[str] = []
    unreconciled_entities: list[str] = []
    missing_refs: list[str] = []
    related_violations: list[str] = []

    raw_image_meta_by_id: dict[str, tuple[bool, bool, bool, bool]] = {}

    for img in raw_images:
        img_id = str(img.get("image_id") or "<unknown_image>")
        acq_id = img.get("acquisition_id")
        split = img.get("split")
        rule_id = img.get("rule_id")
        scene_id = img.get("scene_id")
        outlet_id = img.get("outlet_id")
        images_by_id[img_id] = img
        if split in _VALID_SPLITS:
            entity_split_lookup[img_id] = split

        if acq_id is not None:
            acq_key = str(acq_id)
            slot = slots_by_id.get(acq_key)
            if slot is None:
                _add_issue(
                    issues,
                    per_entity_msgs,
                    category="unknown_acquisition_id",
                    entity_type="image",
                    entity_id=img_id,
                    split=split,
                    rule_id=rule_id,
                    message=f"Image '{img_id}' references unknown acquisition_id '{acq_key}'.",
                )
            else:
                slot_claims[acq_key].append(img_id)
                if len(slot_claims[acq_key]) > 1:
                    _add_issue(
                        issues,
                        per_entity_msgs,
                        category="duplicate_acquisition_claim",
                        entity_type="image",
                        entity_id=img_id,
                        split=split,
                        rule_id=rule_id,
                        message=f"Acquisition slot '{acq_key}' is claimed by multiple images: {slot_claims[acq_key]}.",
                    )
                if slot.get("split") != split or slot.get("rule_id") != rule_id:
                    _add_issue(
                        issues,
                        per_entity_msgs,
                        category="unknown_acquisition_id",
                        entity_type="image",
                        entity_id=img_id,
                        split=split,
                        rule_id=rule_id,
                        message=(
                            f"Image '{img_id}' (split={split}, rule={rule_id}) does not match planned slot "
                            f"'{acq_key}' (split={slot.get('split')}, rule={slot.get('rule_id')})."
                        ),
                    )

        if split in _VALID_SPLITS and _is_non_blank(img.get("filename")):
            norm_name = str(img["filename"]).replace("\\", "/")
            if not norm_name.startswith(f"{split}/"):
                _add_issue(
                    issues,
                    per_entity_msgs,
                    category="related_split_violation",
                    entity_type="image",
                    entity_id=img_id,
                    split=split,
                    rule_id=rule_id,
                    message=f"Image '{img_id}' in split '{split}' must live under '{split}/', got '{norm_name}'.",
                )
                related_violations.append(img_id)

        file_exists, readable, sha256, w, h, media_type, file_probs = _validate_asset_file(
            dataset_dir=resolved_dir,
            relative_path=img.get("filename"),
            declared_media_type=img.get("media_type"),
            declared_sha256=img.get("sha256_hex"),
            declared_width=img.get("width"),
            declared_height=img.get("height"),
            settings=resolved_settings,
        )
        for cat, msg in file_probs:
            _add_issue(
                issues,
                per_entity_msgs,
                category=cat,
                entity_type="image",
                entity_id=img_id,
                split=split,
                rule_id=rule_id,
                message=msg,
            )
        if not file_exists or not readable or any(c in {"hash_mismatch", "dimension_mismatch", "media_type_mismatch"} for c, _ in file_probs):
            invalid_images.append(img_id)

        if readable and sha256 is not None:
            hash_to_ids[sha256].append(img_id)

        prov_ok, perm_ok, prov_probs = _check_provenance_and_permission(img)
        for cat, msg in prov_probs:
            _add_issue(
                issues,
                per_entity_msgs,
                category=cat,
                entity_type="image",
                entity_id=img_id,
                split=split,
                rule_id=rule_id,
                message=msg,
            )
        if not prov_ok or not perm_ok:
            missing_prov_perm.append(img_id)

        ann_ok, ann_submitted, ann_reconciled, ann_probs = _check_annotation_integrity(
            entry=img,
            split=split,
            review_methodology=resolved_methodology,
        )
        for cat, msg in ann_probs:
            _add_issue(
                issues,
                per_entity_msgs,
                category=cat,
                entity_type="image",
                entity_id=img_id,
                split=split,
                rule_id=rule_id,
                message=msg,
            )
            if cat in {"missing_annotation", "missing_first_annotator", "missing_second_annotator"}:
                if img_id not in missing_ann_entities:
                    missing_ann_entities.append(img_id)
            elif cat == "pending_held_out_reconciliation":
                if img_id not in pending_ho_entities:
                    pending_ho_entities.append(img_id)
            elif cat in {"unreconciled_disagreement", "annotation_overwritten_or_mismatch"}:
                if img_id not in unreconciled_entities:
                    unreconciled_entities.append(img_id)

        raw_image_meta_by_id[img_id] = (file_exists and readable, ann_ok, ann_submitted, ann_reconciled)

        img_issues = list(per_entity_msgs.get(f"image:{img_id}", []))
        image_record_map[img_id] = ImageIntakeRecord(
            image_id=img_id,
            acquisition_id=str(acq_id) if acq_id is not None else None,
            filename=str(img.get("filename") or ""),
            split=split,
            rule_id=rule_id,
            image_type=img.get("image_type"),
            scene_id=scene_id,
            outlet_id=outlet_id,
            file_exists=file_exists,
            readable=readable,
            sha256_hex=sha256,
            width=w,
            height=h,
            media_type=media_type,
            provenance_valid=prov_ok,
            permission_valid=perm_ok,
            is_duplicate_hash=False,
            is_duplicate_submission=bool(img.get("is_duplicate_submission", False)),
            annotation_valid=ann_ok,
            lifecycle_stage="needed",  # Updated once duplicate & ref checks finish
            issues=img_issues,
        )

    # 5. Check related-image split consistency
    for img in raw_images:
        img_id = str(img.get("image_id") or "")
        img_split = img.get("split")
        for rel_id in list(img.get("related_image_ids") or []):
            rel_split = entity_split_lookup.get(str(rel_id))
            if rel_split is not None and img_split is not None and rel_split != img_split:
                _add_issue(
                    issues,
                    per_entity_msgs,
                    category="related_split_violation",
                    entity_type="image",
                    entity_id=img_id,
                    split=img_split,
                    rule_id=img.get("rule_id"),
                    message=f"Related image '{rel_id}' ({rel_split}) crosses split boundary with '{img_id}' ({img_split}).",
                )
                related_violations.append(img_id)
                image_record_map[img_id].issues.append(
                    f"Related image '{rel_id}' belongs to split '{rel_split}'."
                )

        dup_target = img.get("duplicate_of_image_id")
        if _is_non_blank(dup_target):
            target_split = entity_split_lookup.get(str(dup_target))
            if target_split is not None and img_split is not None and target_split != img_split:
                _add_issue(
                    issues,
                    per_entity_msgs,
                    category="related_split_violation",
                    entity_type="image",
                    entity_id=img_id,
                    split=img_split,
                    rule_id=img.get("rule_id"),
                    message=f"Duplicate target '{dup_target}' ({target_split}) crosses split boundary with '{img_id}' ({img_split}).",
                )
                related_violations.append(img_id)

        # Reference requirement on image itself when applicable
        if img.get("rule_id") == "rule_reference_display_match":
            img_ref_id = img.get("reference_image_id")
            if _is_non_blank(img_ref_id):
                ref_key = str(img_ref_id)
                ref_entry = refs_by_id.get(ref_key)
                if ref_entry is None:
                    missing_refs.append(img_id)
                    _add_issue(
                        issues,
                        per_entity_msgs,
                        category="missing_reference_baseline",
                        entity_type="image",
                        entity_id=img_id,
                        split=img_split,
                        rule_id=img.get("rule_id"),
                        message=f"Image '{img_id}' references unknown reference_image_id '{ref_key}'.",
                    )
                else:
                    if ref_entry.get("split") != img_split:
                        _add_issue(
                            issues,
                            per_entity_msgs,
                            category="reference_split_violation",
                            entity_type="image",
                            entity_id=img_id,
                            split=img_split,
                            rule_id=img.get("rule_id"),
                            message=(
                                f"Image '{img_id}' ({img_split}) cannot pair with reference_image "
                                f"'{ref_key}' from split '{ref_entry.get('split')}'."
                            ),
                        )
                    if not ref_valid_map.get(ref_key, False):
                        missing_refs.append(img_id)
                        _add_issue(
                            issues,
                            per_entity_msgs,
                            category="missing_reference_baseline",
                            entity_type="image",
                            entity_id=img_id,
                            split=img_split,
                            rule_id=img.get("rule_id"),
                            message=f"Reference baseline '{ref_key}' for image '{img_id}' failed file, provenance, or permission validation.",
                        )
            else:
                has_case_ref = any(
                    img_id in (c.get("evidence_image_ids") or [])
                    and _is_non_blank(c.get("reference_image_id"))
                    for c in raw_cases
                )
                if not has_case_ref:
                    missing_refs.append(img_id)
                    _add_issue(
                        issues,
                        per_entity_msgs,
                        category="missing_reference_baseline",
                        entity_type="image",
                        entity_id=img_id,
                        split=img_split,
                        rule_id=img.get("rule_id"),
                        message=f"Image '{img_id}' for rule_reference_display_match is missing an approved reference_image_id.",
                    )

    # 6. Duplicate SHA-256 hash detection
    duplicate_groups: list[DuplicateHashGroup] = []
    duplicate_img_ids: set[str] = set()
    non_primary_duplicate_ids: set[str] = set()

    for sha256, ids in sorted(hash_to_ids.items()):
        if len(ids) <= 1:
            continue
        tracked: list[str] = []
        untracked: list[str] = []
        plain_img_ids = [item for item in ids if not item.startswith("ref:")]
        for idx, item_id in enumerate(plain_img_ids):
            duplicate_img_ids.add(item_id)
            rec = image_record_map.get(item_id)
            if rec is not None:
                rec.is_duplicate_hash = True
            if idx > 0:
                non_primary_duplicate_ids.add(item_id)
            if bool(images_by_id.get(item_id, {}).get("is_duplicate_submission")):
                tracked.append(item_id)
            else:
                untracked.append(item_id)

        # Reference duplicates also flagged if multiple files share hash
        for ref_item in [item for item in ids if item.startswith("ref:")]:
            untracked.append(ref_item)

        duplicate_groups.append(
            DuplicateHashGroup(
                sha256_hex=sha256,
                image_ids=ids,
                tracked_duplicate_ids=tracked,
                untracked_duplicate_ids=untracked,
            )
        )
        # Emit issue whenever any duplicate hash exists (severity=warning if explicitly tracked, error if untracked)
        has_untracked = bool(untracked)
        severity: Literal["error", "warning"] = "error" if has_untracked else "warning"
        for item_id in ids:
            clean_id = item_id.removeprefix("ref:")
            etype: Literal["image", "reference_image"] = (
                "reference_image" if item_id.startswith("ref:") else "image"
            )
            msg = (
                f"Duplicate SHA-256 hash '{sha256[:12]}...' shared with {ids} "
                f"({'tracked duplicate submission' if not has_untracked else 'untracked duplicate asset'})."
            )
            _add_issue(
                issues,
                per_entity_msgs,
                category="duplicate_hash",
                entity_type=etype,
                entity_id=clean_id,
                split=entity_split_lookup.get(clean_id),
                rule_id=images_by_id.get(clean_id, {}).get("rule_id"),
                message=msg,
                severity=severity,
            )
            if etype == "image" and clean_id in image_record_map:
                image_record_map[clean_id].issues.append(msg)

    # Compute final lifecycle stage per image
    img_lifecycle = LifecycleCounts()
    for img_id, rec in image_record_map.items():
        readable, ann_ok, ann_submitted, ann_reconciled = raw_image_meta_by_id[img_id]
        has_split_issue = (
            (rec.scene_id in scene_violations)
            or (rec.outlet_id in outlet_violations)
            or (img_id in related_violations)
        )
        has_untracked_dup = any(
            img_id in grp.untracked_duplicate_ids for grp in duplicate_groups
        )
        asset_clean = (
            rec.file_exists
            and rec.readable
            and rec.provenance_valid
            and rec.permission_valid
            and not has_split_issue
            and not has_untracked_dup
            and img_id not in missing_refs
            and not any(
                token in m.lower()
                for m in rec.issues
                for token in ("mismatch", "acquisition", "reference_image")
            )
        )
        if not (rec.file_exists and rec.readable):
            stage: LifecycleStage = "needed"
        elif rec.split == "held_out":
            single_ho_ready = (
                resolved_methodology == "single_reviewer"
                and images_by_id[img_id].get("annotation_status") == "annotated_single"
            )
            if asset_clean and ann_ok and (ann_reconciled or single_ho_ready):
                stage = "evaluation_ready"
            elif ann_reconciled and ann_ok:
                stage = "reconciled"
            elif ann_submitted:
                stage = "annotated"
            else:
                stage = "collected"
        else:
            if asset_clean and ann_ok:
                stage = "evaluation_ready"
            elif ann_ok or ann_submitted:
                stage = "annotated"
            else:
                stage = "collected"

        rec.lifecycle_stage = stage
        setattr(img_lifecycle, stage, getattr(img_lifecycle, stage) + 1)

    # 7. Validate test cases (evidence, references, annotations, readiness)
    case_records: list[CaseIntakeRecord] = []
    case_lifecycle = LifecycleCounts()
    eval_ready_cases: list[str] = []

    for case in raw_cases:
        case_id = str(case.get("case_id") or "<unknown_case>")
        split = case.get("split")
        rule_id = case.get("rule_id")
        scene_id = case.get("scene_id")
        outlet_id = case.get("outlet_id")
        ev_ids = [str(item) for item in (case.get("evidence_image_ids") or [])]
        ref_id = case.get("reference_image_id")
        ref_required = bool(case.get("reference_image_required", False)) or (
            rule_id == "rule_reference_display_match"
        )

        case_issues: list[str] = []
        evidence_readable = bool(ev_ids)
        evidence_ready = bool(ev_ids)

        if not ev_ids:
            msg = f"Case '{case_id}' has no evidence_image_ids."
            case_issues.append(msg)
            _add_issue(
                issues,
                per_entity_msgs,
                category="missing_image",
                entity_type="case",
                entity_id=case_id,
                split=split,
                rule_id=rule_id,
                message=msg,
            )

        for ev_id in ev_ids:
            img_rec = image_record_map.get(ev_id)
            if img_rec is None:
                evidence_readable = False
                evidence_ready = False
                msg = f"Case '{case_id}' references unknown evidence_image_id '{ev_id}'."
                case_issues.append(msg)
                _add_issue(
                    issues,
                    per_entity_msgs,
                    category="missing_image",
                    entity_type="case",
                    entity_id=case_id,
                    split=split,
                    rule_id=rule_id,
                    message=msg,
                )
                continue
            if img_rec.split != split:
                evidence_ready = False
                msg = f"Case '{case_id}' ({split}) references image '{ev_id}' from split '{img_rec.split}'."
                case_issues.append(msg)
                _add_issue(
                    issues,
                    per_entity_msgs,
                    category="related_split_violation",
                    entity_type="case",
                    entity_id=case_id,
                    split=split,
                    rule_id=rule_id,
                    message=msg,
                )
                related_violations.append(case_id)
            if not (img_rec.file_exists and img_rec.readable):
                evidence_readable = False
                evidence_ready = False
                case_issues.append(f"Evidence image '{ev_id}' is missing or unreadable.")
            elif img_rec.lifecycle_stage != "evaluation_ready":
                evidence_ready = False
                case_issues.append(f"Evidence image '{ev_id}' is not evaluation_ready ({img_rec.lifecycle_stage}).")

        ref_ready = True
        if ref_required and not _is_non_blank(ref_id):
            ref_ready = False
            msg = f"Case '{case_id}' requires an approved reference_image_id for rule '{rule_id}'."
            case_issues.append(msg)
            missing_refs.append(case_id)
            _add_issue(
                issues,
                per_entity_msgs,
                category="missing_reference_baseline",
                entity_type="case",
                entity_id=case_id,
                split=split,
                rule_id=rule_id,
                message=msg,
            )
        elif _is_non_blank(ref_id):
            ref_key = str(ref_id)
            ref_entry = refs_by_id.get(ref_key)
            if ref_entry is None:
                ref_ready = False
                msg = f"Case '{case_id}' references unknown reference_image_id '{ref_key}'."
                case_issues.append(msg)
                missing_refs.append(case_id)
                _add_issue(
                    issues,
                    per_entity_msgs,
                    category="missing_reference_baseline",
                    entity_type="case",
                    entity_id=case_id,
                    split=split,
                    rule_id=rule_id,
                    message=msg,
                )
            else:
                if ref_entry.get("split") != split:
                    ref_ready = False
                    msg = f"Case '{case_id}' ({split}) cannot use reference_image '{ref_key}' from split '{ref_entry.get('split')}'."
                    case_issues.append(msg)
                    _add_issue(
                        issues,
                        per_entity_msgs,
                        category="reference_split_violation",
                        entity_type="case",
                        entity_id=case_id,
                        split=split,
                        rule_id=rule_id,
                        message=msg,
                    )
                if not ref_valid_map.get(ref_key, False):
                    ref_ready = False
                    msg = f"Reference baseline '{ref_key}' failed file, provenance, or permission validation."
                    case_issues.append(msg)
                    missing_refs.append(case_id)
                    _add_issue(
                        issues,
                        per_entity_msgs,
                        category="missing_reference_baseline",
                        entity_type="case",
                        entity_id=case_id,
                        split=split,
                        rule_id=rule_id,
                        message=msg,
                    )

        ann_ok, ann_submitted, ann_reconciled, ann_probs = _check_annotation_integrity(
            entry=case,
            split=split,
            review_methodology=resolved_methodology,
        )
        for cat, msg in ann_probs:
            case_issues.append(msg)
            _add_issue(
                issues,
                per_entity_msgs,
                category=cat,
                entity_type="case",
                entity_id=case_id,
                split=split,
                rule_id=rule_id,
                message=msg,
            )
            if cat in {"missing_annotation", "missing_first_annotator", "missing_second_annotator"}:
                if case_id not in missing_ann_entities:
                    missing_ann_entities.append(case_id)
            elif cat == "pending_held_out_reconciliation":
                if case_id not in pending_ho_entities:
                    pending_ho_entities.append(case_id)
            elif cat in {"unreconciled_disagreement", "annotation_overwritten_or_mismatch"}:
                if case_id not in unreconciled_entities:
                    unreconciled_entities.append(case_id)

        has_split_issue = (
            (scene_id in scene_violations)
            or (outlet_id in outlet_violations)
            or (case_id in related_violations)
        )
        single_case_ho_ready = (
            split == "held_out"
            and resolved_methodology == "single_reviewer"
            and case.get("annotation_status") == "annotated_single"
        )
        is_ready = evidence_ready and ref_ready and ann_ok and not has_split_issue and (
            split == "dev" or ann_reconciled or single_case_ho_ready
        )
        if not evidence_readable:
            c_stage: LifecycleStage = "needed"
        elif is_ready:
            c_stage = "evaluation_ready"
        elif split == "held_out" and ann_reconciled:
            c_stage = "reconciled"
        elif ann_submitted:
            c_stage = "annotated"
        else:
            c_stage = "collected"

        setattr(case_lifecycle, c_stage, getattr(case_lifecycle, c_stage) + 1)
        if is_ready:
            eval_ready_cases.append(case_id)

        case_records.append(
            CaseIntakeRecord(
                case_id=case_id,
                split=split,
                rule_id=rule_id,
                scene_id=scene_id,
                outlet_id=outlet_id,
                evidence_image_ids=ev_ids,
                reference_image_id=str(ref_id) if ref_id is not None else None,
                lifecycle_stage=c_stage,
                evaluation_ready=is_ready,
                issues=case_issues,
            )
        )

    # 8. Check planned slots vs collected counts (never count needed slots as collected)
    planned_by_rs: dict[tuple[str, str], int] = defaultdict(int)
    collected_by_rs: dict[tuple[str, str], int] = defaultdict(int)
    needed_slots_count = 0
    collected_planned_count = 0

    for slot in raw_slots:
        rule_id = str(slot.get("rule_id") or "")
        split = str(slot.get("split") or "")
        acq_id = str(slot.get("acquisition_id") or "")
        if split in _VALID_SPLITS and rule_id:
            planned_by_rs[(rule_id, split)] += 1
        claimed_ids = slot_claims.get(acq_id, [])
        claimed_valid = any(
            image_record_map[cid].file_exists and image_record_map[cid].readable
            for cid in claimed_ids
            if cid in image_record_map
        )
        if slot.get("collection_status") == "collected" and not claimed_valid:
            _add_issue(
                issues,
                per_entity_msgs,
                category="missing_image",
                entity_type="slot",
                entity_id=acq_id,
                split=split,
                rule_id=rule_id,
                message=f"Planned slot '{acq_id}' is marked collected but has no valid image file.",
            )
        if claimed_valid:
            collected_planned_count += 1
            if split in _VALID_SPLITS and rule_id:
                collected_by_rs[(rule_id, split)] += 1
        else:
            needed_slots_count += 1
            img_lifecycle.needed += 1

    missing_summary: list[MissingByRuleSplit] = []
    if raw_slots:
        planned_image_count = len(raw_slots)
        for (rule_id, split), planned_cnt in sorted(planned_by_rs.items(), key=lambda x: (x[0][1], x[0][0])):
            col_cnt = collected_by_rs.get((rule_id, split), 0)
            missing_summary.append(
                MissingByRuleSplit(
                    rule_id=rule_id,
                    split=split,  # type: ignore[arg-type]
                    planned_count=planned_cnt,
                    collected_count=col_cnt,
                    needed_count=max(0, planned_cnt - col_cnt),
                )
            )
        remaining_needed_count = sum(item.needed_count for item in missing_summary)
    else:
        # Backward compatibility when only missing_assets[] gaps are declared
        planned_image_count = sum(int(gap.get("needed_count", 0)) for gap in raw_missing_gaps)
        remaining_needed_count = planned_image_count
        for gap in raw_missing_gaps:
            r_id = str(gap.get("rule_id") or "")
            sp = str(gap.get("split") or "")
            needed_cnt = int(gap.get("needed_count", 0))
            if sp in _VALID_SPLITS and r_id:
                missing_summary.append(
                    MissingByRuleSplit(
                        rule_id=r_id,
                        split=sp,  # type: ignore[arg-type]
                        planned_count=needed_cnt,
                        collected_count=0,
                        needed_count=needed_cnt,
                    )
                )
        img_lifecycle.needed += remaining_needed_count

    readable_images = [r for r in image_record_map.values() if r.file_exists and r.readable]
    actual_collected_image_count = len(readable_images)
    existing_synthetic_seed_count = sum(1 for r in readable_images if r.image_type == "synthetic")
    independent_collected_image_count = sum(
        1 for r in readable_images if r.image_id not in non_primary_duplicate_ids
    )

    blocking_errors = [item for item in issues if item.severity == "error"]

    return Batch2IntakeReport(
        generated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        dataset_dir=str(resolved_dir),
        manifest_path=str(resolved_manifest),
        dataset_version=raw_data.get("dataset_version"),
        dataset_status=raw_data.get("dataset_status"),
        review_methodology=resolved_methodology,
        planned_image_count=planned_image_count,
        actual_collected_image_count=actual_collected_image_count,
        collected_from_planned_count=collected_planned_count,
        existing_synthetic_seed_count=existing_synthetic_seed_count,
        independent_collected_image_count=independent_collected_image_count,
        remaining_needed_count=remaining_needed_count,
        missing_assets_by_rule_split=missing_summary,
        invalid_or_unreadable_images=invalid_images,
        missing_provenance_or_permission=missing_prov_perm,
        duplicate_hashes=duplicate_groups,
        scene_split_violations=scene_violations,
        outlet_split_violations=outlet_violations,
        related_split_violations=sorted(set(related_violations)),
        missing_reference_baselines=sorted(set(missing_refs)),
        missing_annotations=missing_ann_entities,
        pending_held_out_reconciliation=pending_ho_entities,
        unreconciled_disagreements=unreconciled_entities,
        evaluation_ready_cases=eval_ready_cases,
        evaluation_ready_case_count=len(eval_ready_cases),
        total_case_count=len(case_records),
        image_lifecycle_counts=img_lifecycle,
        case_lifecycle_counts=case_lifecycle,
        image_records=list(image_record_map.values()),
        case_records=case_records,
        issues=issues,
        integrity_passed=len(blocking_errors) == 0,
    )


def write_intake_report(report: Batch2IntakeReport, output_dir: Path) -> Path:
    """Persist the intake validation report JSON inside `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / DEFAULT_INTAKE_REPORT_FILENAME
    out_path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return out_path


def format_intake_summary(report: Batch2IntakeReport) -> str:
    """Render a concise human-readable intake validation summary."""
    lines = [
        f"Dataset: {report.dataset_version} ({report.dataset_status})",
        f"Planned additional images: {report.planned_image_count}",
        (
            f"Actual collected images on disk: {report.actual_collected_image_count} "
            f"(synthetic_seed={report.existing_synthetic_seed_count}, "
            f"collected_from_planned={report.collected_from_planned_count}, "
            f"independent={report.independent_collected_image_count})"
        ),
        f"Remaining needed images: {report.remaining_needed_count}",
        (
            "Image lifecycle -> "
            f"needed={report.image_lifecycle_counts.needed}, "
            f"collected={report.image_lifecycle_counts.collected}, "
            f"annotated={report.image_lifecycle_counts.annotated}, "
            f"reconciled={report.image_lifecycle_counts.reconciled}, "
            f"evaluation_ready={report.image_lifecycle_counts.evaluation_ready}"
        ),
        f"Evaluation-ready cases: {report.evaluation_ready_case_count}/{report.total_case_count}",
        (
            "Validation findings -> "
            f"invalid_or_unreadable={len(report.invalid_or_unreadable_images)}, "
            f"missing_provenance_or_permission={len(report.missing_provenance_or_permission)}, "
            f"duplicate_hashes={len(report.duplicate_hashes)}, "
            f"scene_split_violations={len(report.scene_split_violations)}, "
            f"outlet_split_violations={len(report.outlet_split_violations)}, "
            f"missing_reference_baselines={len(report.missing_reference_baselines)}, "
            f"missing_annotations={len(report.missing_annotations)}, "
            f"pending_held_out_reconciliation={len(report.pending_held_out_reconciliation)}, "
            f"unreconciled_disagreements={len(report.unreconciled_disagreements)}"
        ),
        f"Integrity passed (present assets/metadata): {report.integrity_passed}",
    ]
    if report.missing_assets_by_rule_split:
        lines.append("Missing assets by rule and split:")
        for gap in report.missing_assets_by_rule_split:
            lines.append(
                f"  - {gap.split} | {gap.rule_id}: "
                f"collected={gap.collected_count}/{gap.planned_count}, needed={gap.needed_count}"
            )
    return "\n".join(lines)
