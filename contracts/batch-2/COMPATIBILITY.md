# Batch 2 Contract Compatibility Audit

**Status:** Reconciled on integration branch against merged Issue `#9` (`PR #12`) and Issue `#10` (`PR #14`) with unified `auditra.vision.contracts` wiring; pending cross-team PR review and sign-off from Uchit (`#10`), Veer (`#11`), and Faaiz (`#9`).

This document compares the Batch 2 Python vision contracts and service outputs against the merged Batch 2 frontend DTOs and integration guide. No frontend files were modified.

## Authoritative Sources Inspected

- **Python contracts & service:**
  - `backend/src/auditra/vision/contracts.py` (`AnalysisJobInput`, `EvidenceInput`, `ReferenceImageInput`, `QualityWarningCode`, `QualityWarning`, `BoundingRegion`, `ProposedFindingV2`, `TokenUsage`, `AnalysisJobResult`)
  - `backend/src/auditra/vision/service.py` (`VisionAnalysisService.analyze_job`, error taxonomy constants)
  - `backend/src/auditra/vision/quality.py` (`assess_image_quality`, `UnreadableImageError`)
- **Frontend DTOs & guide (read-only):**
  - `apps/web/src/lib/contracts-b2.ts`
  - `apps/web/src/lib/bounding-overlay.ts`
  - `apps/web/docs/batch-2-integration.md`

---

## 1. Field-Level Compatibility Matrix

### A. `ProposedFindingV2` vs `ProposedFindingB2Dto`

| Python Field (`contracts.py`) | Frontend Field (`contracts-b2.ts`) | Match Status | Notes |
|---|---|---|---|
| `finding_id: str` | `finding_id: string` | Exact match | Non-blank string |
| `job_id: str` | `job_id: string` | Exact match | Non-blank string |
| `audit_id: str` | `audit_id: string` | Exact match | Non-blank string |
| `rule_id: str` | `rule_id: string` | Exact match | Non-blank string |
| `submission_id: str` | `submission_id: string` | Exact match | Non-blank string |
| `submission_version: int` (`>= 1`) | `submission_version: number` | Exact match | Monotonic integer starting at `1` |
| `evidence_ids: list[str]` | `evidence_ids: string[]` | Exact match | Authorized evidence IDs for the rule |
| `processing_status: ProcessingStatus` | `processing_status: ProcessingStatus` | Exact match | `pending`, `processing`, `completed`, `provider_unavailable`, `failed` |
| `proposed_outcome: ProposedOutcome \| None` | `proposed_outcome: ProposedOutcome \| null` | Exact match | `pass`, `fail`, `insufficient_evidence`, `needs_review`; null unless `completed` |
| `observation: str` (`1..500` chars) | `observation: string` | Compatible (stricter backend) | Frontend requires non-empty string; backend enforces `max_length=500` |
| `bounding_regions: list[BoundingRegion]` | `bounding_regions: BoundingRegionDto[]` | Exact match | Empty unless `processing_status == "completed"` |
| `quality_warnings: list[QualityWarning]` | `quality_warnings: QualityWarningDto[]` | Exact match | Non-blocking warnings |
| `advisory_only: Literal[True]` | `advisory_only: true` | Exact match | Always `true` |
| `model_name: str \| None` | `model_name: string \| null` | Compatible (stricter backend) | Non-empty when present on backend (`min_length=1`) |
| `prompt_version: str \| None` | `prompt_version: string \| null` | Compatible (stricter backend) | Non-empty when present on backend (`min_length=1`) |
| `completed_at: datetime \| None` | `completed_at: string \| null` | Exact match | Serialized as UTC ISO-8601 (`...Z`) |

### B. `QualityWarningCode` and `QualityWarning` vs `QualityWarningDto`

- **Codes (`QUALITY_WARNING_CODES`):** `low_resolution`, `blurry`, `too_dark`, `too_bright`, `framing_warning`, `ambiguous_view` — **100% identical**.
- **Object structure:** Both define `code`, `severity: "warning"`, and `guidance`. Python validates `1 <= len(guidance) <= 240`; `parseQualityWarning` in TypeScript checks non-empty strings without a max length.
- **Corrupt / spoofed uploads:** `quality.py` raises `UnreadableImageError`, which `VisionAnalysisService.analyze_job` maps to `processing_status="failed"`, `error_code="invalid_image"`, `retryable=False` rather than inventing an unsupported 7th `QualityWarningCode`.

### C. `BoundingRegion` vs `BoundingRegionDto`

- **Fields:** `evidence_id`, `label`, `x_min`, `y_min`, `x_max`, `y_max` — **exact match**.
- **Coordinates:** Normalized top-left floats in `[0.0, 1.0]` computed on EXIF-oriented dimensions with `x_min < x_max` and `y_min < y_max` (matching `isValidBoundingRegion` and `projectRegionToPixels` in `bounding-overlay.ts`).
- **Validation deltas:**
  - Python rejects `label` longer than `80` characters (`max_length=80`) and rejects regions whose `evidence_id` is absent from `ProposedFindingV2.evidence_ids`.
  - Frontend `parseBoundingRegion` / `isValidBoundingRegion` drop invalid boxes silently without failing the whole finding.

### D. Lifecycle Enums

- **`ProcessingStatus`:** `pending`, `processing`, `completed`, `provider_unavailable`, `failed` — exact match (`VisionAnalysisService.analyze_job` returns terminal states `completed`, `provider_unavailable`, `failed`; `pending` and `processing` are owned by the worker job queue).
- **`ProposedOutcome`:** `pass`, `fail`, `insufficient_evidence`, `needs_review` — exact match.

---

## 2. Documented Boundary Differences & Cross-Team Review Items

1. **Allowed media types (`image/webp` support):**
   - `backend/src/auditra/vision/contracts.py` defines `AllowedMediaType = Literal["image/jpeg", "image/png", "image/webp"]` to stay compatible with Batch 1 contracts.
   - `apps/web/docs/batch-2-integration.md` restricts Batch 2 new uploads to `image/jpeg` and `image/png` while retaining `image/webp` for viewing legacy evidence.
   - **Impact:** Backend API upload endpoints (`#10`) enforce Batch 2 upload policy independently; `auditra.vision` stays backwards-compatible.

2. **Service Envelope (`AnalysisJobResult`) vs. Frontend Job/Finding DTO Split (`AnalysisJobDto` / `ProposedFindingB2Dto`):**
   - `VisionAnalysisService.analyze_job()` returns `AnalysisJobResult` containing `{ finding, error_code, retryable, latency_ms, token_usage }`.
   - The backend worker (`services/jobs.py`) persists `error_code` and `retryable` onto `analysis_jobs` (`AnalysisJobDto`) and `finding` fields onto `analysis_findings` (`ProposedFindingB2Dto`).
   - `latency_ms` and `token_usage` remain on the service/worker boundary (`AnalysisJobResult`) for operational telemetry and evaluation reports, and are **not** persisted as database columns or exposed on `ProposedFindingB2Dto`.

3. **When `quality_warnings` Are Populated (`UploadedEvidenceB2Dto` vs `ProposedFindingV2`):**
   - `main.py` (`create_app`) and `api/audits.py` (`POST /api/v1/audits/{audit_id}/evidence`) now wire `assess_image_quality(..., max_image_pixels=settings.max_image_pixels)` synchronously at upload time (without calling Gemini), persisting warnings on `evidence.quality_warnings` and returning them in `UploadedEvidenceB2Dto` and `GET /draft`.
   - `VisionAnalysisService.analyze_job()` also runs `assess_image_quality()` on authorized evidence during worker execution, and `services/jobs.py` merges and deduplicates upload and analysis warnings cleanly onto `analysis_findings`.

4. **Canonical Criterion Field Name (`rule_criterion`):**
   - `AnalysisJobInput` uses `rule_criterion` (not `observable_criterion`) to preserve Batch 1 contract consistency across `AnalysisRequest` and `AnalysisJobInput`.

5. **In-Process Binary Inputs (`AnalysisJobInput`, `EvidenceInput`, `ReferenceImageInput`):**
   - These models contain raw `image_bytes: bytes` and define the **in-process Python boundary** between the backend worker and `VisionAnalysisService`. They are never serialized directly over HTTP JSON (see `contracts/batch-2/VISION.md`).

6. **Token Telemetry (`TokenUsage`):**
   - `AnalysisJobResult.token_usage` is optional (`null` when provider usage metadata is absent or partially unreadable) and does not alter any fields on `ProposedFindingV2` or `ProposedFindingB2Dto`.
