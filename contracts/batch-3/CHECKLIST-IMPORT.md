# Private 54-Question Checklist Import & Synthetic Fixture Contract

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

> **Strict Privacy Rule:** The repository MUST NEVER contain proprietary company names, workbook rows, proprietary wording, threshold numbers, or real photographs. This document defines the generic importer contract, private local reconciliation matrix schema, and the committed **fictional synthetic 54-question equivalent fixture** plan.

---

## 1. Authorized Private Workbook Structural Baseline

The user holds the private workbook externally (`54` questions across `5` active groups and `26` focus areas, including `2` rows lacking an explicit answer type). In future Phase 2 execution:
- All **source identifiers remain strings** (`source_group_id`, `source_focus_id`, `source_question_id`).
- Dotted identifiers (e.g., `"1.10"`, `"2.1"`) MUST **never** be cast to Python/Excel floats (preserving exact trailing zeros like `"1.10"` vs `"1.1"`).
- Missing IDs MUST **never** be invented, and questions MUST **never** be silently renumbered.

---

## 2. Normalized Persistence & Importer Rules

| Field / Rule | Importer Behavior |
|---|---|
| `source_group_id`, `source_focus_id`, `source_question_id` | Stored verbatim as strings (`VARCHAR(64)`) |
| `rule_id` / `stable_key` | Deterministic normalization (`q_<dotted_id_with_underscores>`, e.g. `"1.10"` -> `"q_1_10"`) preserving exact bijection |
| `verification_mode` | Classified/confirmed into `"visual_only"`, `"mixed"`, or `"manual_only"` |
| `required_views[]` | Array of required view slot labels & counts (`required_count >= 1`) |
| `subject_linkage`, `coverage_rule` | Preserved for guided capture & compatible same-audit view reuse |
| `reference_image_required` | Boolean; blocks `publish` until approved `reference_image_id` is attached & explicitly approved |
| `weight`, `severity`, `na_eligible` | Positive integer `weight >= 1`; `severity` in `critical|major|minor`; flagged cleanly if workbook lacks policy defaults |
| `answer_type_status` | When a row lacks an explicit answer type (`2` of `54` in target workbook), flag `"needs_human_confirmation"` on `preview`, allow draft creation with clear warning, and **block `POST /publish`** (`409 UNRESOLVED_ANSWER_TYPE`) until confirmed in draft editing |
| `source_fingerprint` | SHA-256 over canonical parsed structure ensuring safe rerun without duplicating draft rules |

### Dry-Run Preview vs. Commit
1. **`POST /api/v1/admin/checklists/import/preview`**: Returns group count (`5`), focus area count (`26`), question count (`54`), parsed hierarchy preview, missing-answer-type warnings, policy gaps, and row-level validation errors (`row_number`, `source_question_id`, `field`, `error`) with **zero database writes**. Fails with `422 CHECKLIST_IMPORT_INVALID` only if file format itself is unreadable; structural row issues return structured row-level error entries cleanly so admins can fix the spreadsheet or draft fields.
2. **`POST /api/v1/admin/checklists/import`**: Persists a `draft` checklist version atomically (rejecting duplicate versions unless caller passes `expected_source_fingerprint` idempotency match).

---

## 3. Private Local Reconciliation Matrix (External to Git Only)

When the private workbook is processed locally in Phase 2, the normalizer writes a private CSV/JSON matrix outside any Git worktree containing one row per question:
- `source_group_id`, `source_group_title`, `source_focus_id`, `source_focus_title`, `source_question_id`, `normalized_stable_key`, `raw_metadata_json`, `allowed_evidence_types`, `required_views`, `required_view_count`, `subject_linkage`, `coverage_rule`, `proposed_verification_mode`, `reference_dependency`, `weight`, `severity`, `na_eligible`, `retake_guidance`, `missing_field_warnings`, `requires_human_approval`, `content_fingerprint`.
- **Sanitized Handoff Rule:** Only aggregate structural counts (`5` groups, `26` focus areas, `54` questions, `2` blank answer-type flags, mode counts) may be shared with teammates — never raw workbook wording.

---

## 4. Committed Synthetic 54-Question Equivalent Fixture Spec (Future Phase 2)

To enable 100% offline automated testing in `backend/tests/fixtures/`, the repository will include a **completely fictional dealership retail compliance fixture** (e.g., `"Nexus Mobility Hub Inspection"`):
- Exactly `5` active hierarchical groups (`G1`..`G5`)
- Exactly `26` focus areas (`FA-1.1`..`FA-5.6`)
- Exactly `54` sparse string-ID questions including dotted zero-trailing IDs (e.g., `"1.1"`, `"1.10"`, `"2.10"`), multi-view requirements (`required_count >= 2`), `manual_only` & `mixed` items, `reference_image_required = true` items, `na_eligible = true` items, and `2` rows intentionally missing explicit answer types to test publish blocking!
- One auditor decision per rule per audit regardless of how many view-slot images are uploaded (`>= 20` total images across multiple upload batches).
