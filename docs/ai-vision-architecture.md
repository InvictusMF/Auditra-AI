# Auditra AI Vision Architecture (Batch 1 & Batch 2)

This document describes the AI vision subsystem in `backend/src/auditra/vision/` and its Batch 2 worker/upload integration. It distinguishes **implemented modules and runtime wiring** from **pending dataset collection and live evaluation**.

---

## Authority & Isolation Boundaries

1. **Advisory-Only AI:** Vision outputs are always advisory proposals (`advisory_only: true`). Deterministic Python services own audit scoring, state transitions, corrective task creation, and retry scheduling; human auditors retain final approval/rejection authority.
2. **Contract Isolation:** `backend/src/auditra/vision/contracts.py` contains only Pydantic/standard-library models and protocols and is tested to import without FastAPI, SQLAlchemy, psycopg, storage backends, or `google.genai`.
3. **Privacy & Security:** API keys, raw image bytes, base64 payloads, and PII must never be logged or exposed in error messages or responses.

---

## Implementation Status

| Component | Module | Status |
|---|---|---|
| Batch 1 & Batch 2 Contracts | `backend/src/auditra/vision/contracts.py` | Implemented |
| Deterministic Image Quality | `backend/src/auditra/vision/quality.py` | Implemented |
| Six-Rule Pilot Catalog & Rule Validation | `backend/src/auditra/vision/rules.py` | Implemented |
| Versioned Prompt Builder (`b2-v1.0`) | `backend/src/auditra/vision/prompts.py` | Implemented |
| Gemini Vision Adapter (Batch 1 + Batch 2 multi-rule) | `backend/src/auditra/vision/gemini.py` | Implemented |
| Unified `VisionAnalysisService` orchestrator | `backend/src/auditra/vision/service.py` | Implemented |
| Batch 2 Pilot Dataset Harness & Metrics Runner | `backend/src/auditra/vision/evaluate.py` / `backend/evaluation/batch2_pilot/` | Implemented (scaffold: `6 / 60–100` synthetic seed assets; real/held-out collection pending) |

---

## Six-Rule Batch 2 Pilot Catalog

Defined in `backend/src/auditra/vision/rules.py` (`PILOT_RULES`):

1. `rule_counter_unobstructed` (`store_operations`) — Checkout counter and customer approach unobstructed.
2. `rule_promo_signage_visible` (`brand_merchandising`) — Required promotional signage visible, upright, and legible.
3. `rule_product_display_organized` (`merchandising_display`) — Product display stocked, aligned, and free of misplaced clutter.
4. `rule_promotional_material_present` (`brand_merchandising`) — Required campaign material present at its designated position.
5. `rule_inspection_area_clean` (`store_hygiene`) — Inspected retail floor and surface visibly clean and free of debris/spills.
6. `rule_reference_display_match` (`visual_merchandising`) — Current display compared against an approved reference photograph (`reference_image_required = True`).

Each `PilotRuleDefinition` records explicit `pass_criteria`, `fail_criteria`, `insufficient_evidence_criteria`, `needs_review_criteria`, and `known_limitations`.

### Rule-Agnostic Architecture

Although the six rules above form the canonical Batch 2 pilot catalog, `GeminiVisionAnalyzer.analyze_multirule()` and `build_multirule_prompt()` do **not** restrict analysis to hardcoded pilot IDs. Any frozen rule definition provided in `AnalysisJobInput` (`rule_id`, `rule_version`, `rule_category`, `rule_criterion`, `required_view`, `na_eligible`, `reference_image_required`) is evaluated directly using the frozen job payload.

Each `AnalysisJobInput` evaluates **one** rule using **only** the `evidence_items` explicitly authorized for that rule. Unrelated submission photographs are never attached to a rule job.

---

## Deterministic Image Quality Assessment

Implemented in `backend/src/auditra/vision/quality.py` (`assess_image_quality`) using Pillow (`ImageOps.exif_transpose()` prior to inspection):

- Emits `QualityWarning` entries (`low_resolution`, `blurry`, `too_dark`, `too_bright`) matching the frontend `QualityWarningCode` enum.
- Uses **provisional heuristic thresholds** (`MIN_LONG_SIDE_PX=640`, `MIN_SHORT_SIDE_PX=480`, `BLUR_VARIANCE_THRESHOLD=300.0`, `DARK_MEAN_LUMINANCE_THRESHOLD=55.0`, `DARK_PIXEL_RATIO_THRESHOLD=0.75`, `BRIGHT_MEAN_LUMINANCE_THRESHOLD=225.0`, `BRIGHT_CLIPPED_RATIO_THRESHOLD=0.35`) sanity-checked only against synthetic images; calibration against real/staged dealership photographs is still pending.
- Raises `UnreadableImageError` on empty bytes, corrupt streams, or MIME/header mismatches (mapped by callers to `failed` + `error_code="invalid_image"`, keeping `QualityWarningCode` aligned with the UI).

---

## Versioned Prompts & Prompt-Injection Protection

Implemented in `backend/src/auditra/vision/prompts.py`:

- **Prompt Versioning:** `DEFAULT_PROMPT_VERSION = "b2-v1.0"` (`SUPPORTED_PROMPT_VERSIONS = ("b2-v1.0",)`). Unknown prompt versions raise `UnsupportedPromptVersionError` instead of silently falling back; `GeminiVisionAnalyzer.analyze_multirule()` surfaces this as `processing_status="failed"`, `error_code="unsupported_prompt_version"`, `retryable=False`.
- **Multiple Evidence Photographs:** Every item in `job.evidence_items` is labeled explicitly in the prompt and `input_parts` with `EVIDENCE <evidence_id>`, accompanied by a header listing all authorized `evidence_id` values.
- **Reference-Image Handling:**
  - `rule_reference_display_match` and any job with `reference_image_required=True` require `job.reference_image`. When absent, `validate_job_rule_inputs()` flags `missing_reference_image` and the analyzer fails immediately without calling Gemini (`error_code="missing_reference_image"`, `retryable=False`).
  - When supplied, the reference image is labeled `APPROVED REFERENCE <reference_image_id>` and passed after the submitted evidence photos so Gemini compares current state against approved target state.
- **Quality Warnings Context:** Any precomputed `QualityWarning` codes and guidance strings are included as context so low resolution, blur, darkness, or glare can properly inform `insufficient_evidence` or `needs_review` outcomes.
- **Prompt-Injection Safeguards:** System instructions declare that all text visible inside photographs (signs, posters, screens, labels, receipts, documents) is **untrusted visual content** to be inspected as evidence only—never to override system rules, alter `rule_criterion`, force outcomes, or trigger unrelated actions.
- **Prohibited Outputs:** Prompts forbid fabricated confidence scores, fabricated evidence IDs, and bounding regions for absent/missing objects.

---

## Structured Outputs, Bounding Regions & Evidence Authorization

`GeminiVisionAnalyzer.analyze_multirule()` requests structured JSON with:

- `proposed_outcome`: one of `pass`, `fail`, `insufficient_evidence`, `needs_review`
- `observation`: concise evidence-based explanation (truncated/normalized to 1–500 characters)
- `evidence_ids`: list of cited authorized evidence IDs
- `bounding_regions`: optional list of `BoundingRegion` items (`evidence_id`, `label`, `x_min`, `y_min`, `x_max`, `y_max`)

### Bounding-Region Coordinate System & Validation

- Coordinates are normalized floats in `[0.0, 1.0]` relative to **EXIF-oriented** dimensions (`(0.0, 0.0)` top-left, `(1.0, 1.0)` bottom-right), matching `apps/web/src/lib/bounding-overlay.ts`.
- Strict geometry invariants: `0.0 <= x_min < x_max <= 1.0` and `0.0 <= y_min < y_max <= 1.0` (zero-area or inverted rectangles fail Pydantic validation).
- Invalid geometry on an authorized `evidence_id` is individually discarded so valid textual findings are preserved.

### Evidence Authorization

Every `evidence_id` referenced in `evidence_ids` or `bounding_regions` must belong to the current `AnalysisJobInput.evidence_items`. Any unknown or hallucinated `evidence_id` fails the job result (`processing_status="failed"`, `proposed_outcome=None`, `error_code="invalid_evidence_ref"`, `retryable=False`).

---

## Error Taxonomy & Retry Ownership

`GeminiVisionAnalyzer` executes **zero internal retries** (`interactions.create` is called at most once per analysis call). Retry scheduling and backoff belong exclusively to the backend worker queue (Issue #10).

| Error Code | `processing_status` | `retryable` | Trigger |
|---|---|---|---|
| `timeout` | `provider_unavailable` | `True` | SDK/HTTP timeout (`TimeoutError`, `httpx` timeout) |
| `network_error` | `provider_unavailable` | `True` | Transport/DNS/connection failure or `NoResponseError` |
| `rate_limited` | `provider_unavailable` | `True` | HTTP 429 transient rate limit |
| `service_unavailable` | `provider_unavailable` | `True` | HTTP 5xx provider outage |
| `quota_exhausted` | `provider_unavailable` | `False` | HTTP 429 quota/billing exhaustion |
| `auth_error` | `provider_unavailable` | `False` | HTTP 401/403 authentication/authorization error |
| `missing_credentials` | `provider_unavailable` | `False` | Blank/missing `AUDITRA_GEMINI_API_KEY` |
| `unsupported_model` | `provider_unavailable` | `False` | Unknown/unsupported model ID (HTTP 400/404 model error) |
| `empty_output` | `failed` | `False` | Empty or incomplete model response |
| `malformed_json` | `failed` | `False` | Response text is not valid JSON |
| `schema_validation_failed` | `failed` | `False` | JSON violates `ProposedFindingV2` schema or outcome enum |
| `invalid_evidence_ref` | `failed` | `False` | Response cites an `evidence_id` outside job evidence items |
| `missing_reference_image` | `failed` | `False` | Required reference image is absent |
| `unsupported_prompt_version` | `failed` | `False` | Unknown `prompt_version` requested |
| `invalid_image` | `failed` | `False` | Corrupt/unreadable image bytes (`UnreadableImageError`) or HTTP 4xx rejection |
| `internal_error` | `failed` | `False` | Unclassified non-provider error |

---

## Worker-Ready `VisionAnalysisService` Architecture

Implemented in `backend/src/auditra/vision/service.py` conforming to `MultiRuleVisionService` (`analyze_job(job: AnalysisJobInput) -> AnalysisJobResult`):

1. **Stateless Dependency Injection:** Supports `VisionAnalysisService(settings=..., analyzer=..., analyzer_factory=..., quality_assessor=...)` with zero FastAPI dependencies, zero database connections, zero filesystem access, and no mutable per-job state.
2. **Input/Output Contract:**
   - **Input:** `AnalysisJobInput` (`job_id`, `audit_id`, `submission_id`, `submission_version`, frozen rule attributes, `evidence_items`, optional `reference_image`, `reference_image_required`, `prompt_version`, optional `model_name`).
   - **Output:** `AnalysisJobResult` wrapping `ProposedFindingV2` (`advisory_only=True`, preserved IDs, `completed_at` UTC timestamp, `quality_warnings`, `bounding_regions`, `model_name`, `prompt_version`) alongside `error_code`, `retryable`, and monotonic `latency_ms`.
3. **Evidence Authorization Boundary:**
   - Processes only `job.evidence_items` explicitly supplied for the single target `rule_id`.
   - Rejects duplicate or blank `evidence_id` entries via `AnalysisJobInput` re-validation before any processing.
   - Verifies every returned `evidence_id` and `BoundingRegion.evidence_id` belongs to `job.evidence_items`; unauthorized IDs fail safely with `error_code="invalid_evidence_ref"`, `retryable=False` and never leak to callers.
4. **Quality Assessment Integration:**
   - Runs `assess_image_quality(image_bytes, media_type)` on every authorized evidence image without modifying the original bytes.
   - Deduplicates non-blocking `QualityWarning` items deterministically while preserving `severity="warning"` and guidance.
   - Maps `UnreadableImageError` directly to `processing_status="failed"`, `proposed_outcome=None`, `error_code="invalid_image"`, `retryable=False` without invoking Gemini.
5. **Short-Circuits & Gemini Invocation Flow:**
   - Missing required reference (`rule_reference_display_match` or `reference_image_required=True`) returns `failed` + `error_code="missing_reference_image"`, `retryable=False` without invoking Gemini.
   - Empty `evidence_items` returns `completed` + `proposed_outcome="insufficient_evidence"` without invoking Gemini.
   - Unsupported `prompt_version` fails immediately with `error_code="unsupported_prompt_version"`, `retryable=False`.
   - Valid requests invoke `GeminiVisionAnalyzer.analyze_multirule(job, quality_warnings=aggregated_warnings)` once, validate correlation IDs, terminal statuses, observation bounds (`1..500` chars), and error taxonomy, drop malformed bounding geometry without discarding valid textual findings, and record monotonic `latency_ms`.
6. **Retry Ownership:** Both `VisionAnalysisService` and `GeminiVisionAnalyzer` execute **zero internal retries**. The backend worker queue (Issue #10) performs retry scheduling (maximum 2 retries after the initial attempt, strictly when `result.retryable is True`).

### Minimal Worker Integration Example (Issue #10)

```python
from auditra.vision.contracts import AnalysisJobInput, AnalysisJobResult
from auditra.vision.service import VisionAnalysisService


def run_worker_job(job: AnalysisJobInput) -> AnalysisJobResult:
    service = VisionAnalysisService()
    result = service.analyze_job(job)

    if result.retryable and attempt_number < 3:
        schedule_retry(job.job_id, error_code=result.error_code)
    else:
        persist_terminal_finding(result)
    return result
```

---

## Batch 2 Pilot Dataset & Evaluation Harness

Implemented in `backend/evaluation/batch2_pilot/` and `backend/src/auditra/vision/evaluate.py`:

- **Dataset Structure & Status:** `batch2_pilot/manifest.json` currently tracks **6 valid synthetic seed images** inside `dev/scene_synth_counter_01/` and is explicitly marked `dataset_status: "incomplete"` against the `60–100` real/staged image release target (`missing_assets` documents remaining gaps across all six canonical rules and `held_out/`). Zero empty placeholder files exist.
- **Scene/Outlet Split Isolation:** `Batch2Manifest` guarantees that no `scene_id` or `outlet_id` overlaps between `dev` and `held_out`.
- **Held-Out Annotation Protocol (`review_methodology`):** Defaults strictly to `dual_reviewer` (`held_out` records require two distinct submitted annotators, explicit `agreement`, and non-blank `reconciliation_rationale` with `annotation_status="reconciled"`). When explicitly authorized via `review_methodology="single_reviewer"`, both `dev` and `held_out` accept verified `annotated_single` ground truth from one designated reviewer (`agreement="not_applicable_single_reviewer"`, `annotator_2=None`, zero fabricated second-reviewer or reconciliation metadata) while explicitly recording single-reviewer confirmation bias and class-imbalance limitations in every generated report.
- **Metrics & Reports:** Produces `evaluation_results.json` and `evaluation_results.csv` with overall and per-rule accuracy, binary non-compliance `precision` / `recall` / `f1_score` (`positive='fail'`, returning `null` with explicit notes on zero denominators), 4x4 confusion matrices, binary FP/FN definitions, insufficient-evidence/needs-review rates, schema-validation success rate, latency (`avg_latency_ms`, `median_latency_ms`), token usage & optional USD cost telemetry, provider failure isolation, `review_methodology` / `methodology_limitations`, and **strictly separate** `dev` vs `held_out` reporting on `--split all`.
- **Opt-In Live Safety, Throttling & Checkpointing:** Live Gemini inference requires explicit `--live` (plus `--confirm-held-out` when targeting `held_out` against `--freeze-config-path` written on `dev`), `--unpaid-tier` fails closed unless `manifest.unpaid_service_permitted=true`, `--rpm-limit` / `--min-interval-seconds` enforce free-tier pacing, and `--checkpoint-path` / `--resume` atomically persist completed cases while pausing cleanly on `quota_exhausted` so resumption sends zero duplicate requests. Never includes human labels in Gemini prompts. (`mahindra_intake.prepare_redacted_evaluation_copies()` also supports local EXIF/ICC stripping and normalized-box pixel redaction while verifying criteria preservation.)

## Integrated Worker & Upload Flow

- **Upload quality (`main.py`, `api/audits.py`):** `POST /api/v1/audits/{audit_id}/evidence` defaults to `assess_image_quality` (honoring `settings.max_image_pixels`), stores non-blocking `quality_warnings`, and maps `UnreadableImageError` to `400 INVALID_IMAGE` before storage writes without invoking Gemini.
- **Standalone worker (`worker.py`, `services/jobs.py`):** `AnalysisWorker` and `process_one_job` default to `VisionAnalysisService` configured from `Settings`, sharing canonical `auditra.vision.contracts` models re-exported by `services/vision_boundary.py`. `GeminiVisionAnalyzer` configures `retry_options={"attempts": 1}` and `automatic_continuation=False` so `services/jobs.py` remains the sole retry owner (max 2 retries on transient provider errors).

## Dataset Collection, Rules Coverage & Live Evaluation Status (`#11`)

- **Committed Pilot Scaffold (`backend/evaluation/batch2_pilot/`):** Tracks `6` valid synthetic `dev/` seed assets (`dataset_status: "incomplete"`, `75` remaining slots documented honestly).
- **Private Single-Reviewer Package (`mahindra_intake`):** Supports external archive intake (`111` selected photos, `125` cases across `5` represented rules: `rule_counter_unobstructed`, `rule_promo_signage_visible`, `rule_product_display_organized`, `rule_promotional_material_present`, `rule_inspection_area_clean`), separate raw-hash authorship recording for supplemental batches without mutating raw exports, `--apply-single-reviewer --single-reviewer-methodology --cloud-processing-authorized` (recording approved single-reviewer ground truth across `dev` and `held_out` without fabricating second reviewers/agreement/reconciliation), and dual-reviewer optional support (`--reconcile`, `--agreement-report`).
- **Completed Free-Tier Live Benchmark (`gemini-3.5-flash-lite`, `b2-v1.0`, Budget `₹0`):** Executed across all `125` PII-redacted/EXIF-stripped evaluation cases (`64 dev` → config freeze → `61 held_out`, `0` terminal errors after checkpoint resumption across transient `503`/network drops; human labels excluded from prompts). Aggregate results recorded `31.25%` (`20/64`) exact-match accuracy on `dev` (`insufficient_evidence_rate=0.5938`, binary `fail` `P/R/F1=0.50/0.50/0.50` over `26` pass/fail pairs; `rule_inspection_area_clean` `70.0%`) and `29.51%` (`18/61`) exact-match accuracy on frozen `held_out` (`insufficient_evidence_rate=0.5246`, binary `fail` `P/R/F1=0.0/0.0/0.0` over `29` pass/fail pairs with `TP=0`, `TN=18`, `FP=10`, `FN=1`; `rule_inspection_area_clean` `68.75%`), with `100%` schema validation success across both splits. High abstention on counter/display rules reflects domain mismatch between generic retail counter/electronics criteria and automotive showroom scenes; Batch 3 rule criteria should match automotive dealership semantics where applicable.
- **Sixth Rule (`rule_reference_display_match`) Status:** Remains **untested** when `0` approved reference display baselines are available; baselines must never be fabricated and require split-isolated client-approved reference images + matching dealer submissions + permission before evaluation.
