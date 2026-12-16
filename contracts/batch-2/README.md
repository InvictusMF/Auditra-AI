# Auditra AI — Batch 2 Vision Contracts (`b2-v1`)

**Status:** Prepared under Issue `#11` for cross-team review with backend worker/API (`#10`) and frontend (`#9`). Not yet signed off by teammates.

Batch 1 contracts under `contracts/batch-1/` and `AnalysisRequest` / `ProposedFinding` remain preserved without breaking changes.

---

## 1. Contract Boundaries: In-Process Python vs. JSON Transport

Read the boundary designation on each schema carefully:

| Contract Artifact | Schema File | Boundary | Notes |
|---|---|---|---|
| `AnalysisJobInput` | `schemas/analysis-job-input.schema.json` | **In-process Python only** | Worker passes raw image `bytes` inside `evidence_items` and `reference_image`. |
| `EvidenceInput` | `schemas/evidence-input.schema.json` | **In-process Python only** | Carries `image_bytes: bytes` loaded from private storage. |
| `ReferenceImageInput` | `schemas/reference-image-input.schema.json` | **In-process Python only** | Carries approved reference `image_bytes: bytes`. |
| `AnalysisJobResult` | `schemas/analysis-job-result.schema.json` | **In-process Python & JSON transport** | Returned by `VisionAnalysisService.analyze_job(job)` with `finding`, `error_code`, `retryable`, `latency_ms`, and `token_usage`. |
| `ProposedFindingV2` | `schemas/proposed-finding-v2.schema.json` | **In-process Python & JSON transport** | Matches frontend `ProposedFindingB2Dto`. |
| `QualityWarning` | `schemas/quality-warning.schema.json` | **In-process Python & JSON transport** | Non-blocking warning (`severity: "warning"`). |
| `QualityWarningCode` | `schemas/quality-warning-code.schema.json` | **In-process Python & JSON transport** | 6 allowed warning codes. |
| `BoundingRegion` | `schemas/bounding-region.schema.json` | **In-process Python & JSON transport** | Normalized `[0.0, 1.0]` box on EXIF-oriented pixels (`x_min < x_max`, `y_min < y_max`). |
| `TokenUsage` | `schemas/token-usage.schema.json` | **In-process Python & JSON transport** | Optional telemetry; unavailable fields stay `null`. |
| `ProcessingStatus` | `schemas/processing-status.schema.json` | **In-process Python & JSON transport** | Job lifecycle states. |
| `ProposedOutcome` | `schemas/proposed-outcome.schema.json` | **In-process Python & JSON transport** | Allowed visual outcomes when `completed`. |
| `Batch2ErrorTaxonomy` | `schemas/error-taxonomy.schema.json` | **In-process Python & JSON transport** | Allowed combinations of `processing_status`, `error_code`, and `retryable`. |

### Binary Evidence Representation Policy

- In Python (`backend/src/auditra/vision/contracts.py`), `EvidenceInput.image_bytes` and `ReferenceImageInput.image_bytes` are typed as raw `bytes` (`min_length=1`), which Pydantic exports to JSON Schema as `"type": "string", "format": "binary"`.
- **Never** treat raw `image_bytes` as an ordinary UTF-8 JSON string in HTTP API payloads.
- At the HTTP boundary, images are uploaded via `multipart/form-data` and referenced by ID (`evidence_ids`, `reference_image_id`). The backend worker (`#10`) resolves private storage bytes server-side and constructs `AnalysisJobInput` in memory:

```python
from auditra.vision.contracts import AnalysisJobInput, EvidenceInput, ReferenceImageInput
from auditra.vision.service import VisionAnalysisService

job = AnalysisJobInput(
    job_id="job_b2_synth_001",
    audit_id="audit_b2_synth_001",
    submission_id="sub_b2_synth_001",
    submission_version=1,
    rule_id="rule_counter_unobstructed",
    rule_version="2026.1",
    rule_category="store_operations",
    rule_criterion="Service counter and customer approach must be unobstructed.",
    required_view="Full counter and customer approach",
    evidence_items=[
        EvidenceInput(
            evidence_id="evd_b2_synth_001",
            image_bytes=private_storage_bytes,
            media_type="image/jpeg",
        )
    ],
    reference_image=None,
    reference_image_required=False,
    prompt_version="b2-v1.0",
    model_name="gemini-2.5-flash",
)
```

---

## 2. Key Behavioral Invariants

1. **Advisory-only guarantee:** `ProposedFindingV2.advisory_only` is always `true`.
2. **Outcome vs. lifecycle separation:**
   - `proposed_outcome` (`pass`, `fail`, `insufficient_evidence`, `needs_review`) is required when `processing_status == "completed"` and **must be `null`** for `pending`, `processing`, `provider_unavailable`, and `failed`.
3. **Authorized evidence and bounding regions:**
   - `bounding_regions` must be empty when `processing_status != "completed"`.
   - Every `BoundingRegion.evidence_id` must appear in `ProposedFindingV2.evidence_ids`.
   - Missing or absent objects do not receive fabricated bounding regions.
4. **UTC timestamps:** `completed_at` serializes as a timezone-aware UTC ISO-8601 timestamp ending in `Z`.
5. **Token telemetry (`TokenUsage`):**
   - `input_token_count`, `output_token_count`, `total_token_count`, and `cost_usd` are optional (`null` when unavailable). Unavailable metrics remain `null` and are never replaced with `0`.
   - `cost_usd` remains `null` unless an authoritative pricing source is configured.
   - When component counts exist, `total_token_count >= (input_token_count or 0) + (output_token_count or 0)`.

---

## 3. Canonical Error & Retry Taxonomy

Generated from `backend/src/auditra/vision/service.py`:

| `processing_status` | `error_code` | `retryable` | Meaning |
|---|---|---|---|
| `completed` | `null` | `false` | Analysis finished and produced `proposed_outcome`. |
| `provider_unavailable` | `timeout` | `true` | Provider request timed out. |
| `provider_unavailable` | `network_error` | `true` | Transient network or transport failure. |
| `provider_unavailable` | `rate_limited` | `true` | Provider rate limit / HTTP 429 response. |
| `provider_unavailable` | `service_unavailable` | `true` | Upstream provider 5xx / transient outage. |
| `provider_unavailable` | `quota_exhausted` | `false` | Project quota exhausted; retry requires intervention. |
| `provider_unavailable` | `auth_error` | `false` | Provider rejected API credentials. |
| `provider_unavailable` | `missing_credentials` | `false` | Gemini API key not configured. |
| `provider_unavailable` | `unsupported_model` | `false` | Configured model ID rejected by provider. |
| `failed` | `empty_output` | `false` | Provider returned empty response text. |
| `failed` | `malformed_json` | `false` | Provider output could not be parsed as JSON. |
| `failed` | `schema_validation_failed` | `false` | Provider output violated required finding schema. |
| `failed` | `invalid_evidence_ref` | `false` | Analyzer referenced an unauthorized `evidence_id`. |
| `failed` | `invalid_image` | `false` | `UnreadableImageError`: empty, corrupt, or media-type-spoofed image. |
| `failed` | `missing_reference_image` | `false` | Required approved reference image was missing (`reference_image_required=True`). |
| `failed` | `unsupported_prompt_version` | `false` | Requested `prompt_version` is not supported. |
| `failed` | `internal_error` | `false` | Unexpected internal validation or execution failure. |

---

## 4. Synthetic Example Payloads

All examples under `contracts/batch-2/examples/` use synthetic identifiers (`comp`/pilot IDs, `..._b2_synth_...`) with zero real dealer data, credentials, or image bytes:

| File | Model Validated | Scenario |
|---|---|---|
| `examples/analysis-job-success.json` | `AnalysisJobResult` | Completed `pass` result with UTC timestamp and `token_usage`. |
| `examples/finding-quality-warnings-and-regions.json` | `ProposedFindingV2` | Multi-evidence finding with `quality_warnings` and EXIF-normalized `bounding_regions`. |
| `examples/failure-missing-reference-image.json` | `AnalysisJobResult` | Non-retryable `failed` result (`error_code: "missing_reference_image"`). |
| `examples/failure-provider-retryable.json` | `AnalysisJobResult` | Retryable `provider_unavailable` result (`error_code: "rate_limited"`, `retryable: true`). |
| `examples/failure-provider-non-retryable.json` | `AnalysisJobResult` | Non-retryable `provider_unavailable` result (`error_code: "quota_exhausted"`, `retryable: false`). |
| `examples/result-token-usage-unavailable.json` | `AnalysisJobResult` | Completed `needs_review` result with `token_usage: null`. |
| `examples/result-token-usage-available.json` | `AnalysisJobResult` | Completed `insufficient_evidence` result with populated `TokenUsage` (`cost_usd: null`). |

---

## 5. Compatibility & Verification

- See [COMPATIBILITY.md](./COMPATIBILITY.md) for the full comparison against `apps/web/src/lib/contracts-b2.ts`, `bounding-overlay.ts`, and `apps/web/docs/batch-2-integration.md`.
- Validate all schemas and example payloads against live Pydantic models from `backend/` (Windows PowerShell):

```powershell
python -m uv run pytest tests/test_vision_contract.py -v
```
