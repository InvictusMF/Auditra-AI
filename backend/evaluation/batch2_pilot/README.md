# Batch 2 Pilot Evaluation Dataset (`batch2_pilot`)

This directory houses the Batch 2 multi-rule evaluation structure for GitHub Issue `#11`.

## Dataset Completeness Status

> **Status: INCOMPLETE PILOT SCAFFOLD (`6 / 60–100` assets present)**
>
> - Currently present: **6 synthetic seed images** inside `dev/scene_synth_counter_01/` (reused from the verified AI-generated synthetic counter assets plus deterministic Pillow blur and low-light stress variants).
> - Currently missing: real or staged non-sensitive dealership photographs for all six canonical rules across independent outlets, plus all **`held_out/`** scenes and their required independent dual-annotator reviews.
> - Empty `.jpg` placeholders are intentionally **not** created; missing target coverage (`60–100` images) is tracked explicitly in `manifest.json` under `missing_assets`.

## Directory Layout

```text
batch2_pilot/
├── dev/                       # Development split (prompt tuning & iterative offline checks)
│   └── scene_synth_counter_01/
├── held_out/                  # Physically isolated evaluation split (currently empty; pending assets + dual review)
├── reports/                   # Generated evaluation_results.json and evaluation_results.csv outputs
├── manifest.json              # Canonical dataset & annotation manifest (dataset_version: b2-pilot-v0.1)
└── README.md                  # Dataset rules, annotation protocol, and usage guide
```

## Scene & Outlet Isolation Rule

- Every scene/outlet (`scene_id`, `outlet_id`) and any corrected before/after or derived stress-test sequence belongs strictly to **one** split (`dev` OR `held_out`).
- Images are never randomly split across `dev` and `held_out`.
- `load_batch2_manifest()` in `auditra.vision.evaluate` rejects any manifest where a `scene_id` or `outlet_id` overlaps between `dev` and `held_out`.

## Annotation Protocol

Every image and test case records:
- `expected_outcome` (`pass`, `fail`, `insufficient_evidence`, `needs_review`)
- `supporting_evidence`
- `known_visual_limitations`
- `annotation_source`
- `image_type` (`real`, `staged`, or `synthetic`), `provenance`, and `license`

### Held-Out Dual-Annotator Requirement

All `held_out` entries must include two independent annotations (`annotator_1`, `annotator_2`), explicit `agreement`, a `reconciliation_decision`, and `reconciliation_rationale` with `annotation_status: "reconciled"`. Unreviewed entries must remain `annotation_status: "pending"` with null annotator labels and are blocked from held-out benchmarking until reconciled.

## Running Evaluation (from `backend/`)

Offline mocked tests run cleanly via `pytest`:

```powershell
uv run pytest tests/test_gemini_evaluation.py -v
```

Live Gemini inference is **strictly opt-in** (requires `--live` and a configured `AUDITRA_GEMINI_API_KEY` in `backend/.env`):

```powershell
# Development split live run (writes batch2_pilot/reports/evaluation_results.{json,csv}):
uv run python -m auditra.vision.evaluate --dataset-dir evaluation/batch2_pilot --split dev --live

# Held-out live run (requires frozen config, --confirm-held-out, and reconciled held_out annotations):
uv run python -m auditra.vision.evaluate --dataset-dir evaluation/batch2_pilot --split held_out --live --confirm-held-out
```
