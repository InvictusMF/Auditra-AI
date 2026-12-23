"""Reusable Excel checklist importer, dry-run validator, version diff, and synthetic 54-Q builder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
import re
from typing import Any
import zipfile

from fastapi import status
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import (
    Checklist,
    ChecklistGroup,
    ChecklistRule,
    FocusArea,
    RequiredViewSlot,
)
from auditra.schemas.batch3 import (
    ChecklistImportIssueDto,
    ChecklistImportPreviewDto,
    ChecklistImportRulePreviewDto,
    ChecklistImportResultDto,
    ChecklistVersionDiffDto,
    ChecklistVersionDiffItemDto,
)

MAX_CHECKLIST_XLSX_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_UNCOMPRESSED_XML_BYTES = 30 * 1024 * 1024  # 30 MiB zip bomb guard
MAX_ROWS_TO_SCAN = 2000

_HEADER_ALIASES: dict[str, set[str]] = {
    "group_id": {"group_id", "group_code", "source_group_id", "group_no"},
    "group_title": {"group_title", "group_name", "group", "category"},
    "focus_id": {"focus_id", "focus_area_id", "source_focus_id", "focus_code"},
    "focus_title": {"focus_area", "focus_area_title", "focus_title", "focus_name"},
    "question_id": {"question_id", "source_question_id", "q_id", "rule_code", "id"},
    "title": {"title", "question_title", "rule_title"},
    "criterion": {"criterion", "question", "requirement", "description", "question_text"},
    "answer_type": {"answer_type", "verification_mode", "evaluation_mode", "mode"},
    "required_view": {"required_view", "required_views", "evidence_prompt", "photo_instruction"},
    "weight": {"weight", "points", "score_weight"},
    "severity": {"severity", "risk", "criticality"},
    "na_eligible": {"na_eligible", "na_allowed", "allow_na"},
    "reference_image_required": {"reference_image_required", "reference_required", "needs_reference"},
    "retake_guidance": {"retake_guidance", "guidance"},
    "subject_linkage": {"subject_linkage", "coverage_rule"},
}


@dataclass(slots=True)
class ParsedChecklistData:
    preview: ChecklistImportPreviewDto
    groups: list[tuple[str, str, int]]  # (source_group_id, title, display_order)
    focus_areas: list[tuple[str, str, str, int]]  # (source_focus_id, source_group_id, title, display_order)
    rules: list[ChecklistImportRulePreviewDto]


def _norm_header(raw: Any) -> str:
    if raw is None:
        return ""
    return re.sub(r"[^a-z0-9]+", "_", str(raw).strip().lower()).strip("_")


def _extract_raw_identifier(cell: Any) -> str:
    """Extract raw numeric or dotted/string identifiers without dropping trailing zeros."""
    val = cell.value
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, bool):
        return str(val).lower()
    if isinstance(val, (int, float)):
        fmt = str(getattr(cell, "number_format", "") or "")
        if "." in fmt and ("0" in fmt or "#" in fmt):
            dec_part = fmt.split(".", 1)[1].split(";", 1)[0]
            decimals = sum(1 for ch in dec_part if ch in ("0", "#"))
            if 0 < decimals <= 6:
                return f"{float(val):.{decimals}f}"
        if isinstance(val, int) or val.is_integer():
            return str(int(val))
        return repr(val).rstrip("0").rstrip(".") if "." in repr(val) else str(val)
    return str(val).strip()


def _parse_bool(raw: Any, *, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    txt = str(raw).strip().lower()
    if txt in {"true", "yes", "y", "1"}:
        return True
    if txt in {"false", "no", "n", "0", ""}:
        return False
    return default


def _normalize_verification_mode(raw: Any) -> tuple[str, str, bool]:
    """Return `(verification_mode, answer_type_status, is_unrecognized)`."""
    if raw is None or not str(raw).strip():
        return ("manual_only", "needs_human_confirmation", False)
    txt = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "visual_only": "visual_only",
        "photo": "visual_only",
        "visual": "visual_only",
        "image_only": "visual_only",
        "mixed": "mixed",
        "hybrid": "mixed",
        "visual_and_manual": "mixed",
        "manual_only": "manual_only",
        "manual": "manual_only",
        "document_or_manual": "manual_only",
    }
    if txt in mapping:
        return (mapping[txt], "confirmed", False)
    return ("manual_only", "needs_human_confirmation", True)


def _compute_rule_fingerprint(rule: ChecklistImportRulePreviewDto) -> str:
    payload = {
        "stable_key": rule.stable_key,
        "title": rule.title,
        "criterion": rule.criterion,
        "verification_mode": rule.verification_mode,
        "weight": rule.weight,
        "severity": rule.severity,
        "na_eligible": rule.na_eligible,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def parse_checklist_xlsx(
    xlsx_bytes: bytes,
    *,
    filename: str = "checklist.xlsx",
    session: Session | None = None,
) -> ParsedChecklistData:
    """Safely parse and validate an Excel checklist workbook in read-only memory."""
    if len(xlsx_bytes) > MAX_CHECKLIST_XLSX_BYTES:
        raise ApiError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "PAYLOAD_TOO_LARGE",
            f"Checklist workbook exceeds {MAX_CHECKLIST_XLSX_BYTES} bytes.",
        )
    if not xlsx_bytes:
        raise ApiError(status.HTTP_422_UNPROCESSABLE_CONTENT, "INVALID_WORKBOOK", "Uploaded workbook is empty.")

    source_sha256 = hashlib.sha256(xlsx_bytes).hexdigest()

    try:
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
            total_uncompressed = sum(info.file_size for info in zf.infolist())
            if total_uncompressed > MAX_UNCOMPRESSED_XML_BYTES:
                raise ApiError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "INVALID_WORKBOOK",
                    "Workbook decompressed payload exceeds safety limit.",
                )
    except zipfile.BadZipFile as exc:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_WORKBOOK",
            "Uploaded file is not a valid .xlsx workbook.",
        ) from exc

    try:
        wb = load_workbook(io.BytesIO(xlsx_bytes), read_only=False, data_only=True)
    except Exception as exc:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "INVALID_WORKBOOK",
            f"Failed to parse Excel workbook: {exc}",
        ) from exc

    try:
        selected_ws = None
        col_map: dict[str, int] = {}
        header_row_idx = 0
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            for r_idx in range(1, min(ws.max_row, 20) + 1):
                candidate_map: dict[str, int] = {}
                for c_idx in range(1, min(ws.max_column, 50) + 1):
                    norm = _norm_header(ws.cell(r_idx, c_idx).value)
                    if not norm:
                        continue
                    for field_name, aliases in _HEADER_ALIASES.items():
                        if norm in aliases and field_name not in candidate_map:
                            candidate_map[field_name] = c_idx
                if "question_id" in candidate_map and ("criterion" in candidate_map or "title" in candidate_map):
                    selected_ws = ws
                    col_map = candidate_map
                    header_row_idx = r_idx
                    break
            if selected_ws is not None:
                break

        if selected_ws is None:
            raise ApiError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "INVALID_WORKBOOK",
                "Could not locate checklist header columns (question_id, title/criterion).",
            )

        row_errors: list[ChecklistImportIssueDto] = []
        warnings: list[ChecklistImportIssueDto] = []
        parsed_rules: list[ChecklistImportRulePreviewDto] = []
        seen_qids: set[str] = set()
        seen_groups: dict[str, tuple[str, int]] = {}
        seen_focus: dict[str, tuple[str, str, int]] = {}

        max_scan = min(selected_ws.max_row, header_row_idx + MAX_ROWS_TO_SCAN)
        display_order = 0
        for r_idx in range(header_row_idx + 1, max_scan + 1):
            row_values = [selected_ws.cell(r_idx, c).value for c in range(1, min(selected_ws.max_column, 50) + 1)]
            if all(v is None or str(v).strip() == "" for v in row_values):
                continue

            qid = _extract_raw_identifier(selected_ws.cell(r_idx, col_map["question_id"]))
            if not qid:
                row_errors.append(
                    ChecklistImportIssueDto(
                        row_number=r_idx,
                        column="question_id",
                        code="MISSING_QUESTION_ID",
                        message="Question row is missing source question identifier.",
                    )
                )
                continue
            if qid in seen_qids:
                row_errors.append(
                    ChecklistImportIssueDto(
                        row_number=r_idx,
                        column="question_id",
                        code="DUPLICATE_QUESTION_ID",
                        message=f"Duplicate source question identifier '{qid}'.",
                    )
                )
                continue
            seen_qids.add(qid)

            gid = (
                _extract_raw_identifier(selected_ws.cell(r_idx, col_map["group_id"]))
                if "group_id" in col_map
                else "G1"
            ) or "G1"
            g_title = (
                str(selected_ws.cell(r_idx, col_map["group_title"]).value or "").strip()
                if "group_title" in col_map
                else f"Group {gid}"
            ) or f"Group {gid}"

            fid = (
                _extract_raw_identifier(selected_ws.cell(r_idx, col_map["focus_id"]))
                if "focus_id" in col_map
                else f"{gid}.1"
            ) or f"{gid}.1"
            f_title = (
                str(selected_ws.cell(r_idx, col_map["focus_title"]).value or "").strip()
                if "focus_title" in col_map
                else f"Focus {fid}"
            ) or f"Focus {fid}"

            raw_title = str(selected_ws.cell(r_idx, col_map["title"]).value or "").strip() if "title" in col_map else ""
            raw_crit = (
                str(selected_ws.cell(r_idx, col_map["criterion"]).value or "").strip()
                if "criterion" in col_map
                else ""
            )
            title = raw_title or (raw_crit[:120] if raw_crit else "")
            criterion = raw_crit or raw_title
            if not title or not criterion:
                row_errors.append(
                    ChecklistImportIssueDto(
                        row_number=r_idx,
                        column="criterion",
                        code="MISSING_CRITERION",
                        message=f"Question '{qid}' is missing title/criterion text.",
                    )
                )
                continue

            req_view = (
                str(selected_ws.cell(r_idx, col_map["required_view"]).value or "").strip()
                if "required_view" in col_map
                else ""
            ) or f"Clear front-facing evidence for question {qid}"

            raw_mode = selected_ws.cell(r_idx, col_map["answer_type"]).value if "answer_type" in col_map else None
            ver_mode, answer_status, bad_mode = _normalize_verification_mode(raw_mode)
            if bad_mode:
                row_errors.append(
                    ChecklistImportIssueDto(
                        row_number=r_idx,
                        column="answer_type",
                        code="INVALID_ANSWER_TYPE",
                        message=f"Unsupported answer type '{raw_mode}' on question '{qid}'.",
                    )
                )
                continue
            if answer_status == "needs_human_confirmation":
                warnings.append(
                    ChecklistImportIssueDto(
                        row_number=r_idx,
                        column="answer_type",
                        code="UNRESOLVED_ANSWER_TYPE",
                        message=f"Question '{qid}' has blank answer type and requires human confirmation before publish.",
                    )
                )

            raw_weight = selected_ws.cell(r_idx, col_map["weight"]).value if "weight" in col_map else None
            if raw_weight is None or str(raw_weight).strip() == "":
                weight = 1
                warnings.append(
                    ChecklistImportIssueDto(
                        row_number=r_idx,
                        column="weight",
                        code="DEFAULTED_WEIGHT",
                        message=f"Question '{qid}' missing explicit weight; defaulted to 1 in draft.",
                    )
                )
            else:
                try:
                    w_float = float(raw_weight)
                    if not w_float.is_integer() or int(w_float) < 1:
                        raise ValueError("non-positive or non-integer")
                    weight = int(w_float)
                except (TypeError, ValueError):
                    row_errors.append(
                        ChecklistImportIssueDto(
                            row_number=r_idx,
                            column="weight",
                            code="INVALID_WEIGHT",
                            message=f"Question '{qid}' has invalid weight '{raw_weight}'.",
                        )
                    )
                    continue

            raw_sev = selected_ws.cell(r_idx, col_map["severity"]).value if "severity" in col_map else None
            if raw_sev is None or not str(raw_sev).strip():
                severity = "major"
                warnings.append(
                    ChecklistImportIssueDto(
                        row_number=r_idx,
                        column="severity",
                        code="DEFAULTED_SEVERITY",
                        message=f"Question '{qid}' missing explicit severity; defaulted to 'major' in draft.",
                    )
                )
            else:
                sev_norm = str(raw_sev).strip().lower()
                if sev_norm not in {"critical", "major", "minor"}:
                    row_errors.append(
                        ChecklistImportIssueDto(
                            row_number=r_idx,
                            column="severity",
                            code="INVALID_SEVERITY",
                            message=f"Question '{qid}' has invalid severity '{raw_sev}'.",
                        )
                    )
                    continue
                severity = sev_norm

            na_eligible = (
                _parse_bool(selected_ws.cell(r_idx, col_map["na_eligible"]).value, default=False)
                if "na_eligible" in col_map
                else False
            )
            ref_required = (
                _parse_bool(selected_ws.cell(r_idx, col_map["reference_image_required"]).value, default=False)
                if "reference_image_required" in col_map
                else False
            )
            retake_guidance = (
                str(selected_ws.cell(r_idx, col_map["retake_guidance"]).value or "").strip() or None
                if "retake_guidance" in col_map
                else None
            )
            subject_linkage = (
                str(selected_ws.cell(r_idx, col_map["subject_linkage"]).value or "").strip() or None
                if "subject_linkage" in col_map
                else None
            )

            if gid not in seen_groups:
                seen_groups[gid] = (g_title, len(seen_groups) + 1)
            if fid not in seen_focus:
                seen_focus[fid] = (gid, f_title, len(seen_focus) + 1)

            display_order += 1
            safe_qid = re.sub(r"[^a-zA-Z0-9._-]+", "_", qid)
            rule_id = f"rule_q_{safe_qid}"
            stable_key = f"q:{qid}"
            parsed_rules.append(
                ChecklistImportRulePreviewDto(
                    rule_id=rule_id,
                    source_group_id=gid,
                    group_title=g_title,
                    source_focus_id=fid,
                    focus_area_title=f_title,
                    source_question_id=qid,
                    stable_key=stable_key,
                    title=title[:255],
                    category=re.sub(r"[^a-z0-9]+", "_", g_title.lower()).strip("_")[:64] or "dealership_standard",
                    criterion=criterion,
                    required_view=req_view,
                    verification_mode=ver_mode,  # type: ignore[arg-type]
                    answer_type_status=answer_status,  # type: ignore[arg-type]
                    weight=weight,
                    severity=severity,  # type: ignore[arg-type]
                    na_eligible=na_eligible,
                    reference_image_required=ref_required,
                    display_order=display_order,
                    retake_guidance=retake_guidance,
                    subject_linkage=subject_linkage,
                )
            )
    finally:
        wb.close()

    if not parsed_rules and not row_errors:
        row_errors.append(
            ChecklistImportIssueDto(
                row_number=header_row_idx,
                code="EMPTY_CHECKLIST",
                message="Workbook contains zero question rows.",
            )
        )

    canonical_fp_payload = [
        {
            "gid": r.source_group_id,
            "fid": r.source_focus_id,
            "qid": r.source_question_id,
            "title": r.title,
            "criterion": r.criterion,
            "mode": r.verification_mode,
            "weight": r.weight,
            "severity": r.severity,
        }
        for r in parsed_rules
    ]
    source_fp = hashlib.sha256(
        json.dumps(canonical_fp_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    existing_cid: str | None = None
    existing_ver: str | None = None
    if session is not None and parsed_rules and not row_errors:
        existing = session.execute(
            select(Checklist).where(Checklist.source_fingerprint == source_fp).limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            existing_cid = existing.checklist_id
            existing_ver = existing.version

    confirmed_cnt = sum(1 for r in parsed_rules if r.answer_type_status == "confirmed")
    unresolved_cnt = sum(1 for r in parsed_rules if r.answer_type_status == "needs_human_confirmation")

    groups_list = [(gid, title, order) for gid, (title, order) in seen_groups.items()]
    focus_list = [(fid, gid, title, order) for fid, (gid, title, order) in seen_focus.items()]

    preview = ChecklistImportPreviewDto(
        valid=len(row_errors) == 0,
        source_filename=filename,
        source_sha256=source_sha256,
        source_fingerprint=source_fp,
        already_imported=existing_cid is not None,
        existing_checklist_id=existing_cid,
        existing_version=existing_ver,
        group_count=len(groups_list),
        focus_area_count=len(focus_list),
        question_count=len(parsed_rules),
        confirmed_answer_type_count=confirmed_cnt,
        unresolved_answer_type_count=unresolved_cnt,
        row_errors=row_errors,
        warnings=warnings,
        rules=parsed_rules,
    )
    return ParsedChecklistData(
        preview=preview,
        groups=groups_list,
        focus_areas=focus_list,
        rules=parsed_rules,
    )


def commit_checklist_import(
    session: Session,
    *,
    parsed: ParsedChecklistData,
    checklist_id: str,
    version: str,
    title: str,
    description: str | None,
    actor_user_id: str,
    allow_duplicate_fingerprint: bool = False,
) -> ChecklistImportResultDto:
    """Persist a validated imported checklist workbook as a draft version."""
    if not parsed.preview.valid:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "CHECKLIST_IMPORT_INVALID",
            "Checklist workbook failed validation.",
            details=[e.model_dump() for e in parsed.preview.row_errors],
        )

    cid = checklist_id.strip()
    ver = version.strip()
    if session.get(Checklist, (cid, ver)) is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "CONFLICT",
            f"Checklist '{cid}' version '{ver}' already exists.",
        )

    if not allow_duplicate_fingerprint:
        dup = session.execute(
            select(Checklist).where(Checklist.source_fingerprint == parsed.preview.source_fingerprint).limit(1)
        ).scalar_one_or_none()
        if dup is not None:
            raise ApiError(
                status.HTTP_409_CONFLICT,
                "DUPLICATE_CHECKLIST_IMPORT",
                f"Workbook content fingerprint matches existing '{dup.checklist_id}' version '{dup.version}'.",
                details={"existing_checklist_id": dup.checklist_id, "existing_version": dup.version},
            )

    checklist = Checklist(
        checklist_id=cid,
        version=ver,
        title=" ".join(title.split()) or "Imported Dealership Checklist",
        description=description.strip() if description else None,
        status="draft",
        source_kind="imported",
        source_fingerprint=parsed.preview.source_fingerprint,
        revision=1,
        created_by=actor_user_id,
    )
    session.add(checklist)
    session.flush()

    group_id_by_source: dict[str, str] = {}
    for src_gid, g_title, g_order in parsed.groups:
        grp_pk = f"grp_{re.sub(r'[^a-zA-Z0-9._-]+', '_', src_gid)}"[:64]
        group_id_by_source[src_gid] = grp_pk
        session.add(
            ChecklistGroup(
                group_id=grp_pk,
                checklist_id=cid,
                checklist_version=ver,
                source_group_id=src_gid,
                title=g_title[:255],
                display_order=g_order,
            )
        )
    session.flush()

    focus_id_by_source: dict[str, str] = {}
    for src_fid, src_gid, f_title, f_order in parsed.focus_areas:
        foc_pk = f"foc_{re.sub(r'[^a-zA-Z0-9._-]+', '_', src_fid)}"[:64]
        focus_id_by_source[src_fid] = foc_pk
        session.add(
            FocusArea(
                focus_area_id=foc_pk,
                group_id=group_id_by_source[src_gid],
                checklist_id=cid,
                checklist_version=ver,
                source_focus_id=src_fid,
                title=f_title[:255],
                display_order=f_order,
            )
        )
    session.flush()

    for rule in parsed.rules:
        focus_pk = focus_id_by_source[rule.source_focus_id]
        session.add(
            ChecklistRule(
                checklist_id=cid,
                version=ver,
                rule_id=rule.rule_id,
                title=rule.title,
                category=rule.category,
                criterion=rule.criterion,
                required_view=rule.required_view,
                evidence_required=True,
                weight=rule.weight,
                severity=rule.severity,
                na_eligible=rule.na_eligible,
                reference_image_required=rule.reference_image_required,
                display_order=rule.display_order,
                focus_area_id=focus_pk,
                source_group_id=rule.source_group_id,
                source_focus_id=rule.source_focus_id,
                source_question_id=rule.source_question_id,
                stable_key=rule.stable_key,
                verification_mode=rule.verification_mode,
                retake_guidance=rule.retake_guidance,
                subject_linkage=rule.subject_linkage,
                answer_type_status=rule.answer_type_status,
                rule_fingerprint=_compute_rule_fingerprint(rule),
            )
        )
        session.flush()
        session.add(
            RequiredViewSlot(
                view_slot_id=f"slot_{rule.rule_id}_primary"[:64],
                checklist_id=cid,
                checklist_version=ver,
                rule_id=rule.rule_id,
                slot_label=f"{rule.title[:180]} - {rule.required_view[:60]}",
                required_count=1,
                display_order=1,
            )
        )

    session.flush()
    return ChecklistImportResultDto(
        checklist_id=cid,
        version=ver,
        title=checklist.title,
        status=checklist.status,
        revision=checklist.revision,
        source_kind=checklist.source_kind,
        source_fingerprint=parsed.preview.source_fingerprint,
        group_count=parsed.preview.group_count,
        focus_area_count=parsed.preview.focus_area_count,
        question_count=parsed.preview.question_count,
        unresolved_answer_type_count=parsed.preview.unresolved_answer_type_count,
        warnings=parsed.preview.warnings,
    )


def diff_checklist_versions(
    session: Session,
    *,
    checklist_id: str,
    base_version: str,
    target_version: str,
) -> ChecklistVersionDiffDto:
    """Compare rules between two versions of the same checklist."""
    base = session.get(Checklist, (checklist_id, base_version))
    target = session.get(Checklist, (checklist_id, target_version))
    if base is None or target is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Checklist version not found.")
    base_map = {r.rule_id: r for r in base.rules}
    target_map = {r.rule_id: r for r in target.rules}

    items: list[ChecklistVersionDiffItemDto] = []
    added = removed = modified = 0
    for rid in sorted(set(base_map) | set(target_map)):
        if rid not in base_map:
            added += 1
            items.append(ChecklistVersionDiffItemDto(rule_id=rid, change_type="added", changed_fields=["*"]))
        elif rid not in target_map:
            removed += 1
            items.append(ChecklistVersionDiffItemDto(rule_id=rid, change_type="removed", changed_fields=["*"]))
        else:
            b, t = base_map[rid], target_map[rid]
            changed: list[str] = []
            for field in (
                "title",
                "criterion",
                "required_view",
                "verification_mode",
                "weight",
                "severity",
                "na_eligible",
                "reference_image_required",
                "reference_image_id",
                "answer_type_status",
                "display_order",
            ):
                if getattr(b, field) != getattr(t, field):
                    changed.append(field)
            if changed:
                modified += 1
                items.append(ChecklistVersionDiffItemDto(rule_id=rid, change_type="modified", changed_fields=changed))

    return ChecklistVersionDiffDto(
        checklist_id=checklist_id,
        base_version=base_version,
        target_version=target_version,
        added_count=added,
        removed_count=removed,
        modified_count=modified,
        items=items,
    )


def build_synthetic_54_question_xlsx_bytes(*, include_hidden_cols: bool = True) -> bytes:
    """Build a purely fictional 54-question, 5-group, 26-focus-area, 2-blank-mode dealership test workbook."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Retail_Standard_Eval"
    headers = [
        "group_id",
        "group_title",
        "internal_notes_hidden",
        "focus_id",
        "focus_area_title",
        "legacy_ref_hidden",
        "question_id",
        "title",
        "criterion",
        "answer_type",
        "required_view",
        "weight",
        "severity",
        "na_eligible",
        "reference_image_required",
    ]
    ws.append(headers)
    if include_hidden_cols:
        ws.column_dimensions["C"].hidden = True
        ws.column_dimensions["F"].hidden = True

    # Distribute 26 focus areas and 54 fictional questions cleanly across 5 groups:
    # G1: 5 focus areas -> 11 questions; G2: 5 focus areas -> 11 questions;
    # G3: 5 focus areas -> 11 questions; G4: 5 focus areas -> 10 questions; G5: 6 focus areas -> 11 questions
    focus_counts_per_group = [5, 5, 5, 5, 6]  # sum = 26
    questions_per_group = [11, 11, 11, 10, 11]  # sum = 54
    q_global = 0
    group_names = [
        "Exterior Brand Presence",
        "Customer Welcome Zone",
        "Product Showcase Bay",
        "Service Reception Desk",
        "Backstage Workshop Safety",
    ]

    for g_idx, (f_count, q_target) in enumerate(zip(focus_counts_per_group, questions_per_group), start=1):
        gid = f"{g_idx}.0"  # dotted numeric-style identifier test
        g_name = group_names[g_idx - 1]
        for q_local in range(1, q_target + 1):
            q_global += 1
            f_local = ((q_local - 1) % f_count) + 1
            fid = f"{g_idx}.{f_local}"
            # Sparse numbering on every 10th question + trailing zero decimal test
            qid_num = q_local * 10 if q_local % 3 == 0 else q_local
            qid = f"{g_idx}.{f_local}.{qid_num}"
            # Two blank answer types: q_global in (12, 37)
            if q_global in (12, 37):
                ans_type = ""
            elif q_global % 2 == 0:
                ans_type = "mixed"
            else:
                ans_type = "visual_only"

            severity = "critical" if q_global % 9 == 1 else ("minor" if q_global % 4 == 0 else "major")
            weight = 5 if severity == "critical" else (1 if severity == "minor" else 3)
            ws.append(
                [
                    gid,
                    g_name,
                    f"synthetic_hidden_col_c_{q_global}",
                    fid,
                    f"Synthetic Focus {g_idx}-{f_local}",
                    f"synthetic_hidden_col_f_{q_global}",
                    qid,
                    f"Fictional Inspection Standard {qid}",
                    f"Ensure synthetic display area {qid} matches fictional CleanStore guideline.",
                    ans_type,
                    f"Capture full synthetic zone {qid} clearly.",
                    weight,
                    severity,
                    "true" if q_global % 7 == 0 else "false",
                    "true" if q_global in (1, 15) else "false",
                ]
            )
    # Enforce Excel float number format "0.0" on group_id column to verify trailing-zero retention
    for row in range(2, ws.max_row + 1):
        c = ws.cell(row=row, column=1)
        if c.value and str(c.value).endswith(".0"):
            c.value = float(str(c.value))
            c.number_format = "0.0"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
