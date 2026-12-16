"""Reusable local intake, validation, mapping, and reconciliation for private dealership datasets.

Designed to ingest an external ZIP archive containing `manifest.csv` and JPEG/PNG images plus an
optional requirements `.xlsx` workbook into an isolated private directory outside any Git
worktree. Never uploads private files or PII, never supplies raw source labels/notes to models,
and never equates raw image labels or quality flags with verified rule compliance.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
from typing import Any, Literal, Sequence
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image, ImageDraw, ImageOps
from pydantic import BaseModel, Field

from auditra.config import BACKEND_DIR, Settings, get_settings
from auditra.services.image_validation import ImageValidationError, validate_image_bytes
from auditra.vision.contracts import ProposedOutcome
from auditra.vision.quality import DEFAULT_MAX_IMAGE_PIXELS, assess_image_quality
from auditra.vision.rules import get_pilot_rule, list_pilot_rules

DEFAULT_PILOT_MANIFEST_PATH = BACKEND_DIR / "evaluation" / "batch2_pilot" / "manifest.json"
DEFAULT_SUBSET_TARGET = 84
DEFAULT_MAX_ARCHIVE_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
DEFAULT_DHASH_THRESHOLD = 6

CATEGORY_MAPPING_SPEC: dict[str, dict[str, Any]] = {
    "signage": {
        "primary_rule_id": "rule_promo_signage_visible",
        "candidate_rule_ids": [
            "rule_promo_signage_visible",
            "rule_promotional_material_present",
        ],
        "support_status": "mappable_requires_human_annotation",
        "rationale": (
            "Showroom signage photographs can directly evidence promotional/brand signage "
            "visibility and collateral placement where captured in frame."
        ),
        "xlsx_keywords": ("signage", "fascia", "pylon", "directional", "brand"),
    },
    "interior_showroom": {
        "primary_rule_id": "rule_inspection_area_clean",
        "candidate_rule_ids": [
            "rule_inspection_area_clean",
            "rule_counter_unobstructed",
            "rule_product_display_organized",
            "rule_promotional_material_present",
        ],
        "support_status": "mappable_requires_human_annotation",
        "rationale": (
            "Interior showroom views commonly show floor cleanliness/hygiene, reception "
            "counters, brochure/standee material, or showroom display organization; each "
            "candidate rule must be human-scoped per photo."
        ),
        "xlsx_keywords": ("interior", "floor", "glass", "lighting", "standee", "clean"),
    },
    "customer_area": {
        "primary_rule_id": "rule_inspection_area_clean",
        "candidate_rule_ids": [
            "rule_inspection_area_clean",
            "rule_counter_unobstructed",
            "rule_promotional_material_present",
        ],
        "support_status": "mappable_requires_human_annotation",
        "rationale": (
            "Customer lounge and reception photographs can support hygiene/housekeeping, "
            "counter approach clearance, and promotional collateral presence checks."
        ),
        "xlsx_keywords": ("customer", "lounge", "reception", "seating", "brochure", "washroom"),
    },
    "display_vehicle": {
        "primary_rule_id": "rule_product_display_organized",
        "candidate_rule_ids": [
            "rule_product_display_organized",
            "rule_inspection_area_clean",
        ],
        "support_status": "partial_domain_adaptation_needed",
        "rationale": (
            "Display-vehicle bay photographs show showroom presentation and bay floor hygiene, "
            "but pilot wording references retail/electronics display shelves and "
            "rule_reference_display_match lacks approved reference images; human scoping needed."
        ),
        "xlsx_keywords": ("display", "vehicle", "bonnet", "placard", "merchandising"),
    },
    "exterior_showroom": {
        "primary_rule_id": "rule_promo_signage_visible",
        "candidate_rule_ids": [
            "rule_promo_signage_visible",
            "rule_inspection_area_clean",
        ],
        "support_status": "partial_view_conditional",
        "rationale": (
            "Exterior facade photos may show main fascia signage or entrance housekeeping "
            "depending on framing; insufficient indoor counter/display proof."
        ),
        "xlsx_keywords": ("exterior", "facade", "entrance", "elevation", "board"),
    },
    "delivery_vehicle": {
        "primary_rule_id": None,
        "candidate_rule_ids": [],
        "support_status": "unmatched_out_of_pilot_scope",
        "rationale": (
            "Automotive delivery bay/vehicle photographs do not automatically prove "
            "electronics/retail showroom counter or indoor display rules; deferred to Batch 3."
        ),
        "xlsx_keywords": ("delivery", "handover", "bay", "unveiling"),
    },
    "parking": {
        "primary_rule_id": None,
        "candidate_rule_ids": [],
        "support_status": "unmatched_out_of_pilot_scope",
        "rationale": (
            "Exterior customer/valet parking photos fall outside the six Batch 2 retail/showroom "
            "pilot rules and are retained as unmatched inventory for Batch 3."
        ),
        "xlsx_keywords": ("parking", "valet", "lot", "traffic", "bay"),
    },
}

COVERAGE_SCENARIO_COLUMNS: tuple[str, ...] = (
    "compliant",
    "non_compliant",
    "uncertain_or_insufficient",
    "low_light",
    "blurry",
    "cropped",
    "missing_view",
    "reference_comparison",
    "duplicate",
    "corrected_pair",
)

_BLINDED_CSV_HEADER: tuple[str, ...] = (
    "case_id",
    "split",
    "pseudo_image_id",
    "pseudo_outlet_id",
    "pseudo_scene_id",
    "relative_image_path",
    "category",
    "candidate_rule_ids",
    "recommended_rule_id",
    "required_view",
    "annotator_id",
    "expected_outcome",
    "target_visibility",
    "supporting_evidence",
    "known_visual_limitations",
)


class XlsxRequirementRow(BaseModel):
    """Sanitized workbook requirement row used only for domain traceability."""

    trace_id: str
    section: str
    requirement: str
    matched_pilot_rules: list[str] = Field(default_factory=list)


class NearDuplicatePair(BaseModel):
    """Pair of visually near-identical images identified via perceptual dHash."""

    image_id_a: str
    image_id_b: str
    split_a: str
    split_b: str
    cross_split: bool
    hamming_distance: int


class CoverageMatrixCell(BaseModel):
    """Per-rule x split candidate and scenario coverage accounting."""

    rule_id: str
    split: Literal["dev", "held_out"]
    planned_slots: int
    synthetic_dev_seed_count: int = 0
    candidate_real_image_count: int = 0
    annotated_case_count: int = 0
    reconciled_case_count: int = 0
    missing_reference_baselines: int = 0
    scenario_support: dict[str, int] = Field(default_factory=dict)
    reassessment_status: str
    gaps: list[str] = Field(default_factory=list)


class SlotReassessmentSummary(BaseModel):
    """Honest reassessment of the 75 planned Batch 2 acquisition slots."""

    total_planned_slots: int
    slots_filled_now: int
    slots_candidate_pending_human_annotation: int
    slots_blocked_missing_reference_or_mismatch: int
    slots_unmatched_outside_pilot_rules: int
    rationale: str


class MahindraIntakeReport(BaseModel):
    """Sanitized aggregate report safe for engineering logs (never includes raw PII/notes)."""

    generated_at: str
    dataset_version: str
    dry_run: bool
    permission_status: str
    total_archive_entries: int
    csv_row_count: int
    valid_image_count: int
    invalid_or_unreadable_count: int
    orphan_archive_images: int
    missing_archive_images: int
    unique_sha256_count: int
    exact_duplicate_groups: int
    near_duplicate_pair_count: int
    cross_split_exact_leakage: bool
    cross_split_near_duplicate_count: int
    split_counts: dict[str, int]
    outlet_image_counts: dict[str, int]
    category_counts: dict[str, int]
    source_label_counts: dict[str, int]
    source_label_vs_gemini_agreement_count: int
    source_agreement_note: str
    dimensions_summary: dict[str, int]
    exif_present_count: int
    source_lighting_populated_count: int
    subset_selected_count: int
    reserve_inventory_count: int
    unmatched_category_count: int
    dev_quality_diagnostics: dict[str, Any]
    xlsx_traceability_count: int
    slot_reassessment: SlotReassessmentSummary
    coverage_matrix: list[CoverageMatrixCell]
    near_duplicate_pairs: list[NearDuplicatePair] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class _ParsedArchiveImage:
    row_index: int
    pseudo_image_id: str
    pseudo_outlet_id: str
    pseudo_scene_id: str
    split: Literal["dev", "held_out"]
    selection_role: Literal["eval_subset", "reserve", "unmatched"]
    category: str
    candidate_rule_ids: tuple[str, ...]
    primary_rule_id: str | None
    mapping_status: str
    raw_file_member: str
    relative_eval_path: str
    sha256_hex: str
    dhash_int: int
    byte_size: int
    width: int
    height: int
    media_type: str
    exif_orientation_present: bool
    source_lighting_present: bool
    raw_label: str
    raw_gemini_status: str
    raw_agreement: bool
    raw_dealership_code: str
    raw_dealership_name: str
    raw_captured_at: str


def _validate_archive_member_path(member_name: str) -> PurePosixPath:
    if "\x00" in member_name:
        raise ValueError(f"Null byte in archive member: {member_name!r}")
    normalized = member_name.replace("\\", "/")
    posix = PurePosixPath(normalized)
    if posix.is_absolute() or (len(normalized) >= 2 and normalized[1] == ":"):
        raise ValueError(f"Absolute or drive path disallowed in archive: {member_name}")
    if ".." in posix.parts:
        raise ValueError(f"Parent traversal '..' disallowed in archive: {member_name}")
    return posix


def _compute_dhash_64(image: Image.Image) -> int:
    """Compute a deterministic 64-bit difference hash on the EXIF-oriented grayscale image."""
    oriented = ImageOps.exif_transpose(image).convert("L")
    resized = oriented.resize((9, 8), Image.Resampling.BILINEAR)
    pixels_fn = getattr(resized, "get_flattened_data", resized.getdata)
    pixels = list(pixels_fn())
    bits = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if pixels[offset + col] < pixels[offset + col + 1] else 0)
    return bits


def _hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _col_letters_from_ref(cell_ref: str) -> str:
    return "".join(ch for ch in cell_ref if ch.isalpha()).upper()


def _parse_xlsx_requirements(xlsx_path: Path | None) -> list[XlsxRequirementRow]:
    if xlsx_path is None:
        return []
    if not xlsx_path.is_file():
        raise FileNotFoundError(f"Requirements workbook not found: {xlsx_path}")

    with zipfile.ZipFile(xlsx_path, "r") as zf:
        for name in zf.namelist():
            _validate_archive_member_path(name)

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root:
                text_parts = [elem.text or "" for elem in si.iter() if elem.tag.endswith("}t")]
                shared_strings.append("".join(text_parts).strip())

        sheet_names = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet"))
        if not sheet_names:
            return []
        sheet_root = ET.fromstring(zf.read(sheet_names[0]))

    rows_with_cols: list[tuple[int, dict[str, str]]] = []
    for row_idx_seq, row_elem in enumerate(sheet_root.iter(), start=1):
        if not row_elem.tag.endswith("}row"):
            continue
        rnum = int(row_elem.attrib.get("r") or row_idx_seq)
        col_map: dict[str, str] = {}
        ordered_vals: list[str] = []
        for col_pos, cell_elem in enumerate(row_elem, start=1):
            if not cell_elem.tag.endswith("}c"):
                continue
            col_key = _col_letters_from_ref(cell_elem.attrib.get("r", "")) or f"C{col_pos}"
            cell_type = cell_elem.attrib.get("t", "")
            val_elem = next((c for c in cell_elem if c.tag.endswith("}v")), None)
            if val_elem is None or val_elem.text is None:
                is_elem = next((c for c in cell_elem if c.tag.endswith("}is")), None)
                text_val = (
                    "".join(t.text or "" for t in is_elem.iter() if t.tag.endswith("}t")).strip()
                    if is_elem is not None
                    else ""
                )
                col_map[col_key] = text_val
                ordered_vals.append(text_val)
                continue
            raw_val = val_elem.text.strip()
            if cell_type == "s" and raw_val.isdigit():
                idx = int(raw_val)
                text_val = shared_strings[idx] if idx < len(shared_strings) else raw_val
            else:
                text_val = raw_val
            col_map[col_key] = text_val
            ordered_vals.append(text_val)
        if any(v.strip() for v in ordered_vals):
            rows_with_cols.append((rnum, col_map))

    if not rows_with_cols:
        return []

    first_row_map = rows_with_cols[0][1]
    header_lookup = {v.strip().lower(): col for col, v in first_row_map.items() if v.strip()}
    structured_audit_headers = bool(
        {"audit questions", "focus area", "photo label"} & set(header_lookup.keys())
    )

    parsed: list[XlsxRequirementRow] = []
    if structured_audit_headers:
        group_col = header_lookup.get("group", "B")
        focus_col = header_lookup.get("focus area", "D")
        norms_col = header_lookup.get("norms for audit", "E")
        question_col = header_lookup.get("audit questions", "G")
        answer_col = header_lookup.get("answer type", "H")
        photo_col = header_lookup.get("photo label", "I")

        cur_group = ""
        cur_focus = ""
        cur_norm = ""
        for rnum, col_map in rows_with_cols[1:]:
            if col_map.get(group_col, "").strip():
                cur_group = col_map[group_col].strip()
            if col_map.get(focus_col, "").strip():
                cur_focus = col_map[focus_col].strip()
            if col_map.get(norms_col, "").strip():
                cur_norm = col_map[norms_col].strip()

            question = " ".join(col_map.get(question_col, "").split())
            ans_type = col_map.get(answer_col, "").strip()
            photo_label = " ".join(col_map.get(photo_col, "").split())
            section = " > ".join(part for part in (cur_group, cur_focus) if part) or "General"
            detail_parts = [part for part in (question, f"Photo: {photo_label}" if photo_label else "", f"Answer: {ans_type}" if ans_type else "") if part]
            if not detail_parts and cur_norm:
                detail_parts.append(cur_norm)
            joined = " | ".join(detail_parts)
            if not joined:
                continue
            lowered = f"{section} {joined}".lower()
            matched_rules: list[str] = []
            for _cat, spec in CATEGORY_MAPPING_SPEC.items():
                if any(kw in lowered for kw in spec["xlsx_keywords"]):
                    for rule_id in spec["candidate_rule_ids"]:
                        if rule_id not in matched_rules:
                            matched_rules.append(rule_id)
            parsed.append(
                XlsxRequirementRow(
                    trace_id=f"xlsx_row_{rnum:03d}",
                    section=section[:160],
                    requirement=joined[:240],
                    matched_pilot_rules=matched_rules,
                )
            )
        return parsed

    current_section = "General"
    for row_idx, (_rnum, col_map) in enumerate(rows_with_cols, start=1):
        cells = [v for v in col_map.values() if v.strip()]
        joined = " | ".join(cells).strip()
        if not joined:
            continue
        if len(cells) == 1 and len(joined) < 80:
            current_section = joined
            continue
        lowered = joined.lower()
        matched_rules = []
        for _cat, spec in CATEGORY_MAPPING_SPEC.items():
            if any(kw in lowered for kw in spec["xlsx_keywords"]):
                for rule_id in spec["candidate_rule_ids"]:
                    if rule_id not in matched_rules:
                        matched_rules.append(rule_id)
        parsed.append(
            XlsxRequirementRow(
                trace_id=f"xlsx_row_{row_idx:03d}",
                section=current_section,
                requirement=joined[:240],
                matched_pilot_rules=matched_rules,
            )
        )
    return parsed


def _parse_raw_gemini_status(raw_value: str) -> str:
    text = (raw_value or "").strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict):
                return str(payload.get("status", "")).strip().lower()
        except json.JSONDecodeError:
            return text.lower()
    return text.lower()


def _select_eval_subset(
    items: list[dict[str, Any]],
    *,
    subset_target: int,
) -> tuple[set[str], set[str]]:
    """Select a balanced subset (60-100 images) across mapped categories & splits without leaking PII."""
    eligible = [item for item in items if item["primary_rule_id"] is not None]
    if len(eligible) <= subset_target:
        return {item["pseudo_image_id"] for item in eligible}, set()

    by_bucket: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in eligible:
        by_bucket[(item["split"], item["category"], item["raw_label"] or "unknown")].append(item)

    selected_ids: set[str] = set()
    # Deterministic round-robin across (split, category, raw_label) buckets so every category & split is balanced
    bucket_keys = sorted(by_bucket.keys())
    idx = 0
    while len(selected_ids) < subset_target and bucket_keys:
        progressed = False
        for key in bucket_keys:
            bucket = by_bucket[key]
            if idx < len(bucket):
                selected_ids.add(bucket[idx]["pseudo_image_id"])
                progressed = True
                if len(selected_ids) >= subset_target:
                    break
        if not progressed:
            break
        idx += 1

    reserve_ids = {
        item["pseudo_image_id"] for item in eligible if item["pseudo_image_id"] not in selected_ids
    }
    return selected_ids, reserve_ids


def _build_coverage_matrix(
    *,
    pilot_manifest: dict[str, Any] | None,
    parsed_images: list[_ParsedArchiveImage],
    subset_ids: set[str],
    dev_warning_counts_by_rule: dict[str, Counter[str]],
    exact_dup_ids: set[str],
    near_dup_ids: set[str],
) -> tuple[list[CoverageMatrixCell], SlotReassessmentSummary]:
    planned = pilot_manifest.get("planned_acquisitions", []) if pilot_manifest else []
    synth_images = pilot_manifest.get("images", []) if pilot_manifest else []

    planned_by_rule_split: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for slot in planned:
        rule_id = slot.get("rule_id")
        split = slot.get("split")
        if isinstance(rule_id, str) and split in {"dev", "held_out"}:
            planned_by_rule_split[(rule_id, split)].append(slot)

    synth_by_rule_split: Counter[tuple[str, str]] = Counter()
    for img in synth_images:
        if img.get("image_type") == "synthetic" and img.get("rule_id") and img.get("split"):
            synth_by_rule_split[(str(img["rule_id"]), str(img["split"]))] += 1

    cells: list[CoverageMatrixCell] = []
    candidate_slot_capacity = 0
    blocked_ref_slots = 0

    for rule_def in list_pilot_rules():
        for split in ("dev", "held_out"):
            slots = planned_by_rule_split.get((rule_def.rule_id, split), [])
            matching = [
                img
                for img in parsed_images
                if img.split == split
                and rule_def.rule_id in img.candidate_rule_ids
                and img.pseudo_image_id in subset_ids
            ]
            warning_counter = (
                dev_warning_counts_by_rule.get(rule_def.rule_id, Counter())
                if split == "dev"
                else Counter()
            )
            dup_count = sum(
                1
                for img in matching
                if img.pseudo_image_id in exact_dup_ids or img.pseudo_image_id in near_dup_ids
            )
            ref_req_count = sum(1 for s in slots if s.get("reference_image_required"))
            if rule_def.reference_image_required:
                blocked_ref_slots += len(slots)
                reassessment = (
                    "blocked_missing_approved_reference_baseline"
                    if len(slots) > 0
                    else "blocked_no_reference_baseline"
                )
            elif len(matching) > 0:
                candidate_slot_capacity += min(len(slots), len(matching))
                reassessment = "candidate_scenes_present_pending_blinded_human_annotation"
            else:
                reassessment = "unfilled_no_candidate_scenes"

            gaps: list[str] = []
            if rule_def.reference_image_required:
                gaps.append("Zero approved reference baseline photos exist in Mahindra ZIP.")
            if not matching:
                gaps.append("No candidate Mahindra scenes map reliably to this rule.")
            else:
                gaps.append("Blinded dual-annotator ground truth is still pending (never auto-map source label).")
            if warning_counter.get("too_dark", 0) == 0 and split == "dev":
                gaps.append("Insufficient low-light stress examples verified in dev.")
            if warning_counter.get("blurry", 0) == 0 and split == "dev":
                gaps.append("Insufficient motion-blur stress examples verified in dev.")

            scenario_map = {col: 0 for col in COVERAGE_SCENARIO_COLUMNS}
            scenario_map["low_light"] = int(warning_counter.get("too_dark", 0))
            scenario_map["blurry"] = int(warning_counter.get("blurry", 0))
            scenario_map["duplicate"] = dup_count
            scenario_map["reference_comparison"] = 0

            cells.append(
                CoverageMatrixCell(
                    rule_id=rule_def.rule_id,
                    split=split,
                    planned_slots=len(slots),
                    synthetic_dev_seed_count=synth_by_rule_split[(rule_def.rule_id, split)],
                    candidate_real_image_count=len(matching),
                    annotated_case_count=0,
                    reconciled_case_count=0,
                    missing_reference_baselines=(
                        len(matching) if rule_def.reference_image_required else ref_req_count
                    ),
                    scenario_support=scenario_map,
                    reassessment_status=reassessment,
                    gaps=gaps,
                )
            )

    unmatched_count = sum(1 for img in parsed_images if img.primary_rule_id is None)
    reassessment_summary = SlotReassessmentSummary(
        total_planned_slots=len(planned),
        slots_filled_now=0,
        slots_candidate_pending_human_annotation=candidate_slot_capacity,
        slots_blocked_missing_reference_or_mismatch=blocked_ref_slots,
        slots_unmatched_outside_pilot_rules=unmatched_count,
        rationale=(
            "0 of 75 planned slots are filled by count alone: all candidate Mahindra photos still "
            "lack blinded human rule annotations, 12 reference-display slots lack approved reference "
            "baselines, and delivery_vehicle/parking images fall outside retail pilot rules."
        ),
    )
    return cells, reassessment_summary


def run_mahindra_intake(
    *,
    zip_path: Path,
    output_dir: Path,
    xlsx_path: Path | None = None,
    pilot_manifest_path: Path | None = DEFAULT_PILOT_MANIFEST_PATH,
    dry_run: bool = False,
    overwrite: bool = False,
    subset_target: int = DEFAULT_SUBSET_TARGET,
    settings: Settings | None = None,
) -> MahindraIntakeReport:
    """Validate, pseudonymize, map, split-isolate, and inventory a private dealership dataset ZIP."""
    if not zip_path.is_file():
        raise FileNotFoundError(f"ZIP archive not found: {zip_path}")

    resolved_settings = settings or get_settings()
    resolved_output = output_dir.resolve()
    manifest_out_path = resolved_output / "manifest.json"
    if not dry_run and not overwrite and manifest_out_path.exists():
        raise FileExistsError(
            f"Refusing to overwrite existing intake output at {resolved_output}; pass overwrite=True."
        )

    xlsx_rows = _parse_xlsx_requirements(xlsx_path)
    pilot_manifest: dict[str, Any] | None = None
    if pilot_manifest_path is not None and pilot_manifest_path.is_file():
        pilot_manifest = json.loads(pilot_manifest_path.read_text(encoding="utf-8"))

    errors: list[str] = []
    parsed_candidates: list[dict[str, Any]] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        total_uncompressed = sum(info.file_size for info in infos)
        if total_uncompressed > DEFAULT_MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ValueError(
                f"Archive uncompressed size {total_uncompressed} exceeds safety ceiling "
                f"{DEFAULT_MAX_ARCHIVE_UNCOMPRESSED_BYTES} bytes."
            )

        member_map: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            _validate_archive_member_path(info.filename)
            normalized = info.filename.replace("\\", "/")
            if info.is_dir():
                continue
            if normalized in member_map:
                raise ValueError(f"Duplicate archive entry path disallowed: {normalized}")
            member_map[normalized] = info

        csv_members = [m for m in member_map if m.lower().endswith("manifest.csv")]
        if len(csv_members) != 1:
            raise ValueError(f"Expected exactly 1 manifest.csv inside ZIP, found {len(csv_members)}.")
        csv_member_name = csv_members[0]
        csv_prefix = str(PurePosixPath(csv_member_name).parent)
        if csv_prefix == ".":
            csv_prefix = ""

        csv_bytes = zf.read(csv_member_name)
        csv_reader = csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig")))
        csv_rows = list(csv_reader)

        referenced_members: set[str] = {csv_member_name}
        raw_outlets_order: list[str] = []
        outlet_alias_map: dict[str, str] = {}

        # Pre-pass: determine sorted outlet keys deterministically so Outlet 1 -> dev, Outlet 2 -> held_out
        distinct_outlets = sorted(
            {
                (row.get("dealership_code") or row.get("dealership_name") or "unknown").strip()
                for row in csv_rows
            }
        )
        for idx_o, raw_key in enumerate(distinct_outlets, start=1):
            outlet_alias_map[raw_key] = f"mh_outlet_{idx_o:02d}"
            raw_outlets_order.append(raw_key)

        split_for_outlet: dict[str, Literal["dev", "held_out"]] = {}
        for idx_o, raw_key in enumerate(raw_outlets_order):
            split_for_outlet[raw_key] = "dev" if idx_o % 2 == 0 else "held_out"

        sha_groups: dict[str, list[str]] = defaultdict(list)
        label_counts: Counter[str] = Counter()
        category_counts: Counter[str] = Counter()
        agreement_count = 0
        exif_present_count = 0
        source_lighting_populated = 0
        dim_counts: Counter[str] = Counter()
        invalid_count = 0
        missing_archive_images = 0

        for idx_r, row in enumerate(csv_rows, start=1):
            raw_rel = (row.get("file") or "").strip().replace("\\", "/")
            if not raw_rel:
                missing_archive_images += 1
                errors.append(f"Row {idx_r}: missing 'file' value.")
                continue

            _validate_archive_member_path(raw_rel)
            member_key = f"{csv_prefix}/{raw_rel}".lstrip("/") if csv_prefix else raw_rel
            if member_key not in member_map:
                missing_archive_images += 1
                errors.append(f"Row {idx_r}: referenced image missing from ZIP: {member_key}")
                continue
            referenced_members.add(member_key)

            raw_bytes = zf.read(member_key)
            try:
                validated = validate_image_bytes(
                    raw_bytes,
                    declared_media_type=None,
                    max_upload_bytes=resolved_settings.max_upload_bytes,
                    max_image_pixels=resolved_settings.max_image_pixels,
                )
            except ImageValidationError as exc:
                invalid_count += 1
                errors.append(f"Row {idx_r}: invalid image {member_key}: {exc.detail}")
                continue

            with Image.open(io.BytesIO(raw_bytes)) as img:
                exif_tags = img.getexif()
                exif_present = bool(exif_tags and 274 in exif_tags)
                dhash_int = _compute_dhash_64(img)

            if exif_present:
                exif_present_count += 1

            raw_outlet_key = (
                row.get("dealership_code") or row.get("dealership_name") or "unknown"
            ).strip()
            pseudo_outlet = outlet_alias_map[raw_outlet_key]
            split = split_for_outlet[raw_outlet_key]
            pseudo_image_id = f"mh_img_{idx_r:04d}"
            category = (row.get("category") or "unknown").strip().lower()
            spec = CATEGORY_MAPPING_SPEC.get(
                category,
                {
                    "primary_rule_id": None,
                    "candidate_rule_ids": [],
                    "support_status": "unmatched_out_of_pilot_scope",
                },
            )
            raw_label = (row.get("label") or "").strip().lower()
            raw_gemini = _parse_raw_gemini_status(row.get("gemini_label") or "")
            raw_agree = (raw_label == "good" and raw_gemini == "compliant") or (
                raw_label == "bad" and raw_gemini == "non_compliant"
            )
            if raw_agree:
                agreement_count += 1
            if (row.get("lighting") or "").strip():
                source_lighting_populated += 1

            label_counts[raw_label or "missing"] += 1
            category_counts[category] += 1
            dim_counts[f"{validated.width}x{validated.height}"] += 1
            sha_groups[validated.sha256_hex].append(pseudo_image_id)

            ext = ".png" if validated.media_type == "image/png" else ".jpg"
            pseudo_scene_id = f"{pseudo_outlet}_{category}"
            relative_eval_path = f"{split}/{pseudo_scene_id}/{pseudo_image_id}{ext}"

            parsed_candidates.append(
                {
                    "row_index": idx_r,
                    "pseudo_image_id": pseudo_image_id,
                    "pseudo_outlet_id": pseudo_outlet,
                    "pseudo_scene_id": pseudo_scene_id,
                    "split": split,
                    "category": category,
                    "candidate_rule_ids": tuple(spec["candidate_rule_ids"]),
                    "primary_rule_id": spec["primary_rule_id"],
                    "mapping_status": spec["support_status"],
                    "raw_file_member": member_key,
                    "relative_eval_path": relative_eval_path,
                    "sha256_hex": validated.sha256_hex,
                    "dhash_int": dhash_int,
                    "byte_size": validated.byte_size,
                    "width": validated.width,
                    "height": validated.height,
                    "media_type": validated.media_type,
                    "exif_orientation_present": exif_present,
                    "source_lighting_present": bool((row.get("lighting") or "").strip()),
                    "raw_label": raw_label,
                    "raw_gemini_status": raw_gemini,
                    "raw_agreement": raw_agree,
                    "raw_dealership_code": (row.get("dealership_code") or "").strip(),
                    "raw_dealership_name": (row.get("dealership_name") or "").strip(),
                    "raw_captured_at": (row.get("captured_at") or "").strip(),
                    "raw_bytes": raw_bytes,
                }
            )

        orphan_members = [
            m
            for m in member_map
            if m not in referenced_members
            and m.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
        ]
        if orphan_members:
            errors.append(f"{len(orphan_members)} archive image(s) not listed in manifest.csv.")

    subset_ids, reserve_ids = _select_eval_subset(
        parsed_candidates,
        subset_target=subset_target,
    )

    parsed_images: list[_ParsedArchiveImage] = []
    raw_bytes_by_id: dict[str, bytes] = {}
    for item in parsed_candidates:
        role: Literal["eval_subset", "reserve", "unmatched"]
        if item["primary_rule_id"] is None:
            role = "unmatched"
        elif item["pseudo_image_id"] in subset_ids:
            role = "eval_subset"
        else:
            role = "reserve"
        raw_bytes_by_id[item["pseudo_image_id"]] = item["raw_bytes"]
        parsed_images.append(
            _ParsedArchiveImage(
                row_index=item["row_index"],
                pseudo_image_id=item["pseudo_image_id"],
                pseudo_outlet_id=item["pseudo_outlet_id"],
                pseudo_scene_id=item["pseudo_scene_id"],
                split=item["split"],
                selection_role=role,
                category=item["category"],
                candidate_rule_ids=item["candidate_rule_ids"],
                primary_rule_id=item["primary_rule_id"],
                mapping_status=item["mapping_status"],
                raw_file_member=item["raw_file_member"],
                relative_eval_path=item["relative_eval_path"],
                sha256_hex=item["sha256_hex"],
                dhash_int=item["dhash_int"],
                byte_size=item["byte_size"],
                width=item["width"],
                height=item["height"],
                media_type=item["media_type"],
                exif_orientation_present=item["exif_orientation_present"],
                source_lighting_present=item["source_lighting_present"],
                raw_label=item["raw_label"],
                raw_gemini_status=item["raw_gemini_status"],
                raw_agreement=item["raw_agreement"],
                raw_dealership_code=item["raw_dealership_code"],
                raw_dealership_name=item["raw_dealership_name"],
                raw_captured_at=item["raw_captured_at"],
            )
        )

    # Exact SHA-256 duplicates + dHash near-duplicate pairs (including cross-split checks)
    exact_dup_groups = {h: ids for h, ids in sha_groups.items() if len(ids) > 1}
    exact_dup_ids = {img_id for ids in exact_dup_groups.values() for img_id in ids}
    cross_split_exact = False
    img_by_id = {img.pseudo_image_id: img for img in parsed_images}
    for ids in exact_dup_groups.values():
        if len({img_by_id[i].split for i in ids}) > 1:
            cross_split_exact = True

    near_pairs: list[NearDuplicatePair] = []
    near_dup_ids: set[str] = set()
    for i in range(len(parsed_images)):
        a = parsed_images[i]
        for j in range(i + 1, len(parsed_images)):
            b = parsed_images[j]
            if a.sha256_hex == b.sha256_hex:
                continue
            dist = _hamming_distance(a.dhash_int, b.dhash_int)
            if dist <= DEFAULT_DHASH_THRESHOLD:
                near_dup_ids.add(a.pseudo_image_id)
                near_dup_ids.add(b.pseudo_image_id)
                near_pairs.append(
                    NearDuplicatePair(
                        image_id_a=a.pseudo_image_id,
                        image_id_b=b.pseudo_image_id,
                        split_a=a.split,
                        split_b=b.split,
                        cross_split=(a.split != b.split),
                        hamming_distance=dist,
                    )
                )

    # Run assess_image_quality strictly on dev split only (never tune thresholds on held_out)
    dev_warning_code_counts: Counter[str] = Counter()
    dev_warning_counts_by_rule: dict[str, Counter[str]] = defaultdict(Counter)
    dev_checked_count = 0
    for img in parsed_images:
        if img.split != "dev":
            continue
        dev_checked_count += 1
        warnings = assess_image_quality(
            raw_bytes_by_id[img.pseudo_image_id],
            img.media_type,  # type: ignore[arg-type]
            max_image_pixels=resolved_settings.max_image_pixels or DEFAULT_MAX_IMAGE_PIXELS,
        )
        for warning in warnings:
            dev_warning_code_counts[warning.code.value] += 1
            if img.primary_rule_id:
                dev_warning_counts_by_rule[img.primary_rule_id][warning.code.value] += 1

    coverage_matrix, slot_reassessment = _build_coverage_matrix(
        pilot_manifest=pilot_manifest,
        parsed_images=parsed_images,
        subset_ids=subset_ids,
        dev_warning_counts_by_rule=dev_warning_counts_by_rule,
        exact_dup_ids=exact_dup_ids,
        near_dup_ids=near_dup_ids,
    )

    split_counts = dict(Counter(img.split for img in parsed_images))
    outlet_counts = dict(Counter(img.pseudo_outlet_id for img in parsed_images))
    unmatched_count = sum(1 for img in parsed_images if img.selection_role == "unmatched")

    report = MahindraIntakeReport(
        generated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        dataset_version="mahindra-b2-private-v1",
        dry_run=dry_run,
        permission_status="local_inspection_authorized_cloud_transmission_pending_consent",
        total_archive_entries=len(member_map),
        csv_row_count=len(csv_rows),
        valid_image_count=len(parsed_images),
        invalid_or_unreadable_count=invalid_count,
        orphan_archive_images=len(orphan_members),
        missing_archive_images=missing_archive_images,
        unique_sha256_count=len(sha_groups),
        exact_duplicate_groups=len(exact_dup_groups),
        near_duplicate_pair_count=len(near_pairs),
        cross_split_exact_leakage=cross_split_exact,
        cross_split_near_duplicate_count=sum(1 for p in near_pairs if p.cross_split),
        split_counts=split_counts,
        outlet_image_counts=outlet_counts,
        category_counts=dict(sorted(category_counts.items())),
        source_label_counts=dict(sorted(label_counts.items())),
        source_label_vs_gemini_agreement_count=agreement_count,
        source_agreement_note=(
            "Observed 100% column equality between raw 'label' and 'gemini_label' originates "
            "from unverified upstream metadata and MUST NOT be treated as model accuracy."
        ),
        dimensions_summary=dict(sorted(dim_counts.items())),
        exif_present_count=exif_present_count,
        source_lighting_populated_count=source_lighting_populated,
        subset_selected_count=len(subset_ids),
        reserve_inventory_count=len(reserve_ids),
        unmatched_category_count=unmatched_count,
        dev_quality_diagnostics={
            "scope": "dev_split_only",
            "dev_images_checked": dev_checked_count,
            "warning_code_counts": dict(sorted(dev_warning_code_counts.items())),
            "threshold_change_made": False,
            "note": (
                "Quality warnings are advisory diagnostics only and never equate to compliance."
            ),
        },
        xlsx_traceability_count=len(xlsx_rows),
        slot_reassessment=slot_reassessment,
        coverage_matrix=coverage_matrix,
        near_duplicate_pairs=near_pairs,
        errors=errors,
    )

    if dry_run:
        return report

    _write_private_outputs(
        output_dir=resolved_output,
        report=report,
        parsed_images=parsed_images,
        raw_bytes_by_id=raw_bytes_by_id,
        xlsx_rows=xlsx_rows,
        exact_dup_ids=exact_dup_ids,
    )
    return report


def _write_private_outputs(
    *,
    output_dir: Path,
    report: MahindraIntakeReport,
    parsed_images: list[_ParsedArchiveImage],
    raw_bytes_by_id: dict[str, bytes],
    xlsx_rows: list[XlsxRequirementRow],
    exact_dup_ids: set[str],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    private_dir = output_dir / "private_only"
    private_dir.mkdir(parents=True, exist_ok=True)

    # 1. Extract pseudonymized images cleanly into dev/ and held_out/ folders
    manifest_images: list[dict[str, Any]] = []
    manifest_cases: list[dict[str, Any]] = []
    linkage_rows: list[dict[str, Any]] = []
    blinded_rows: list[list[str]] = []

    for img in parsed_images:
        dest_file = output_dir / img.relative_eval_path
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        dest_file.write_bytes(raw_bytes_by_id[img.pseudo_image_id])

        # Traceability stays strictly inside private_only/
        linkage_rows.append(
            {
                "pseudo_image_id": img.pseudo_image_id,
                "pseudo_outlet_id": img.pseudo_outlet_id,
                "split": img.split,
                "selection_role": img.selection_role,
                "category": img.category,
                "mapping_status": img.mapping_status,
                "primary_rule_id": img.primary_rule_id,
                "candidate_rule_ids": list(img.candidate_rule_ids),
                "raw_dealership_code": img.raw_dealership_code,
                "raw_dealership_name": img.raw_dealership_name,
                "raw_file_member": img.raw_file_member,
                "raw_captured_at": img.raw_captured_at,
                "source_label": img.raw_label,
                "source_gemini_status": img.raw_gemini_status,
                "sha256_hex": img.sha256_hex,
                "dhash_hex": f"{img.dhash_int:016x}",
            }
        )

        # Subset mapped entries go into manifest images + pending test_cases (zero labels fabricated!)
        if img.selection_role == "eval_subset" and img.primary_rule_id is not None:
            rule_def = get_pilot_rule(img.primary_rule_id)
            manifest_images.append(
                {
                    "image_id": img.pseudo_image_id,
                    "filename": img.relative_eval_path,
                    "scene_id": img.pseudo_scene_id,
                    "outlet_id": img.pseudo_outlet_id,
                    "rule_id": img.primary_rule_id,
                    "expected_outcome": None,
                    "split": img.split,
                    "provenance": (
                        "Private dealership sample archive (pseudonymized 2026-12-16); "
                        "cloud transmission pending explicit permission."
                    ),
                    "license": "private-client-sample-local-eval-only",
                    "image_type": "real",
                    "sha256_hex": img.sha256_hex,
                    "width": img.width,
                    "height": img.height,
                    "media_type": img.media_type,
                    "annotation_status": "pending_annotation",
                    "reference_image_id": None,
                    "related_image_ids": [],
                    "is_duplicate": img.pseudo_image_id in exact_dup_ids,
                    "scenario_tags": [img.category, img.mapping_status],
                    "annotation": {
                        "expected_outcome": None,
                        "supporting_evidence": "",
                        "known_visual_limitations": (
                            "Awaiting independent blinded human review; source label/gemini_label "
                            "withheld due to unverified provenance."
                        ),
                        "annotation_source": "pending_blinded_human_review",
                        "annotator_1": None,
                        "annotator_2": None,
                        "agreement": None,
                        "reconciliation_decision": None,
                        "reconciliation_rationale": None,
                    },
                }
            )
            case_id = f"mh_case_{img.pseudo_image_id}"
            manifest_cases.append(
                {
                    "case_id": case_id,
                    "split": img.split,
                    "scene_id": img.pseudo_scene_id,
                    "outlet_id": img.pseudo_outlet_id,
                    "rule_id": img.primary_rule_id,
                    "rule_version": "1.0",
                    "rule_category": rule_def.category,
                    "rule_criterion": rule_def.rule_criterion,
                    "required_view": rule_def.required_view,
                    "na_eligible": False,
                    "evidence_image_ids": [img.pseudo_image_id],
                    "reference_image_id": None,
                    "reference_image_required": bool(rule_def.reference_image_required),
                    "expected_outcome": None,
                    "annotation_status": "pending_annotation",
                    "annotation": {
                        "expected_outcome": None,
                        "supporting_evidence": "",
                        "known_visual_limitations": "Pending blinded human review.",
                        "annotation_source": "pending_blinded_human_review",
                        "annotator_1": None,
                        "annotator_2": None,
                        "agreement": None,
                        "reconciliation_decision": None,
                        "reconciliation_rationale": None,
                    },
                }
            )
            blinded_rows.append(
                [
                    case_id,
                    img.split,
                    img.pseudo_image_id,
                    img.pseudo_outlet_id,
                    img.pseudo_scene_id,
                    img.relative_eval_path,
                    img.category,
                    ",".join(img.candidate_rule_ids),
                    img.primary_rule_id,
                    rule_def.required_view,
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            )

    eval_manifest = {
        "dataset_version": report.dataset_version,
        "dataset_status": "pending_human_annotation",
        "present_image_count": len(manifest_images),
        "description": (
            "Pseudonymized Batch 2 evaluation subset generated from private dealership sample ZIP. "
            "All cases remain pending_annotation until independent human annotators complete "
            "private_only/blinded_annotator_1.csv and private_only/blinded_annotator_2.csv."
        ),
        "canonical_rules": [r.rule_id for r in list_pilot_rules()],
        "images": manifest_images,
        "reference_images": [],
        "test_cases": manifest_cases,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(eval_manifest, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "mahindra_intake_report.json").write_text(
        report.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )

    (private_dir / "private_linkage_do_not_publish.json").write_text(
        json.dumps(
            {
                "warning": "CONTAINS PRIVATE CLIENT IDENTIFIERS AND RAW METADATA. DO NOT COMMIT OR UPLOAD.",
                "records": linkage_rows,
                "xlsx_traceability": [row.model_dump() for row in xlsx_rows],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    for sheet_idx in (1, 2):
        csv_path = private_dir / f"blinded_annotator_{sheet_idx}.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(_BLINDED_CSV_HEADER)
            writer.writerows(blinded_rows)


class AnnotationValidationReport(BaseModel):
    """Pre-reconciliation schema and completeness validation for an annotator CSV submission."""

    csv_path: str
    total_manifest_cases: int
    submitted_row_count: int
    valid_row_count: int
    missing_case_ids: list[str] = Field(default_factory=list)
    duplicate_case_ids: list[str] = Field(default_factory=list)
    unknown_case_ids: list[str] = Field(default_factory=list)
    distinct_annotator_ids: list[str] = Field(default_factory=list)
    missing_field_counts: dict[str, int] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    is_valid: bool


class SingleReviewerGroundTruthReport(BaseModel):
    """Summary of applying single-reviewer annotations into provisional artifacts without bypassing held-out dual-review."""

    dataset_dir: str
    annotator_id: str
    total_cases: int
    annotated_dev_count: int
    provisional_held_out_count: int
    unannotated_count: int
    outcome_counts_by_split: dict[str, dict[str, int]] = Field(default_factory=dict)
    missing_field_counts: dict[str, int] = Field(default_factory=dict)
    manifest_path: str
    provisional_json_path: str
    provisional_csv_path: str


class SupplementalIntegrationReport(BaseModel):
    """Summary of validated supplemental case merge and single-reviewer integration."""

    dataset_dir: str
    manifest_path: str
    supplemental_manifest_path: str
    supplemental_csv_path: str
    raw_csv_valid: bool
    raw_missing_field_counts: dict[str, int] = Field(default_factory=dict)
    attributed_annotator_id: str
    preserved_primary_images_count: int
    added_supplemental_images_count: int
    total_unique_images_count: int
    preserved_primary_cases_count: int
    added_supplemental_cases_count: int
    total_cases_count: int
    explicit_cue_overrides_used: list[str] = Field(default_factory=list)
    annotated_dev_count: int
    provisional_held_out_count: int
    outcome_counts_by_split: dict[str, dict[str, int]] = Field(default_factory=dict)
    provisional_json_path: str
    provisional_csv_path: str


_ALLOWED_NEAR_DUP_DECISIONS = frozenset(
    {
        "pending_human_visual_confirmation",
        "unrelated_visually_similar",
        "same_scene_related",
        "reencoded_or_cropped_duplicate",
        "corrected_evidence_pair",
    }
)
_LEAKAGE_DECISIONS = frozenset(
    {"same_scene_related", "reencoded_or_cropped_duplicate", "corrected_evidence_pair"}
)


class NearDuplicateAdjudicationReport(BaseModel):
    """Validation and leakage summary for human side-by-side near-duplicate adjudication."""

    csv_path: str
    total_pairs: int
    adjudicated_pairs: int
    pending_pairs: int
    decision_counts: dict[str, int] = Field(default_factory=dict)
    confirmed_cross_split_leakage_pairs: list[str] = Field(default_factory=list)
    unresolved_leakage_remaining: bool
    missing_metadata_counts: dict[str, int] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    is_valid: bool


def validate_near_duplicate_adjudication(
    *,
    csv_path: Path,
) -> NearDuplicateAdjudicationReport:
    """Validate exported near-duplicate adjudication records without fabricating missing metadata."""
    rows, fieldnames = _read_annotator_rows_strict(csv_path)
    required_cols = {"pair_id", "image_id_a", "image_id_b", "adjudication_decision"}
    errors: list[str] = []
    warnings: list[str] = []
    missing_cols = sorted(required_cols - set(fieldnames))
    if missing_cols:
        errors.append(f"CSV missing required columns: {missing_cols}")

    seen_pairs: set[str] = set()
    decision_counts: Counter[str] = Counter()
    missing_meta: Counter[str] = Counter()
    confirmed_cross_split: list[str] = []
    pending_pairs = 0
    adjudicated_pairs = 0

    for idx, row in enumerate(rows, start=1):
        pair_id = row.get("pair_id", "") or f"row_{idx}"
        if pair_id in seen_pairs:
            errors.append(f"Duplicate pair_id '{pair_id}'.")
            continue
        seen_pairs.add(pair_id)

        decision = row.get("adjudication_decision", "").lower()
        if decision not in _ALLOWED_NEAR_DUP_DECISIONS:
            errors.append(
                f"Pair '{pair_id}': invalid adjudication_decision '{row.get('adjudication_decision', '')}'."
            )
            continue

        decision_counts[decision] += 1
        cross_split = row.get("cross_split", "").lower() == "true"

        if decision == "pending_human_visual_confirmation":
            pending_pairs += 1
        else:
            adjudicated_pairs += 1
            if not row.get("reviewer_id", ""):
                missing_meta["reviewer_id"] += 1
                warnings.append(f"Pair '{pair_id}': reviewer_id is blank.")
            if not row.get("justification", ""):
                missing_meta["justification"] += 1
                warnings.append(f"Pair '{pair_id}': justification is blank.")

        if cross_split and decision in _LEAKAGE_DECISIONS:
            confirmed_cross_split.append(pair_id)
            warnings.append(
                f"Pair '{pair_id}': cross-split leakage confirmed under '{decision}'; split isolation remediation required."
            )

    unresolved_leakage = pending_pairs > 0 or len(confirmed_cross_split) > 0
    return NearDuplicateAdjudicationReport(
        csv_path=str(csv_path.resolve()),
        total_pairs=len(rows),
        adjudicated_pairs=adjudicated_pairs,
        pending_pairs=pending_pairs,
        decision_counts=dict(sorted(decision_counts.items())),
        confirmed_cross_split_leakage_pairs=confirmed_cross_split,
        unresolved_leakage_remaining=unresolved_leakage,
        missing_metadata_counts=dict(sorted(missing_meta.items())),
        errors=errors,
        warnings=warnings,
        is_valid=len(errors) == 0,
    )


class AnnotationAgreementReport(BaseModel):
    """Inter-reviewer agreement analysis prior to human reconciliation."""

    total_manifest_cases: int
    jointly_annotated_cases: int
    exact_agreement_count: int
    exact_agreement_percent: float | None = None
    disagreement_count: int
    cohens_kappa: float | None = None
    cohens_kappa_note: str
    per_rule_agreement: dict[str, dict[str, Any]] = Field(default_factory=dict)
    per_split_agreement: dict[str, dict[str, Any]] = Field(default_factory=dict)
    disagreement_matrix: dict[str, dict[str, int]] = Field(default_factory=dict)


class ReconciliationReport(BaseModel):
    """Summary of reconciling two independent blinded human annotation CSV sheets."""

    dataset_dir: str
    total_cases: int
    reconciled_count: int
    disagreement_count: int
    missing_or_incomplete_count: int
    ready_for_dev_eval_count: int
    ready_for_held_out_eval_count: int
    disagreements: list[dict[str, str]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


def _canonical_reviewer_id(raw_id: str | None) -> str:
    """Return canonical comparison key for reviewer/adjudicator IDs while preserving display text."""
    return (raw_id or "").strip().casefold()


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically via temp file + fsync + os.replace."""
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


def _atomic_write_csv_dicts(
    path: Path,
    *,
    fieldnames: Sequence[str],
    rows: Sequence[dict[str, Any]],
) -> None:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(fieldnames), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    _atomic_write_text(path, buf.getvalue())


def _backup_private_state(
    dataset_dir: Path,
    target_paths: Sequence[Path],
    *,
    label: str,
) -> Path | None:
    """Back up existing private manifest/ground-truth files before mutation."""
    existing = [p for p in target_paths if p.is_file()]
    if not existing:
        return None
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_root = dataset_dir / "private_only" / "backups"
    backup_dir = backup_root / f"{ts}_{label}"
    suffix = 1
    while backup_dir.exists():
        suffix += 1
        backup_dir = backup_root / f"{ts}_{label}_{suffix}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for src in existing:
        shutil.copy2(src, backup_dir / src.name)
    return backup_dir


def _archive_stale_reconciled_outputs(dataset_dir: Path, *, label: str) -> list[str]:
    """Back up and remove stale reconciled files when an incomplete provisional import runs."""
    stale_candidates = [
        dataset_dir / "reconciled_ground_truth.json",
        dataset_dir / "reconciled_ground_truth.csv",
        dataset_dir / "reconciliation_report.json",
    ]
    existing = [p for p in stale_candidates if p.is_file()]
    if not existing:
        return []
    _backup_private_state(dataset_dir, existing, label=label)
    removed: list[str] = []
    for p in existing:
        p.unlink()
        removed.append(p.name)
    return removed


def _read_annotator_rows_strict(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Annotator sheet not found: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [{k: (v or "").strip() for k, v in row.items() if k is not None} for row in reader]
    return rows, fieldnames


def _load_sheet_checked(
    path: Path,
    *,
    valid_case_ids: set[str] | None = None,
) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Load an annotator/adjudicator CSV rejecting blank, duplicate, and unknown case_ids."""
    rows, fieldnames = _read_annotator_rows_strict(path)
    mapped: dict[str, dict[str, str]] = {}
    for idx, row in enumerate(rows, start=1):
        cid = str(row.get("case_id", "")).strip()
        if not cid:
            raise ValueError(f"Blank case_id at row {idx} in {path}")
        if cid in mapped:
            raise ValueError(f"Duplicate annotation row for case_id '{cid}' in {path}")
        if valid_case_ids is not None and cid not in valid_case_ids:
            raise ValueError(f"Unknown case_id '{cid}' in {path} not present in manifest test_cases.")
        mapped[cid] = row
    return mapped, fieldnames


def validate_annotator_submission(
    *,
    dataset_dir: Path,
    csv_path: Path,
    require_complete: bool = True,
    manifest_path: Path | None = None,
) -> AnnotationValidationReport:
    """Validate an independent reviewer CSV against manifest cases before reconciliation."""
    manifest_path = manifest_path or (dataset_dir / "manifest.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cases_by_id = {case["case_id"]: case for case in manifest.get("test_cases", [])}
    dataset_version = str(manifest.get("dataset_version") or "")
    valid_outcomes = {o.value for o in ProposedOutcome}

    rows, fieldnames = _read_annotator_rows_strict(csv_path)
    errors: list[str] = []
    warnings: list[str] = []
    required_cols = {"case_id", "annotator_id", "expected_outcome", "supporting_evidence"}
    missing_cols = sorted(required_cols - set(fieldnames))
    if missing_cols:
        errors.append(f"CSV missing required columns: {missing_cols}")

    seen_cases: set[str] = set()
    duplicate_cases: list[str] = []
    unknown_cases: list[str] = []
    annotator_ids: set[str] = set()
    valid_rows = 0
    missing_counts: Counter[str] = Counter()

    for idx, row in enumerate(rows, start=1):
        cid = row.get("case_id", "")
        if not cid:
            errors.append(f"Row {idx}: blank case_id.")
            continue
        if cid in seen_cases:
            duplicate_cases.append(cid)
            errors.append(f"Row {idx}: duplicate annotation for case_id '{cid}'.")
            continue
        seen_cases.add(cid)

        case = cases_by_id.get(cid)
        if case is None:
            unknown_cases.append(cid)
            errors.append(f"Row {idx}: case_id '{cid}' not found in manifest test_cases.")
            continue

        row_ds_ver = row.get("dataset_version", "")
        if row_ds_ver and dataset_version and row_ds_ver != dataset_version:
            errors.append(
                f"Case '{cid}': dataset_version mismatch ({row_ds_ver} != {dataset_version})."
            )

        row_rule = row.get("rule_id") or row.get("recommended_rule_id") or ""
        if row_rule and row_rule != case.get("rule_id"):
            errors.append(
                f"Case '{cid}': rule mismatch ('{row_rule}' != '{case.get('rule_id')}')."
            )

        row_rule_ver = row.get("rule_version") or row.get("criterion_version") or ""
        expected_ver = str(case.get("rule_version") or "")
        if row_rule_ver and expected_ver and row_rule_ver != expected_ver:
            errors.append(
                f"Case '{cid}': criterion/rule_version mismatch ('{row_rule_ver}' != '{expected_ver}')."
            )

        row_split = row.get("split", "")
        if row_split and row_split != case.get("split"):
            errors.append(
                f"Case '{cid}': cross-split inconsistency ('{row_split}' != '{case.get('split')}')."
            )

        ann_id = row.get("annotator_id", "")
        outcome = row.get("expected_outcome", "").lower()
        ev = row.get("supporting_evidence", "")
        lims = row.get("known_visual_limitations", "")
        vis = row.get("target_visibility", "")
        qobs = row.get("quality_observations", "")
        att = row.get("reviewer_attestation", "")

        if ann_id:
            annotator_ids.add(ann_id)
        if not lims:
            missing_counts["known_visual_limitations"] += 1
        if "target_visibility" in fieldnames and not vis:
            missing_counts["target_visibility"] += 1
        if "quality_observations" in fieldnames and not qobs:
            missing_counts["quality_observations"] += 1
        if "reviewer_attestation" in fieldnames and not att:
            missing_counts["reviewer_attestation"] += 1
        if ev and len(ev) < 10:
            missing_counts["brief_or_minimal_supporting_evidence"] += 1

        if require_complete:
            if not ann_id:
                missing_counts["annotator_id"] += 1
                errors.append(f"Case '{cid}': missing annotator_id.")
            if outcome not in valid_outcomes:
                missing_counts["expected_outcome"] += 1
                errors.append(
                    f"Case '{cid}': invalid or missing expected_outcome '{row.get('expected_outcome', '')}'."
                )
            if not ev:
                missing_counts["supporting_evidence"] += 1
                errors.append(f"Case '{cid}': supporting_evidence must not be empty.")
            if outcome in {"insufficient_evidence", "needs_review"} and not lims:
                errors.append(
                    f"Case '{cid}': known_visual_limitations is required for '{outcome}' outcomes."
                )
            elif not lims:
                warnings.append(f"Case '{cid}': known_visual_limitations is blank.")

        if ann_id and outcome in valid_outcomes and ev:
            valid_rows += 1

    canonical_annotator_ids = {_canonical_reviewer_id(a) for a in annotator_ids}
    if len(canonical_annotator_ids) > 1:
        errors.append(
            f"Single submission contains multiple distinct annotator_ids: {sorted(annotator_ids)}"
        )
    elif len(annotator_ids) > 1:
        errors.append(
            f"Single submission uses inconsistent casing/formatting for annotator_id: {sorted(annotator_ids)}"
        )

    missing_case_ids = sorted(set(cases_by_id.keys()) - seen_cases)
    if require_complete and missing_case_ids:
        errors.append(
            f"Submission is missing {len(missing_case_ids)} manifest case(s): {missing_case_ids[:10]}"
        )

    return AnnotationValidationReport(
        csv_path=str(csv_path.resolve()),
        total_manifest_cases=len(cases_by_id),
        submitted_row_count=len(rows),
        valid_row_count=valid_rows,
        missing_case_ids=missing_case_ids,
        duplicate_case_ids=sorted(set(duplicate_cases)),
        unknown_case_ids=sorted(set(unknown_cases)),
        distinct_annotator_ids=sorted(annotator_ids),
        missing_field_counts=dict(sorted(missing_counts.items())),
        errors=errors,
        warnings=warnings,
        is_valid=len(errors) == 0,
    )


def compute_inter_annotator_agreement(
    *,
    dataset_dir: Path,
    annotator1_csv: Path,
    annotator2_csv: Path,
    manifest_path: Path | None = None,
) -> AnnotationAgreementReport:
    """Compute exact agreement, 4-class confusion matrix, and Cohen's kappa before reconciliation."""
    manifest_path = manifest_path or (dataset_dir / "manifest.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cases = list(manifest.get("test_cases", []))
    cases_by_id = {c["case_id"]: c for c in cases}
    valid_case_ids = set(cases_by_id.keys())
    outcomes = [o.value for o in ProposedOutcome]
    valid_set = set(outcomes)

    sheet1, _ = _load_sheet_checked(annotator1_csv, valid_case_ids=valid_case_ids)
    sheet2, _ = _load_sheet_checked(annotator2_csv, valid_case_ids=valid_case_ids)

    matrix: dict[str, dict[str, int]] = {
        a: {b: 0 for b in outcomes} for a in outcomes
    }
    by_rule: dict[str, list[bool]] = defaultdict(list)
    by_split: dict[str, list[bool]] = defaultdict(list)
    joint_n = 0
    agree_n = 0

    for case in cases:
        cid = case["case_id"]
        r1 = sheet1.get(cid, {})
        r2 = sheet2.get(cid, {})
        a1_id = r1.get("annotator_id", "").strip()
        a2_id = r2.get("annotator_id", "").strip()
        o1 = r1.get("expected_outcome", "").lower()
        o2 = r2.get("expected_outcome", "").lower()

        for label_name, r_row in (("annotator_1", r1), ("annotator_2", r2)):
            if not r_row:
                continue
            r_rule = r_row.get("rule_id") or r_row.get("recommended_rule_id") or ""
            if r_rule and r_rule != case.get("rule_id"):
                raise ValueError(
                    f"Case '{cid}' ({label_name}): rule mismatch ('{r_rule}' != '{case.get('rule_id')}')."
                )
            r_split = r_row.get("split", "")
            if r_split and r_split != case.get("split"):
                raise ValueError(
                    f"Case '{cid}' ({label_name}): split mismatch ('{r_split}' != '{case.get('split')}')."
                )

        if (o1 in valid_set or r1.get("supporting_evidence", "")) and not a1_id:
            raise ValueError(f"Case '{cid}' has blank annotator_id in annotator_1 sheet.")
        if (o2 in valid_set or r2.get("supporting_evidence", "")) and not a2_id:
            raise ValueError(f"Case '{cid}' has blank annotator_id in annotator_2 sheet.")
        if a1_id and a2_id and _canonical_reviewer_id(a1_id) == _canonical_reviewer_id(a2_id):
            raise ValueError(
                f"Case '{cid}' lists the same annotator_id '{a1_id}' / '{a2_id}' for both reviewers; "
                "independent dual annotation forbids duplicate reviewers."
            )

        if o1 not in valid_set or o2 not in valid_set:
            continue
        joint_n += 1
        matched = o1 == o2
        if matched:
            agree_n += 1
        matrix[o1][o2] += 1
        by_rule[str(case.get("rule_id") or "unknown")].append(matched)
        by_split[str(case.get("split") or "unknown")].append(matched)

    disagree_n = joint_n - agree_n
    exact_pct = round((agree_n / joint_n) * 100.0, 2) if joint_n > 0 else None

    if joint_n == 0:
        kappa: float | None = None
        kappa_note = "Undefined: zero jointly annotated cases."
    else:
        p_o = agree_n / joint_n
        row_marg = {a: sum(matrix[a][b] for b in outcomes) / joint_n for a in outcomes}
        col_marg = {b: sum(matrix[a][b] for a in outcomes) / joint_n for b in outcomes}
        p_e = sum(row_marg[k] * col_marg[k] for k in outcomes)
        denom = 1.0 - p_e
        if denom <= 1e-12:
            kappa = None
            kappa_note = (
                "Undefined: expected chance agreement p_e equals 1.0 due to insufficient outcome variation."
            )
        else:
            kappa = round((p_o - p_e) / denom, 4)
            kappa_note = f"Computed across {joint_n} jointly annotated cases (p_o={p_o:.4f}, p_e={p_e:.4f})."

    def _agg_map(src: dict[str, list[bool]]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for k, vals in sorted(src.items()):
            tot = len(vals)
            ag = sum(1 for v in vals if v)
            out[k] = {
                "joint_cases": tot,
                "agreed": ag,
                "disagreed": tot - ag,
                "agreement_percent": round((ag / tot) * 100.0, 2) if tot > 0 else None,
            }
        return out

    return AnnotationAgreementReport(
        total_manifest_cases=len(cases),
        jointly_annotated_cases=joint_n,
        exact_agreement_count=agree_n,
        exact_agreement_percent=exact_pct,
        disagreement_count=disagree_n,
        cohens_kappa=kappa,
        cohens_kappa_note=kappa_note,
        per_rule_agreement=_agg_map(by_rule),
        per_split_agreement=_agg_map(by_split),
        disagreement_matrix=matrix,
    )


def reconcile_blinded_annotations(
    *,
    dataset_dir: Path,
    annotator1_csv: Path,
    annotator2_csv: Path,
    annotator3_decisions_csv: Path | None = None,
    manifest_path: Path | None = None,
) -> ReconciliationReport:
    """Import genuine blinded dual-annotator sheets, reject single/impersonated labels, and update manifest."""
    from auditra.vision.evaluate import Batch2Manifest

    manifest_path = manifest_path or (dataset_dir / "manifest.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    test_cases = manifest.get("test_cases", [])
    valid_case_ids = {case["case_id"] for case in test_cases}

    sheet1, _ = _load_sheet_checked(annotator1_csv, valid_case_ids=valid_case_ids)
    sheet2, _ = _load_sheet_checked(annotator2_csv, valid_case_ids=valid_case_ids)
    adjudications, _ = (
        _load_sheet_checked(annotator3_decisions_csv, valid_case_ids=valid_case_ids)
        if annotator3_decisions_csv
        else ({}, [])
    )

    valid_outcomes = {o.value for o in ProposedOutcome}
    images_by_id = {img["image_id"]: img for img in manifest.get("images", [])}
    dataset_version = str(manifest.get("dataset_version") or "")

    reconciled_count = 0
    disagreement_count = 0
    missing_count = 0
    ready_dev = 0
    ready_ho = 0
    disagreements: list[dict[str, str]] = []
    errors: list[str] = []
    ground_truth_records: list[dict[str, Any]] = []

    for case in test_cases:
        cid = case["case_id"]
        r1 = sheet1.get(cid, {})
        r2 = sheet2.get(cid, {})

        for label_name, r_row in (("annotator_1", r1), ("annotator_2", r2)):
            if not r_row:
                continue
            r_rule = r_row.get("rule_id") or r_row.get("recommended_rule_id") or ""
            if r_rule and r_rule != case.get("rule_id"):
                raise ValueError(
                    f"Case '{cid}' ({label_name}): rule mismatch ('{r_rule}' != '{case.get('rule_id')}')."
                )
            r_split = r_row.get("split", "")
            if r_split and r_split != case.get("split"):
                raise ValueError(
                    f"Case '{cid}' ({label_name}): split mismatch ('{r_split}' != '{case.get('split')}')."
                )

        a1_id = r1.get("annotator_id", "").strip()
        a2_id = r2.get("annotator_id", "").strip()
        o1 = r1.get("expected_outcome", "").lower()
        o2 = r2.get("expected_outcome", "").lower()
        ev1 = r1.get("supporting_evidence", "").strip()
        ev2 = r2.get("supporting_evidence", "").strip()

        if (o1 or ev1) and not a1_id:
            raise ValueError(
                f"Case '{cid}' has blank annotator_id on non-empty annotator_1 row."
            )
        if (o2 or ev2) and not a2_id:
            raise ValueError(
                f"Case '{cid}' has blank annotator_id on non-empty annotator_2 row."
            )
        if a1_id and a2_id and _canonical_reviewer_id(a1_id) == _canonical_reviewer_id(a2_id):
            raise ValueError(
                f"Case '{cid}' lists the same annotator_id '{a1_id}' / '{a2_id}' for both reviewers; "
                "independent dual annotation forbids impersonation or duplicate reviewers."
            )

        if not (a1_id and a2_id and o1 in valid_outcomes and o2 in valid_outcomes and ev1 and ev2):
            missing_count += 1
            # Preserve existing dev single-reviewer provisional label on partial reconciliation runs;
            # never promote held_out without genuine dual-annotator reconciliation.
            preserve_dev_provisional = (
                case.get("split") == "dev"
                and case.get("annotation_status") == "annotated_single"
                and case.get("expected_outcome") in valid_outcomes
            )
            if not preserve_dev_provisional:
                case["expected_outcome"] = None
                case["annotation_status"] = "pending" if case.get("split") == "held_out" else "pending_annotation"
                ann_obj = case.setdefault("annotation", {})
                ann_obj["expected_outcome"] = None
                ann_obj["supporting_evidence"] = ""
                if not str(ann_obj.get("known_visual_limitations") or "").strip():
                    ann_obj["known_visual_limitations"] = "Pending blinded human review."
                if not str(ann_obj.get("annotation_source") or "").strip():
                    ann_obj["annotation_source"] = "pending_blinded_human_review"
                for img_id in case.get("evidence_image_ids", []):
                    img_rec = images_by_id.get(img_id)
                    if img_rec is not None and img_rec.get("rule_id") == case.get("rule_id"):
                        img_rec["expected_outcome"] = None
                        img_rec["annotation_status"] = case["annotation_status"]
                        img_rec["annotation"] = dict(ann_obj)

            ground_truth_records.append(
                {
                    "case_id": cid,
                    "split": case["split"],
                    "rule_id": case["rule_id"],
                    "rule_version": case.get("rule_version", "1.0"),
                    "dataset_version": dataset_version,
                    "evidence_image_ids": "|".join(case.get("evidence_image_ids", [])),
                    "reference_image_id": case.get("reference_image_id") or "",
                    "annotation_status": "pending_annotation",
                    "annotator_1_id": a1_id,
                    "annotator_1_outcome": o1,
                    "annotator_2_id": a2_id,
                    "annotator_2_outcome": o2,
                    "agreement": "pending",
                    "final_outcome": None,
                    "supporting_evidence": "",
                    "reconciliation_rationale": "Incomplete or missing independent annotations.",
                    "adjudicator_id": "",
                }
            )
            continue

        rec1 = {
            "annotator_id": a1_id,
            "label": o1,
            "status": "submitted",
            "notes": ev1,
            "known_visual_limitations": r1.get("known_visual_limitations", ""),
        }
        rec2 = {
            "annotator_id": a2_id,
            "label": o2,
            "status": "submitted",
            "notes": ev2,
            "known_visual_limitations": r2.get("known_visual_limitations", ""),
        }

        adj_id = ""
        if o1 == o2:
            final_outcome = o1
            status = "reconciled"
            agreement = "agree"
            decision = final_outcome
            rationale = (
                f"Unanimous dual agreement: annotators {a1_id} and {a2_id} independently selected '{o1}'."
            )
        else:
            adj = adjudications.get(cid, {})
            if adj:
                adj_rule = adj.get("rule_id") or adj.get("recommended_rule_id") or ""
                if adj_rule and adj_rule != case.get("rule_id"):
                    raise ValueError(
                        f"Case '{cid}' (adjudicator): rule mismatch ('{adj_rule}' != '{case.get('rule_id')}')."
                    )
                adj_split = adj.get("split", "")
                if adj_split and adj_split != case.get("split"):
                    raise ValueError(
                        f"Case '{cid}' (adjudicator): split mismatch ('{adj_split}' != '{case.get('split')}')."
                    )
            adj_out = adj.get("expected_outcome", "").lower()
            adj_id = adj.get("annotator_id", "").strip()
            adj_reason = adj.get("supporting_evidence", "").strip()
            has_adj_payload = bool(adj and (adj_id or adj_out or adj_reason))
            if has_adj_payload:
                if not adj_id:
                    raise ValueError(
                        f"Adjudication row for case '{cid}' has blank annotator_id."
                    )
                if _canonical_reviewer_id(adj_id) in {
                    _canonical_reviewer_id(a1_id),
                    _canonical_reviewer_id(a2_id),
                }:
                    raise ValueError(
                        f"Adjudication row for case '{cid}' uses reviewer '{adj_id}' who already "
                        "annotated this case; third-reviewer adjudication requires an independent reviewer."
                    )
            if adj_out in valid_outcomes and adj_id and adj_reason:
                final_outcome = adj_out
                status = "reconciled"
                agreement = "disagree"
                decision = final_outcome
                rationale = f"Adjudicated by {adj_id}: {adj_reason}"
            else:
                disagreement_count += 1
                disagreements.append(
                    {"case_id": cid, "split": case["split"], "outcome_1": o1, "outcome_2": o2}
                )
                case["expected_outcome"] = None
                case["annotation_status"] = "needs_adjudication"
                case.setdefault("annotation", {}).update(
                    {
                        "expected_outcome": None,
                        "supporting_evidence": "",
                        "known_visual_limitations": (
                            r1.get("known_visual_limitations")
                            or r2.get("known_visual_limitations")
                            or case.get("annotation", {}).get("known_visual_limitations")
                            or "Disagreement pending independent adjudication."
                        ),
                        "annotation_source": "dual_blinded_disagreement",
                        "annotator_1": rec1,
                        "annotator_2": rec2,
                        "agreement": "disagree",
                        "reconciliation_decision": None,
                        "reconciliation_rationale": None,
                    }
                )
                for img_id in case.get("evidence_image_ids", []):
                    img_rec = images_by_id.get(img_id)
                    if img_rec is not None and img_rec.get("rule_id") == case.get("rule_id"):
                        img_rec["expected_outcome"] = None
                        img_rec["annotation_status"] = "needs_adjudication"
                        img_rec["annotation"].update(case["annotation"])
                ground_truth_records.append(
                    {
                        "case_id": cid,
                        "split": case["split"],
                        "rule_id": case["rule_id"],
                        "rule_version": case.get("rule_version", "1.0"),
                        "dataset_version": dataset_version,
                        "evidence_image_ids": "|".join(case.get("evidence_image_ids", [])),
                        "reference_image_id": case.get("reference_image_id") or "",
                        "annotation_status": "needs_adjudication",
                        "annotator_1_id": a1_id,
                        "annotator_1_outcome": o1,
                        "annotator_2_id": a2_id,
                        "annotator_2_outcome": o2,
                        "agreement": "disagree",
                        "final_outcome": None,
                        "supporting_evidence": "",
                        "reconciliation_rationale": "Disagreement awaiting independent adjudication.",
                        "adjudicator_id": "",
                    }
                )
                continue

        reconciled_count += 1
        if case["split"] == "dev":
            ready_dev += 1
        else:
            ready_ho += 1

        supp_text = ev1 if o1 == final_outcome else (ev2 if o2 == final_outcome else rationale)
        ann_payload = {
            "expected_outcome": final_outcome,
            "supporting_evidence": supp_text,
            "known_visual_limitations": r1.get("known_visual_limitations") or r2.get("known_visual_limitations") or "Human reviewed.",
            "annotation_source": "dual_blinded_human_reconciled",
            "annotator_1": rec1,
            "annotator_2": rec2,
            "agreement": agreement,
            "reconciliation_decision": decision,
            "reconciliation_rationale": rationale,
        }
        case["expected_outcome"] = final_outcome
        case["annotation_status"] = status
        case["annotation"] = ann_payload

        # Update image-level summary strictly for the rule matching images[].rule_id (multi-rule safe)
        for img_id in case.get("evidence_image_ids", []):
            img_rec = images_by_id.get(img_id)
            if img_rec is not None and img_rec.get("rule_id") == case.get("rule_id"):
                img_rec["expected_outcome"] = final_outcome
                img_rec["annotation_status"] = status
                img_rec["annotation"] = ann_payload

        ground_truth_records.append(
            {
                "case_id": cid,
                "split": case["split"],
                "rule_id": case["rule_id"],
                "rule_version": case.get("rule_version", "1.0"),
                "dataset_version": dataset_version,
                "evidence_image_ids": "|".join(case.get("evidence_image_ids", [])),
                "reference_image_id": case.get("reference_image_id") or "",
                "annotation_status": status,
                "annotator_1_id": a1_id,
                "annotator_1_outcome": o1,
                "annotator_2_id": a2_id,
                "annotator_2_outcome": o2,
                "agreement": agreement,
                "final_outcome": final_outcome,
                "supporting_evidence": supp_text,
                "reconciliation_rationale": rationale,
                "adjudicator_id": adj_id,
            }
        )

    manifest["dataset_status"] = (
        "complete" if missing_count == 0 and disagreement_count == 0 else "incomplete"
    )
    Batch2Manifest.model_validate(manifest)

    reconciled_json_path = dataset_dir / "reconciled_ground_truth.json"
    reconciled_csv_path = dataset_dir / "reconciled_ground_truth.csv"
    report_json_path = dataset_dir / "reconciliation_report.json"

    _backup_private_state(
        dataset_dir,
        [manifest_path, reconciled_json_path, reconciled_csv_path, report_json_path],
        label="pre_reconcile",
    )

    _atomic_write_text(manifest_path, json.dumps(manifest, indent=2) + "\n")
    _atomic_write_text(
        reconciled_json_path,
        json.dumps(
            {
                "dataset_version": dataset_version,
                "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "total_cases": len(ground_truth_records),
                "reconciled_count": reconciled_count,
                "disagreement_count": disagreement_count,
                "pending_count": missing_count,
                "cases": ground_truth_records,
            },
            indent=2,
        )
        + "\n",
    )
    gt_cols = [
        "case_id",
        "split",
        "rule_id",
        "rule_version",
        "dataset_version",
        "evidence_image_ids",
        "reference_image_id",
        "annotation_status",
        "annotator_1_id",
        "annotator_1_outcome",
        "annotator_2_id",
        "annotator_2_outcome",
        "agreement",
        "final_outcome",
        "supporting_evidence",
        "reconciliation_rationale",
        "adjudicator_id",
    ]
    _atomic_write_csv_dicts(reconciled_csv_path, fieldnames=gt_cols, rows=ground_truth_records)

    summary = ReconciliationReport(
        dataset_dir=str(dataset_dir.resolve()),
        total_cases=len(test_cases),
        reconciled_count=reconciled_count,
        disagreement_count=disagreement_count,
        missing_or_incomplete_count=missing_count,
        ready_for_dev_eval_count=ready_dev,
        ready_for_held_out_eval_count=ready_ho,
        disagreements=disagreements,
        errors=errors,
    )
    _atomic_write_text(report_json_path, summary.model_dump_json(indent=2) + "\n")
    return summary


def _apply_single_reviewer_case_judgment(
    *,
    case: dict[str, Any],
    row: dict[str, str],
    ann_id: str,
    dataset_version: str,
    images_by_id: dict[str, dict[str, Any]],
    raw_annotator_missing: bool = False,
    intake_batch: str | None = None,
    review_methodology: Literal["dual_reviewer", "single_reviewer"] = "dual_reviewer",
) -> dict[str, Any]:
    """Update a single manifest case with Reviewer 1's judgment (provisional dual-pending or approved single-reviewer)."""
    valid_outcomes = {o.value for o in ProposedOutcome}
    o1 = row.get("expected_outcome", "").lower()
    if o1 not in valid_outcomes:
        raise ValueError(f"Case '{case['case_id']}' has invalid expected_outcome '{o1}'.")

    ev1 = row.get("supporting_evidence", "")
    lims_raw = row.get("known_visual_limitations", "")
    vis = row.get("target_visibility", "")
    qobs = row.get("quality_observations", "")
    att = row.get("reviewer_attestation", "")

    missing_fields: list[str] = []
    if raw_annotator_missing or not (row.get("annotator_id") or "").strip():
        missing_fields.append("annotator_id_blank_in_raw_export")
    if not lims_raw:
        missing_fields.append("known_visual_limitations")
    if not qobs:
        missing_fields.append("quality_observations")
    if not att:
        missing_fields.append("reviewer_attestation")
    if len(ev1) < 10:
        missing_fields.append("detailed_supporting_evidence")

    rec1 = {
        "annotator_id": ann_id,
        "label": o1,
        "status": "submitted",
        "notes": ev1,
    }
    lims_manifest = (
        lims_raw
        if lims_raw
        else (
            "Not supplied by Reviewer 1 in single-reviewer export; single-reviewer human judgment limitations apply."
            if review_methodology == "single_reviewer"
            else "Not supplied by Reviewer 1 in single-reviewer export; pending full limitations & Reviewer 2 check."
        )
    )
    split = str(case.get("split") or "")
    if split == "dev" or review_methodology == "single_reviewer":
        gt_tier = (
            "approved_single_reviewer_batch2"
            if review_methodology == "single_reviewer"
            else "provisional_single_reviewer_dev"
        )
        case["expected_outcome"] = o1
        case["annotation_status"] = "annotated_single"
        case["annotation"] = {
            "expected_outcome": o1,
            "supporting_evidence": ev1,
            "known_visual_limitations": lims_manifest,
            "annotation_source": (
                "approved_single_reviewer_human"
                if review_methodology == "single_reviewer"
                else "provisional_single_reviewer_human"
            ),
            "annotator_1": rec1,
            "annotator_2": None,
            "agreement": (
                "not_applicable_single_reviewer"
                if review_methodology == "single_reviewer"
                else "pending"
            ),
            "reconciliation_decision": None,
            "reconciliation_rationale": None,
        }
    else:
        # Never populate verified held_out expected_outcome without independent Reviewer 2 reconciliation
        gt_tier = "provisional_single_reviewer_unreconciled_held_out"
        case["expected_outcome"] = None
        case["annotation_status"] = "pending"
        case["annotation"] = {
            "expected_outcome": None,
            "supporting_evidence": "",
            "known_visual_limitations": lims_manifest,
            "annotation_source": "pending_reviewer_2_for_held_out_reconciliation",
            "annotator_1": rec1,
            "annotator_2": None,
            "agreement": "pending",
            "reconciliation_decision": None,
            "reconciliation_rationale": None,
        }

    for img_id in case.get("evidence_image_ids", []):
        img_rec = images_by_id.get(img_id)
        if img_rec is not None and (
            img_rec.get("rule_id") == case.get("rule_id")
            or (
                review_methodology == "single_reviewer"
                and img_rec.get("annotation_status") != "annotated_single"
            )
        ):
            img_rec["expected_outcome"] = case["expected_outcome"]
            img_rec["annotation_status"] = case["annotation_status"]
            img_rec["annotation"] = dict(case["annotation"])

    record: dict[str, Any] = {
        "case_id": case["case_id"],
        "split": split,
        "rule_id": case["rule_id"],
        "rule_version": case.get("rule_version", "1.0"),
        "dataset_version": dataset_version,
        "evidence_image_ids": "|".join(case.get("evidence_image_ids", [])),
        "reference_image_id": case.get("reference_image_id") or "",
        "ground_truth_tier": gt_tier,
        "held_out_safeguard_status": (
            "approved_single_reviewer_methodology"
            if review_methodology == "single_reviewer"
            else (
                "blocked_pending_reviewer_2_reconciliation"
                if split == "held_out"
                else "dev_single_reviewer_provisional"
            )
        ),
        "annotator_1_id": ann_id,
        "annotator_1_outcome": o1,
        "target_visibility": vis,
        "supporting_evidence": ev1,
        "known_visual_limitations": lims_raw,
        "quality_observations": qobs,
        "reviewer_attestation": att,
        "annotator_2_id": "",
        "annotator_2_outcome": "",
        "reconciled_final_outcome": "",
        "missing_or_minimal_fields": "|".join(missing_fields),
    }
    if intake_batch is not None:
        record["intake_batch"] = intake_batch
    return record


_PROVISIONAL_CSV_BASE_COLUMNS = (
    "case_id",
    "split",
    "rule_id",
    "rule_version",
    "dataset_version",
    "evidence_image_ids",
    "reference_image_id",
    "ground_truth_tier",
    "held_out_safeguard_status",
    "annotator_1_id",
    "annotator_1_outcome",
    "target_visibility",
    "supporting_evidence",
    "known_visual_limitations",
    "quality_observations",
    "reviewer_attestation",
    "annotator_2_id",
    "annotator_2_outcome",
    "reconciled_final_outcome",
    "missing_or_minimal_fields",
)


def _write_provisional_ground_truth_files(
    *,
    dataset_dir: Path,
    dataset_version: str,
    ann_id: str,
    annotated_dev: int,
    provisional_ho: int,
    outcomes_by_split: dict[str, dict[str, int]],
    missing_field_counts: dict[str, int],
    provisional_records: list[dict[str, Any]],
    extra_metadata: dict[str, Any] | None = None,
    review_methodology: Literal["dual_reviewer", "single_reviewer"] = "dual_reviewer",
    authorization_note: str | None = None,
) -> tuple[Path, Path]:
    """Write provisional or approved single-reviewer JSON and CSV artifacts cleanly."""
    is_single = review_methodology == "single_reviewer"
    prov_json = dataset_dir / (
        "single_reviewer_ground_truth.json"
        if is_single
        else "provisional_single_reviewer_ground_truth.json"
    )
    prov_csv = dataset_dir / (
        "single_reviewer_ground_truth.csv"
        if is_single
        else "provisional_single_reviewer_ground_truth.csv"
    )
    payload: dict[str, Any] = {
        "review_methodology": review_methodology,
        "ground_truth_tier": (
            "approved_single_reviewer_batch2"
            if is_single
            else "provisional_single_reviewer"
        ),
        "warning": (
            "APPROVED SINGLE-REVIEWER BATCH 2 GROUND TRUTH. Reviewer 2, agreement statistics, "
            "and adjudication are intentionally absent without fabrication."
            if is_single
            else (
                "PROVISIONAL SINGLE-REVIEWER DATASET ONLY. Reviewer 2 is absent; "
                "held_out remains strictly unverified and blocked from live/held-out evaluation."
            )
        ),
        "authorization_note": authorization_note,
        "dataset_version": dataset_version,
        "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "annotator_id": ann_id,
        "total_cases": len(provisional_records),
        "annotated_dev_count": annotated_dev,
        "provisional_held_out_count": provisional_ho,
        "outcome_counts_by_split": outcomes_by_split,
        "missing_field_counts": missing_field_counts,
        "cases": provisional_records,
    }
    if extra_metadata:
        payload.update(extra_metadata)
    _atomic_write_text(prov_json, json.dumps(payload, indent=2) + "\n")

    csv_cols = list(_PROVISIONAL_CSV_BASE_COLUMNS)
    _atomic_write_csv_dicts(
        prov_csv,
        fieldnames=csv_cols,
        rows=[{k: rec.get(k, "") for k in csv_cols} for rec in provisional_records],
    )
    return prov_json, prov_csv


def apply_single_reviewer_annotations(
    *,
    dataset_dir: Path,
    annotator1_csv: Path,
    manifest_path: Path | None = None,
    review_methodology: Literal["dual_reviewer", "single_reviewer"] = "dual_reviewer",
    authorization_note: str | None = None,
    cloud_processing_authorized: bool = False,
    permission_reference: str | None = None,
) -> SingleReviewerGroundTruthReport:
    """Record genuine Reviewer 1 judgments into provisional artifacts and manifest.json (or approved single-reviewer ground truth)."""
    from auditra.vision.evaluate import Batch2Manifest

    manifest_path = manifest_path or (dataset_dir / "manifest.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    validation = validate_annotator_submission(
        dataset_dir=dataset_dir,
        csv_path=annotator1_csv,
        require_complete=True,
        manifest_path=manifest_path,
    )
    if not validation.is_valid:
        raise ValueError(
            "Single-reviewer CSV validation failed: " + "; ".join(validation.errors[:5])
        )

    rows, _ = _read_annotator_rows_strict(annotator1_csv)
    sheet1 = {r["case_id"]: r for r in rows if r.get("case_id")}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    images_by_id = {img["image_id"]: img for img in manifest.get("images", [])}
    dataset_version = str(manifest.get("dataset_version") or "")
    valid_outcomes = {o.value for o in ProposedOutcome}

    ann_id = validation.distinct_annotator_ids[0]
    annotated_dev = 0
    provisional_ho = 0
    unannotated = 0
    outcomes_by_split: dict[str, Counter[str]] = defaultdict(Counter)
    provisional_records: list[dict[str, Any]] = []

    for case in manifest.get("test_cases", []):
        cid = case["case_id"]
        row = sheet1.get(cid)
        if row is None or row.get("expected_outcome", "").lower() not in valid_outcomes:
            unannotated += 1
            continue

        rec = _apply_single_reviewer_case_judgment(
            case=case,
            row=row,
            ann_id=ann_id,
            dataset_version=dataset_version,
            images_by_id=images_by_id,
            review_methodology=review_methodology,
        )
        split = str(case.get("split") or "")
        outcomes_by_split[split][rec["annotator_1_outcome"]] += 1
        if split == "dev":
            annotated_dev += 1
        else:
            provisional_ho += 1
        provisional_records.append(rec)

    manifest["review_methodology"] = review_methodology
    if review_methodology == "single_reviewer":
        manifest["designated_reviewer_id"] = ann_id
        manifest["single_reviewer_authorization_note"] = (
            authorization_note
            or (
                f"Official Batch 2 single-reviewer methodology approved for designated reviewer '{ann_id}'. "
                "Second reviewer, inter-annotator agreement, and reconciliation are intentionally not required."
            )
        )
        manifest["dataset_status"] = "complete" if unannotated == 0 else "incomplete"
    else:
        manifest["dataset_status"] = "incomplete"

    if cloud_processing_authorized:
        resolved_perm_ref = (permission_reference or "").strip()
        if not resolved_perm_ref:
            raise ValueError(
                "cloud_processing_authorized=True requires a non-blank permission_reference."
            )
        for img_rec in manifest.get("images", []):
            img_rec["permission_granted"] = True
            img_rec["permission_reference"] = resolved_perm_ref
            img_rec["license"] = "private-client-authorized-gemini-eval"
            prov = str(img_rec.get("provenance") or "")
            if "cloud transmission pending explicit permission" in prov:
                img_rec["provenance"] = prov.replace(
                    "cloud transmission pending explicit permission.",
                    f"cloud processing authorized ({resolved_perm_ref}).",
                )

    Batch2Manifest.model_validate(manifest)

    _backup_private_state(
        dataset_dir,
        [
            manifest_path,
            dataset_dir / "provisional_single_reviewer_ground_truth.json",
            dataset_dir / "provisional_single_reviewer_ground_truth.csv",
            dataset_dir / "single_reviewer_ground_truth.json",
            dataset_dir / "single_reviewer_ground_truth.csv",
        ],
        label=(
            "pre_approved_single_reviewer"
            if review_methodology == "single_reviewer"
            else "pre_single_reviewer"
        ),
    )
    _archive_stale_reconciled_outputs(dataset_dir, label="stale_after_single_reviewer")
    _atomic_write_text(manifest_path, json.dumps(manifest, indent=2) + "\n")

    outcomes_dict = {k: dict(v) for k, v in sorted(outcomes_by_split.items())}
    prov_json, prov_csv = _write_provisional_ground_truth_files(
        dataset_dir=dataset_dir,
        dataset_version=dataset_version,
        ann_id=ann_id,
        annotated_dev=annotated_dev,
        provisional_ho=provisional_ho,
        outcomes_by_split=outcomes_dict,
        missing_field_counts=validation.missing_field_counts,
        provisional_records=provisional_records,
        review_methodology=review_methodology,
        authorization_note=manifest.get("single_reviewer_authorization_note"),
    )

    return SingleReviewerGroundTruthReport(
        dataset_dir=str(dataset_dir.resolve()),
        annotator_id=ann_id,
        total_cases=len(manifest.get("test_cases", [])),
        annotated_dev_count=annotated_dev,
        provisional_held_out_count=provisional_ho,
        unannotated_count=unannotated,
        outcome_counts_by_split=outcomes_dict,
        missing_field_counts=validation.missing_field_counts,
        manifest_path=str(manifest_path.resolve()),
        provisional_json_path=str(prov_json.resolve()),
        provisional_csv_path=str(prov_csv.resolve()),
    )


def integrate_supplemental_single_reviewer_annotations(
    *,
    dataset_dir: Path,
    supplemental_manifest_path: Path,
    supplemental_annotator1_csv: Path,
    explicit_cue_overrides: dict[str, set[str]] | None = None,
    fallback_annotator_id: str | None = None,
) -> SupplementalIntegrationReport:
    """Validate and merge supplemental cases & Reviewer 1 annotations while preserving primary cases verbatim."""
    from auditra.vision.evaluate import Batch2Manifest

    manifest_path = dataset_dir / "manifest.json"
    prov_json_path = dataset_dir / "provisional_single_reviewer_ground_truth.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Primary manifest not found: {manifest_path}")
    if not supplemental_manifest_path.is_file():
        raise FileNotFoundError(f"Supplemental manifest not found: {supplemental_manifest_path}")
    if not prov_json_path.is_file():
        raise FileNotFoundError(f"Existing provisional ground truth not found: {prov_json_path}")

    raw_validation = validate_annotator_submission(
        dataset_dir=dataset_dir,
        csv_path=supplemental_annotator1_csv,
        require_complete=True,
        manifest_path=supplemental_manifest_path,
    )
    non_annotator_errors = [
        err for err in raw_validation.errors if not err.endswith(": missing annotator_id.")
    ]
    if non_annotator_errors:
        raise ValueError(
            "Supplemental CSV validation failed: " + "; ".join(non_annotator_errors[:5])
        )
    if raw_validation.distinct_annotator_ids:
        ann_id = raw_validation.distinct_annotator_ids[0]
        if len(raw_validation.distinct_annotator_ids) > 1:
            raise ValueError(
                f"Supplemental CSV has multiple annotator IDs: {raw_validation.distinct_annotator_ids}"
            )
    elif fallback_annotator_id and fallback_annotator_id.strip():
        ann_id = fallback_annotator_id.strip()
    else:
        raise ValueError(
            "Supplemental CSV is missing annotator_id and no explicit fallback_annotator_id was provided."
        )

    base_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    supp_manifest = json.loads(supplemental_manifest_path.read_text(encoding="utf-8"))
    existing_prov = json.loads(prov_json_path.read_text(encoding="utf-8"))

    preserved_images_count = len(base_manifest.get("images", []))
    preserved_cases_count = len(base_manifest.get("test_cases", []))
    images_by_id: dict[str, dict[str, Any]] = {
        img["image_id"]: img for img in base_manifest.get("images", [])
    }
    sha_to_image_id: dict[str, str] = {
        img["sha256_hex"]: img["image_id"] for img in base_manifest.get("images", [])
    }

    added_images = 0
    for simg in supp_manifest.get("images", []):
        iid = simg["image_id"]
        if iid in images_by_id:
            existing = images_by_id[iid]
            for fld in ("sha256_hex", "split", "outlet_id", "scene_id", "filename"):
                if existing.get(fld) != simg.get(fld):
                    raise ValueError(
                        f"Supplemental image '{iid}' conflicts on '{fld}': {simg.get(fld)} != {existing.get(fld)}"
                    )
            continue
        sha = simg.get("sha256_hex", "")
        if sha in sha_to_image_id:
            raise ValueError(
                f"Supplemental image '{iid}' duplicates SHA-256 of existing image '{sha_to_image_id[sha]}'."
            )
        img_copy = dict(simg)
        base_manifest.setdefault("images", []).append(img_copy)
        images_by_id[iid] = img_copy
        sha_to_image_id[sha] = iid
        added_images += 1

    base_manifest["present_image_count"] = len(base_manifest.get("images", []))
    base_manifest["target_image_count_max"] = max(
        int(base_manifest.get("target_image_count_max") or 0),
        base_manifest["present_image_count"],
    )

    known_rules = {r.rule_id for r in list_pilot_rules()}
    seen_case_ids = {c["case_id"] for c in base_manifest.get("test_cases", [])}
    seen_img_rule_pairs = {
        (tuple(c.get("evidence_image_ids", [])), c.get("rule_id"))
        for c in base_manifest.get("test_cases", [])
    }
    overrides = explicit_cue_overrides or {}
    overrides_used: list[str] = []

    rows, _ = _read_annotator_rows_strict(supplemental_annotator1_csv)
    sheet1 = {r["case_id"]: r for r in rows if r.get("case_id")}
    dataset_version = str(base_manifest.get("dataset_version") or "")

    existing_records: list[dict[str, Any]] = []
    for rec in existing_prov.get("cases", []):
        rec_copy = dict(rec)
        rec_copy.setdefault("intake_batch", "initial_84")
        existing_records.append(rec_copy)
    if len(existing_records) != preserved_cases_count:
        raise ValueError(
            f"Existing provisional ground truth has {len(existing_records)} cases, expected {preserved_cases_count}."
        )

    added_records: list[dict[str, Any]] = []
    for scase in supp_manifest.get("test_cases", []):
        cid = scase["case_id"]
        rule_id = scase.get("rule_id", "")
        ev_ids = list(scase.get("evidence_image_ids", []))
        if cid in seen_case_ids:
            raise ValueError(f"Duplicate supplemental case_id '{cid}'.")
        if rule_id not in known_rules:
            raise ValueError(f"Unknown canonical rule_id '{rule_id}' in supplemental case '{cid}'.")
        if not ev_ids or any(eid not in images_by_id for eid in ev_ids):
            raise ValueError(f"Supplemental case '{cid}' references missing evidence image(s): {ev_ids}.")
        pair_key = (tuple(ev_ids), rule_id)
        if pair_key in seen_img_rule_pairs:
            raise ValueError(f"Duplicate (evidence_image_ids, rule_id) pair {pair_key} in case '{cid}'.")

        for eid in ev_ids:
            img_rec = images_by_id[eid]
            if img_rec.get("split") != scase.get("split"):
                raise ValueError(
                    f"Split mismatch for supplemental case '{cid}': image '{eid}' is '{img_rec.get('split')}'."
                )
            tags = img_rec.get("scenario_tags") or []
            category = tags[0] if tags else ""
            if category in CATEGORY_MAPPING_SPEC:
                allowed = set(CATEGORY_MAPPING_SPEC[category]["candidate_rule_ids"])
                cue_allowed = set(overrides.get(eid, ()))
                if rule_id not in allowed and rule_id not in cue_allowed:
                    raise ValueError(
                        f"Rule '{rule_id}' is not applicable to category '{category}' on image '{eid}'."
                    )
                if rule_id not in allowed and rule_id in cue_allowed:
                    overrides_used.append(f"{cid}:{eid}:{rule_id}")

        row = sheet1.get(cid)
        if row is None:
            raise ValueError(f"Missing row in supplemental CSV for case '{cid}'.")

        case_copy = dict(scase)
        rec = _apply_single_reviewer_case_judgment(
            case=case_copy,
            row=row,
            ann_id=ann_id,
            dataset_version=dataset_version,
            images_by_id=images_by_id,
            raw_annotator_missing=not bool((row.get("annotator_id") or "").strip()),
            intake_batch="supplemental_41",
        )
        base_manifest.setdefault("test_cases", []).append(case_copy)
        seen_case_ids.add(cid)
        seen_img_rule_pairs.add(pair_key)
        added_records.append(rec)

    base_manifest["dataset_status"] = "incomplete"
    Batch2Manifest.model_validate(base_manifest)
    _backup_private_state(
        dataset_dir,
        [
            manifest_path,
            dataset_dir / "provisional_single_reviewer_ground_truth.json",
            dataset_dir / "provisional_single_reviewer_ground_truth.csv",
        ],
        label="pre_supplemental_integration",
    )
    _archive_stale_reconciled_outputs(dataset_dir, label="stale_after_supplemental_import")
    _atomic_write_text(manifest_path, json.dumps(base_manifest, indent=2) + "\n")

    all_records = existing_records + added_records
    annotated_dev = sum(1 for r in all_records if r.get("split") == "dev")
    provisional_ho = sum(1 for r in all_records if r.get("split") == "held_out")
    outcomes_by_split: dict[str, Counter[str]] = defaultdict(Counter)
    merged_missing: Counter[str] = Counter(existing_prov.get("missing_field_counts", {}))
    for k, v in raw_validation.missing_field_counts.items():
        merged_missing[k] += int(v)
    for r in all_records:
        outcomes_by_split[str(r["split"])][str(r["annotator_1_outcome"])] += 1

    outcomes_dict = {k: dict(v) for k, v in sorted(outcomes_by_split.items())}
    prov_json, prov_csv = _write_provisional_ground_truth_files(
        dataset_dir=dataset_dir,
        dataset_version=dataset_version,
        ann_id=ann_id,
        annotated_dev=annotated_dev,
        provisional_ho=provisional_ho,
        outcomes_by_split=outcomes_dict,
        missing_field_counts=dict(merged_missing),
        provisional_records=all_records,
        extra_metadata={
            "unique_images_count": len(base_manifest.get("images", [])),
            "preserved_initial_cases_count": preserved_cases_count,
            "integrated_supplemental_cases_count": len(added_records),
            "supplemental_raw_csv_valid": raw_validation.is_valid,
            "supplemental_raw_missing_field_counts": raw_validation.missing_field_counts,
            "explicit_cue_overrides_used": overrides_used,
        },
    )

    return SupplementalIntegrationReport(
        dataset_dir=str(dataset_dir.resolve()),
        manifest_path=str(manifest_path.resolve()),
        supplemental_manifest_path=str(supplemental_manifest_path.resolve()),
        supplemental_csv_path=str(supplemental_annotator1_csv.resolve()),
        raw_csv_valid=raw_validation.is_valid,
        raw_missing_field_counts=raw_validation.missing_field_counts,
        attributed_annotator_id=ann_id,
        preserved_primary_images_count=preserved_images_count,
        added_supplemental_images_count=added_images,
        total_unique_images_count=len(base_manifest.get("images", [])),
        preserved_primary_cases_count=preserved_cases_count,
        added_supplemental_cases_count=len(added_records),
        total_cases_count=len(all_records),
        explicit_cue_overrides_used=overrides_used,
        annotated_dev_count=annotated_dev,
        provisional_held_out_count=provisional_ho,
        outcome_counts_by_split=outcomes_dict,
        provisional_json_path=str(prov_json.resolve()),
        provisional_csv_path=str(prov_csv.resolve()),
    )


class CombinedBatchCsvReport(BaseModel):
    """Summary of combining initial and supplemental reviewer CSV batches by case_id."""

    primary_csv: str
    supplemental_csv: str
    output_csv: str
    primary_row_count: int
    supplemental_row_count: int
    combined_row_count: int
    manifest_case_count: int | None = None
    distinct_annotator_ids: list[str] = Field(default_factory=list)
    blank_annotator_rows: int = 0
    fallback_annotator_applied_rows: int = 0


def combine_annotator_csv_batches(
    *,
    primary_csv: Path,
    supplemental_csv: Path,
    output_csv: Path,
    manifest_path: Path | None = None,
    fallback_annotator_id: str | None = None,
    allow_blank_annotator: bool = False,
    require_complete: bool = True,
) -> CombinedBatchCsvReport:
    """Combine initial (84) and supplemental (41) reviewer CSVs by case_id with strict validation."""
    valid_case_ids: set[str] | None = None
    if manifest_path is not None:
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Manifest not found: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        valid_case_ids = {c["case_id"] for c in manifest.get("test_cases", [])}

    rows1, cols1 = _read_annotator_rows_strict(primary_csv)
    rows2, cols2 = _read_annotator_rows_strict(supplemental_csv)

    combined_cols: list[str] = list(cols1)
    for col in cols2:
        if col not in combined_cols:
            combined_cols.append(col)

    seen: set[str] = set()
    combined_rows: list[dict[str, str]] = []
    annotator_ids: set[str] = set()
    blank_ann_count = 0
    fallback_applied = 0
    cleaned_fallback = (
        fallback_annotator_id.strip()
        if isinstance(fallback_annotator_id, str) and fallback_annotator_id.strip()
        else None
    )

    for source_name, rows in (("primary", rows1), ("supplemental", rows2)):
        for idx, row in enumerate(rows, start=1):
            cid = (row.get("case_id") or "").strip()
            if not cid:
                raise ValueError(f"Blank case_id in {source_name} CSV at row {idx}.")
            if cid in seen:
                raise ValueError(
                    f"Duplicate or overlapping case_id '{cid}' across/within {source_name} CSV."
                )
            if valid_case_ids is not None and cid not in valid_case_ids:
                raise ValueError(
                    f"Unknown case_id '{cid}' in {source_name} CSV not present in manifest."
                )
            seen.add(cid)

            merged = {col: row.get(col, "") for col in combined_cols}
            ann_val = merged.get("annotator_id", "").strip()
            if not ann_val:
                if source_name == "supplemental" and cleaned_fallback is not None:
                    merged["annotator_id"] = cleaned_fallback
                    ann_val = cleaned_fallback
                    fallback_applied += 1
                elif allow_blank_annotator:
                    blank_ann_count += 1
                else:
                    raise ValueError(
                        f"Blank annotator_id for case '{cid}' in {source_name} CSV "
                        "(pass fallback_annotator_id only when attested)."
                    )
            if ann_val:
                annotator_ids.add(ann_val)
            combined_rows.append(merged)

    canonical_ids = {_canonical_reviewer_id(a) for a in annotator_ids}
    if len(canonical_ids) > 1:
        raise ValueError(
            f"Combined sheets contain conflicting annotator_ids: {sorted(annotator_ids)}"
        )
    if len(annotator_ids) > 1:
        raise ValueError(
            f"Combined sheets use inconsistent annotator_id casing/formatting: {sorted(annotator_ids)}"
        )

    if valid_case_ids is not None and require_complete:
        missing = sorted(valid_case_ids - seen)
        if missing:
            raise ValueError(
                f"Combined sheets are missing {len(missing)} manifest case(s): {missing[:10]}"
            )

    _atomic_write_csv_dicts(output_csv, fieldnames=combined_cols, rows=combined_rows)
    return CombinedBatchCsvReport(
        primary_csv=str(primary_csv.resolve()),
        supplemental_csv=str(supplemental_csv.resolve()),
        output_csv=str(output_csv.resolve()),
        primary_row_count=len(rows1),
        supplemental_row_count=len(rows2),
        combined_row_count=len(combined_rows),
        manifest_case_count=len(valid_case_ids) if valid_case_ids is not None else None,
        distinct_annotator_ids=sorted(annotator_ids),
        blank_annotator_rows=blank_ann_count,
        fallback_annotator_applied_rows=fallback_applied,
    )


class RedactionVerificationReport(BaseModel):
    """Summary of locally redacted evaluation copies preserving inspection criteria."""

    source_dataset_dir: str
    redacted_dataset_dir: str
    images_processed: int
    regions_masked_count: int
    exif_headers_remaining: int
    quality_degraded_image_ids: list[str] = Field(default_factory=list)
    excessive_mask_image_ids: list[str] = Field(default_factory=list)
    criteria_preserved: bool
    manifest_path: str


def prepare_redacted_evaluation_copies(
    *,
    dataset_dir: Path,
    redacted_output_dir: Path,
    region_masks_by_image_id: dict[str, list[tuple[float, float, float, float]]] | None = None,
    max_mask_fraction_per_image: float = 0.25,
) -> RedactionVerificationReport:
    """Create locally redacted pixel-only evaluation copies preserving rule criteria."""
    from auditra.vision.evaluate import Batch2Manifest

    manifest_path = dataset_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    masks = region_masks_by_image_id or {}
    redacted_output_dir.mkdir(parents=True, exist_ok=True)

    regions_masked = 0
    exif_remaining = 0
    quality_degraded: list[str] = []
    excessive_mask: list[str] = []

    for img_rec in raw_manifest.get("images", []):
        img_id = str(img_rec["image_id"])
        rel_path = str(img_rec["filename"])
        src_path = (dataset_dir / rel_path).resolve()
        if not src_path.is_relative_to(dataset_dir.resolve()) or not src_path.is_file():
            raise ValueError(f"Missing or unsafe source image path for '{img_id}': {rel_path}")
        dst_path = (redacted_output_dir / rel_path).resolve()
        if not dst_path.is_relative_to(redacted_output_dir.resolve()):
            raise ValueError(f"Unsafe target path for '{img_id}': {rel_path}")
        dst_path.parent.mkdir(parents=True, exist_ok=True)

        orig_bytes = src_path.read_bytes()
        orig_warnings = {w.code for w in assess_image_quality(orig_bytes, img_rec.get("media_type") or "image/jpeg")}

        with Image.open(src_path) as raw_im:
            oriented = ImageOps.exif_transpose(raw_im).convert("RGB")
            w, h = oriented.size
            masked_area = 0.0
            img_masks = masks.get(img_id, [])
            if img_masks:
                draw = ImageDraw.Draw(oriented)
                for x0, y0, x1, y1 in img_masks:
                    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
                        raise ValueError(f"Invalid normalized mask box {(x0, y0, x1, y1)} for '{img_id}'")
                    masked_area += (x1 - x0) * (y1 - y0)
                    draw.rectangle(
                        [int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)],
                        fill=(128, 128, 128),
                    )
                    regions_masked += 1
            if masked_area > max_mask_fraction_per_image:
                excessive_mask.append(img_id)

            buf = io.BytesIO()
            oriented.save(buf, format="JPEG", quality=92)
            out_bytes = buf.getvalue()

        with Image.open(io.BytesIO(out_bytes)) as check_im:
            if check_im.getexif():
                exif_remaining += 1
        new_warnings = {w.code for w in assess_image_quality(out_bytes, "image/jpeg")}
        if not new_warnings.issubset(orig_warnings):
            quality_degraded.append(img_id)

        dst_path.write_bytes(out_bytes)
        img_rec["sha256_hex"] = hashlib.sha256(out_bytes).hexdigest()
        img_rec["media_type"] = "image/jpeg"
        img_rec["width"] = w
        img_rec["height"] = h
        if img_masks:
            prov = str(img_rec.get("provenance") or "")
            img_rec["provenance"] = f"{prov} [locally redacted copy]"

    Batch2Manifest.model_validate(raw_manifest)
    out_manifest = redacted_output_dir / "manifest.json"
    _atomic_write_text(out_manifest, json.dumps(raw_manifest, indent=2) + "\n")

    criteria_ok = exif_remaining == 0 and len(quality_degraded) == 0 and len(excessive_mask) == 0
    return RedactionVerificationReport(
        source_dataset_dir=str(dataset_dir.resolve()),
        redacted_dataset_dir=str(redacted_output_dir.resolve()),
        images_processed=len(raw_manifest.get("images", [])),
        regions_masked_count=regions_masked,
        exif_headers_remaining=exif_remaining,
        quality_degraded_image_ids=quality_degraded,
        excessive_mask_image_ids=excessive_mask,
        criteria_preserved=criteria_ok,
        manifest_path=str(out_manifest.resolve()),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Local private dealership ZIP/CSV intake, mapping, and annotation reconciliation."
    )
    parser.add_argument("--zip-path", type=Path, help="Path to private dealership image ZIP archive.")
    parser.add_argument("--xlsx-path", type=Path, default=None, help="Optional requirements .xlsx path.")
    parser.add_argument(
        "--pilot-manifest",
        type=Path,
        default=DEFAULT_PILOT_MANIFEST_PATH,
        help="Path to committed Batch 2 pilot manifest for 75-slot reassessment.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Private output directory outside any Git worktree.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate and report without writing files.")
    parser.add_argument("--overwrite", action="store_true", help="Allow overwriting existing output.")
    parser.add_argument("--subset-target", type=int, default=DEFAULT_SUBSET_TARGET)
    parser.add_argument("--reconcile", action="store_true", help="Reconcile completed annotator CSVs.")
    parser.add_argument(
        "--apply-single-reviewer",
        action="store_true",
        help="Apply Reviewer 1 CSV into manifest and single-reviewer ground truth.",
    )
    parser.add_argument(
        "--single-reviewer-methodology",
        action="store_true",
        help="With --apply-single-reviewer, explicitly record approved Batch 2 single-reviewer methodology across dev and held_out without fabricating Reviewer 2.",
    )
    parser.add_argument(
        "--authorization-note",
        type=str,
        default=None,
        help="Optional authorization/provenance note recorded with --single-reviewer-methodology.",
    )
    parser.add_argument(
        "--cloud-processing-authorized",
        action="store_true",
        help="Explicit opt-in recording confirmed client permission for external Gemini processing on cataloged images.",
    )
    parser.add_argument(
        "--permission-reference",
        type=str,
        default=None,
        help="Written client permission reference recorded when --cloud-processing-authorized is set.",
    )
    parser.add_argument("--validate-annotations", action="store_true", help="Validate annotator CSV submissions against manifest.")
    parser.add_argument("--validate-duplicates", action="store_true", help="Validate exported near-duplicate adjudication CSV.")
    parser.add_argument("--duplicates-csv", type=Path, default=None)
    parser.add_argument("--agreement-report", action="store_true", help="Compute inter-reviewer agreement metrics.")
    parser.add_argument("--combine-batches", action="store_true", help="Combine initial and supplemental reviewer CSVs into one sheet by case_id.")
    parser.add_argument("--primary-csv", type=Path, default=None)
    parser.add_argument("--supplemental-csv", type=Path, default=None)
    parser.add_argument("--combined-csv", type=Path, default=None)
    parser.add_argument("--fallback-annotator-id", type=str, default=None)
    parser.add_argument("--allow-blank-annotator", action="store_true")
    parser.add_argument("--annotator1-csv", type=Path, default=None)
    parser.add_argument("--annotator2-csv", type=Path, default=None)
    parser.add_argument("--adjudicator-csv", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.combine_batches:
        if args.primary_csv is None or args.supplemental_csv is None or args.combined_csv is None:
            parser.error("--combine-batches requires --primary-csv, --supplemental-csv, and --combined-csv.")
        manifest_arg = args.output_dir / "manifest.json"
        comb = combine_annotator_csv_batches(
            primary_csv=args.primary_csv,
            supplemental_csv=args.supplemental_csv,
            output_csv=args.combined_csv,
            manifest_path=manifest_arg if manifest_arg.is_file() else None,
            fallback_annotator_id=args.fallback_annotator_id,
            allow_blank_annotator=bool(args.allow_blank_annotator),
        )
        print(comb.model_dump_json(indent=2))
        return 0
    if args.validate_annotations:
        reports: list[dict[str, Any]] = []
        for csv_arg in (args.annotator1_csv, args.annotator2_csv):
            if csv_arg is not None:
                reports.append(
                    validate_annotator_submission(
                        dataset_dir=args.output_dir,
                        csv_path=csv_arg,
                    ).model_dump()
                )
        if not reports:
            parser.error("--validate-annotations requires --annotator1-csv and/or --annotator2-csv.")
        print(json.dumps(reports if len(reports) > 1 else reports[0], indent=2))
        return 0 if all(r["is_valid"] for r in reports) else 1

    if args.validate_duplicates:
        if args.duplicates_csv is None:
            parser.error("--validate-duplicates requires --duplicates-csv.")
        drep = validate_near_duplicate_adjudication(csv_path=args.duplicates_csv)
        print(drep.model_dump_json(indent=2))
        return 0 if drep.is_valid else 1

    if args.agreement_report:
        if args.annotator1_csv is None or args.annotator2_csv is None:
            parser.error("--agreement-report requires both --annotator1-csv and --annotator2-csv.")
        ag = compute_inter_annotator_agreement(
            dataset_dir=args.output_dir,
            annotator1_csv=args.annotator1_csv,
            annotator2_csv=args.annotator2_csv,
        )
        print(ag.model_dump_json(indent=2))
        return 0

    if args.apply_single_reviewer:
        if args.annotator1_csv is None:
            parser.error("--apply-single-reviewer requires --annotator1-csv.")
        sr_rep = apply_single_reviewer_annotations(
            dataset_dir=args.output_dir,
            annotator1_csv=args.annotator1_csv,
            review_methodology=(
                "single_reviewer" if args.single_reviewer_methodology else "dual_reviewer"
            ),
            authorization_note=args.authorization_note,
            cloud_processing_authorized=bool(args.cloud_processing_authorized),
            permission_reference=args.permission_reference,
        )
        print(sr_rep.model_dump_json(indent=2))
        return 0

    if args.reconcile:
        if args.annotator1_csv is None or args.annotator2_csv is None:
            parser.error("--reconcile requires both --annotator1-csv and --annotator2-csv.")
        rec = reconcile_blinded_annotations(
            dataset_dir=args.output_dir,
            annotator1_csv=args.annotator1_csv,
            annotator2_csv=args.annotator2_csv,
            annotator3_decisions_csv=args.adjudicator_csv,
        )
        print(rec.model_dump_json(indent=2))
        return 0

    if args.zip_path is None:
        parser.error("--zip-path is required unless --reconcile is passed.")

    report = run_mahindra_intake(
        zip_path=args.zip_path,
        output_dir=args.output_dir,
        xlsx_path=args.xlsx_path,
        pilot_manifest_path=args.pilot_manifest,
        dry_run=args.dry_run,
        overwrite=args.overwrite,
        subset_target=args.subset_target,
    )
    print(report.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
