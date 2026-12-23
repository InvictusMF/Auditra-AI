# Batch 3 Vision Integration Contract (`b3-v1.0` Coordinated Draft)

> **Status:** `DRAFT — PENDING FRONTEND AND VISION INTEGRATION REVIEW`

> **Ownership Boundary:** Owned for implementation by Veer Bora (`#21`) in `backend/src/auditra/vision/`, coordinated strictly with Uchit (`#20`) in this contract and worker boundary (`services/vision_boundary.py`). **Phase 1 makes zero edits to `backend/src/auditra/vision/*.py`.**

---

## 1. Preserved Batch 1–2 Invariants

1. `backend/src/auditra/vision/contracts.py` remains **100% SDK-free** (zero `fastapi`, `sqlalchemy`, `psycopg`, `google.genai`, or `auditra.services.storage` imports).
2. Batch 1 `AnalysisRequest` / `ProposedFinding` / `VisionAnalyzer` and Batch 2 `MultiRuleVisionService` (`analyze_job(job: AnalysisJobInput) -> AnalysisJobResult`) remain completely backward-compatible.
3. `prompt_version = "b2-v1.0"` remains preserved verbatim; `"b3-v1.0"` is proposed as the single reusable template for all dealership groups.
4. `advisory_only: Literal[True] = True` and the four visual outcomes (`pass`, `fail`, `insufficient_evidence`, `needs_review`) remain strictly separate from `ProcessingStatus` errors (`provider_unavailable`, `failed`).

---

## 2. Proposed Optional `AnalysisJobInput` & `ProposedFindingV2` Extensions

All new fields have **safe Batch 2 defaults** so existing `b2-v1.0` callers work unchanged:

| Model | Proposed New Field | Type & Proposed Values | Default (`v2` Compat) | Purpose |
|---|---|---|---|---|
| `AnalysisJobInput` | `job_purpose` | `"initial_review" \| "retake_review" \| "correction_comparison"` | `"initial_review"` | Selects initial/retake inspection vs before/after correction proof verification |
| `AnalysisJobInput` | `verification_mode` | `"visual_only" \| "mixed" \| "manual_only"` | `"visual_only"` | Enforces `manual_only` short-circuit (`0` Gemini calls) and mixed-mode human escalation |
| `AnalysisJobInput` | `rule_version` | `str` (preserved, e.g. `"1.0.0"`) | Existing field | Frozen checklist rule version |
| `AnalysisJobInput` | `submission_version` | `int >= 1` | Existing field | Frozen submission/retake version |
| `AnalysisJobInput` | `proof_id` | `str \| None` | `None` | Required when `job_purpose == "correction_comparison"` |
| `AnalysisJobInput` | `approved_instruction` | `str \| None` | `None` | Approved corrective instruction issued to the dealer (`proof` comparison) |
| `AnalysisJobInput` | `original_evidence_items` | `list[EvidenceInput]` | `[]` | Failing baseline evidence photo(s) shown strictly as `"BEFORE / ORIGINAL FAILURE"` |
| `AnalysisJobInput` | `evidence_items` | `list[EvidenceInput]` | Existing field | On correction comparisons, contains **only** the new after-fix proof evidence! |
| `AnalysisJobInput` | `reference_image` / `_required` | `ReferenceImageInput \| None`, `bool` | Existing fields | Optional approved baseline (`reference_image` NEVER substitutes for submitted `evidence_items`) |
| `ProposedFindingV2` | `job_purpose` | `"initial_review" \| "retake_review" \| "correction_comparison" \| None` | `None` | Echoed lineage check |
| `ProposedFindingV2` | `proof_id` | `str \| None` | `None` | Must match `job.proof_id` cleanly on correction comparisons |

*(Note: All `evidence_items` & `original_evidence_items` bytes supplied to `VisionAnalysisService` by the Batch 3 worker are already privacy-processed derivatives from `privacy_pipeline`.)*

---

## 3. Mandatory Behavioral Guarantees

1. **Manual-Only Zero-Call Short-Circuit:** If `verification_mode == "manual_only"`, `VisionAnalysisService.analyze_job` MUST make **zero Gemini API calls (`provider_calls = 0`)** and return strictly: `processing_status = "completed"`, `proposed_outcome = "needs_review"`, `advisory_only = true`, `bounding_regions = []`, `observation = "Rule requires manual auditor verification; visual AI skipped."`.
2. **Correction Comparison Input vs. Output Lineage:**
   - Clearly distinguish `original_evidence_items` in `AnalysisJobInput` (the failing baseline before-photos, NEVER eligible for output citation) from `evidence_items` (the dealer's newly submitted correction proof after-photos).
   - `reference_image` (if present) may inform target appearance **but MUST NEVER substitute for missing `evidence_items`**. Empty `evidence_items` on correction comparison returns `insufficient_evidence` (`provider_calls = 0` or prompt-rejected).
   - Output `ProposedFindingV2.evidence_ids` and every `BoundingRegion.evidence_id` MUST belong **exclusively** to authorized current `job.evidence_items` — any response returning an `original_evidence_items` ID as current proof evidence MUST be rejected with **`error_code = "invalid_evidence_ref"`**, `processing_status = "failed"`, `retryable = false`.
3. **Missing Required Reference & Missing Privacy Clearance:** Missing required `reference_image` returns `failed` + `error_code="missing_reference_image"`, `retryable=False` (`0` Gemini calls). Missing privacy clearance is intercepted before creating/invoking Gemini (`0` Gemini calls).
4. **Workers Own Retries:** `VisionAnalysisService` & `GeminiVisionAnalyzer` execute **zero** internal retry loops; retry scheduling (`max_attempts=3`, `Retry-After` + jitter) belongs solely to `auditra.worker` / `services/jobs.py`.
5. **Typed Error Taxonomy Preserved:** Keeps exact Batch 2 retryable (`timeout`, `network_error`, `rate_limited`, `service_unavailable`) vs non-retryable (`quota_exhausted`, `auth_error`, `missing_credentials`, `unsupported_model`, `empty_output`, `malformed_json`, `schema_validation_failed`, `invalid_evidence_ref`, `invalid_image`, `missing_reference_image`, `unsupported_prompt_version`, `internal_error`) taxonomy.
