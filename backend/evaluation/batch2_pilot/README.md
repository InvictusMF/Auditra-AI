# Batch 2 Pilot Evaluation Dataset (`batch2_pilot`)

This directory houses the Batch 2 multi-rule evaluation structure for GitHub Issue `#11`.

## Dataset Completeness Status

> **Status: INCOMPLETE PILOT SCAFFOLD (`6` synthetic `dev` seed assets present; `0 / 75` real/staged planned acquisitions collected; `75` remaining toward `81`-photo target)**
>
> - **Currently present (`dev/scene_synth_counter_01/`):** **6 synthetic seed images** preserved unchanged from Batch 1 synthetic counter assets plus deterministic Pillow blur and low-light stress variants (`7` evaluation-ready dev seed `test_cases`).
> - **Planned additional acquisitions (`planned_acquisitions[]` in `manifest.json`):** **75 real or physically staged dealership slots** (`37 dev` + `38 held_out`) tracked in [`ACQUISITION_PLAN.md`](ACQUISITION_PLAN.md) with `collection_status: "needed"`. Planned slots are **never** counted as collected photographs.
> - **Remaining gap:** `75` real/staged photographs plus paired split-local reference baselines (`reference_images[]`) and independent dual-annotator `held_out` reviews. Empty `.jpg` placeholders are intentionally **not** created.

---

## Directory Layout

```text
batch2_pilot/
├── dev/                       # Development split (prompt tuning & iterative offline checks)
│   └── scene_synth_counter_01/
├── held_out/                  # Physically isolated evaluation split (pending assets + dual review)
├── reports/                   # Generated evaluation_results.{json,csv} and intake_validation_report.json
├── ACQUISITION_PLAN.md        # 75-slot acquisition & dual-annotation plan (6 + 75 = 81 total)
├── manifest.json              # Canonical dataset, planned_acquisitions, and annotation manifest (b2-pilot-v0.1)
└── README.md                  # Intake protocol, lifecycle definitions, annotation rules, and CLI usage
```

---

## Dataset Lifecycle Stages

Every planned slot, image, and evaluation case transitions explicitly through separate collection and annotation states:

| Stage | Meaning |
|---|---|
| `needed` | Planned slot (`planned_acquisitions[]`) without a valid decoded file on disk (never counted as collected). |
| `collected` | Image file exists under `<split>/`, decodes cleanly (JPEG/PNG/WebP), within size/pixel bounds, with SHA-256 recorded. |
| `annotated` | Required single review (`dev`) or partial/complete blind annotator records (`held_out`) submitted. |
| `reconciled` | Both independent `held_out` annotators submitted and any disagreement has a separate reconciliation decision without overwriting original labels. |
| `evaluation_ready` | Passes **all** asset, hash, duplicate, provenance/permission, split-isolation, reference baseline, and annotation gates. |

---

## Intake Metadata & Provenance Requirements

When ingesting a photograph to fulfill a `planned_acquisitions[]` slot into `images[]` inside `manifest.json`:

1. **Preserve the 6 existing synthetic seeds:** Do not overwrite, delete, or reclassify `dev/scene_synth_counter_01/*`.
2. **Acquisition & file path:** Set `acquisition_id` to match its planned slot in `planned_acquisitions[]` (matching `split` and `rule_id`), save the image strictly under `dev/` or `held_out/`, and update `collection_status: "collected"` on the corresponding planned slot only after the file exists.
3. **Asset integrity & hash:** Record decoded dimensions (`width`, `height`), `media_type`, and `sha256_hex`. `validate_batch2_intake()` recomputes SHA-256 from bytes on disk and rejects corrupt images or hash/dimension mismatches.
4. **Provenance & permissions:** Populate non-blank `provenance`, non-pending `license`, and (`real`/`staged` photos) `permission_granted: true` plus `permission_reference`. Use pseudonymous `scene_id` and `outlet_id` values with zero faces, license plates, or dealer PII.
5. **Duplicates:** Duplicate image hashes are flagged automatically. Intentional duplicate-submission test captures (`acq_dev_cnt_07`, `acq_ho_cnt_06`) must set `is_duplicate_submission: true` and `duplicate_of_image_id`, and are excluded from `independent_collected_image_count`.

### Split & Reference Baseline Rules

- **Strict split isolation:** Every `scene_id`, `outlet_id`, before/after correction pair, stress-variant group, duplicate capture, and paired reference baseline must reside exclusively in either `dev` or `held_out`.
- **`rule_reference_display_match` baselines:** Every comparison image/case requires an approved `reference_image_id` cataloged under `reference_images[]` inside the **same split**, with its own file integrity, `provenance`, `license`, and `permission_granted` / `permission_reference` recorded.

---

## Annotation & Held-Out Dual-Review Protocol

- **`dev` entries:** Require non-blank `supporting_evidence`, `known_visual_limitations`, `annotation_source`, `annotation.expected_outcome == expected_outcome`, and `annotation_status: "annotated_single"` (or `"reconciled"`).
- **`held_out` entries:** Require two **distinct** submitted reviewers (`annotator_1` and `annotator_2`), explicit `agreement` (`"agree"` or `"disagree"`), `reconciliation_decision`, non-blank `reconciliation_rationale`, and `annotation_status: "reconciled"`.
  - When `annotator_1.label != annotator_2.label`, reconciliation must supply a separate `reconciliation_decision` + `reconciliation_rationale` **without overwriting** either original annotator label.
  - Unreviewed entries must stay `annotation_status: "pending"` and are blocked from held-out evaluation.

---

## Reproducible Intake Validation & Evaluation Commands (from `backend/`)

Run intake validation and generate `evaluation/batch2_pilot/reports/intake_validation_report.json` (PowerShell):

```powershell
# Validate dataset intake, hashes, provenance/permissions, split isolation, references, and annotations:
python -m uv run python -m auditra.vision.evaluate --validate-intake

# Fail with exit code 1 if any of the 75 planned acquisitions are still missing (--require-complete):
python -m uv run python -m auditra.vision.evaluate --validate-intake --require-complete
```

Run offline intake & evaluation regression tests:

```powershell
python -m uv run pytest tests/test_batch2_intake.py tests/test_gemini_evaluation.py -v
```

Live Gemini inference remains **strictly opt-in** (requires `--live` and a configured `AUDITRA_GEMINI_API_KEY` in `backend/.env`):

```powershell
# Development split live run:
python -m uv run python -m auditra.vision.evaluate --dataset-dir evaluation/batch2_pilot --split dev --live

# Held-out live run (requires frozen config, --confirm-held-out, and reconciled held_out annotations):
python -m uv run python -m auditra.vision.evaluate --dataset-dir evaluation/batch2_pilot --split held_out --live --confirm-held-out
```
