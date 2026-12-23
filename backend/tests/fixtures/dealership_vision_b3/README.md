# Dealership Vision Batch 3 Synthetic Fixture Pack (`dealership_vision_b3`)

This directory provides deterministic, non-sensitive synthetic fixtures and mocked response contracts for `auditra.vision` using `prompt_version="b3-v1.0"` alongside the canonical Batch 3 `contracts.py` models (`AnalysisJobInput`, `EvidenceInput`, `ReferenceImageInput`, `ProposedFindingV2`, `AnalysisJobResult`, `JobPurpose`, `VerificationMode`).

> **Advisory-Only Notice & Authority Boundary:**
> All vision outputs are strictly advisory (`advisory_only: true`). Deterministic scoring, audit state transitions, corrective task orchestration, and final pass/fail/retake approvals remain with the backend workflow and human auditors. Never expose private evidence bytes or credentials in logs or reports.

---

## Directory Contents

| File | Purpose |
|---|---|
| `images/clear_sharp.jpg` | Synthetic `800x600` crisp checkerboard JPEG (`0` local quality warnings). |
| `images/blurry_detail.jpg` | Synthetic `800x600` Gaussian-blurred JPEG (triggers `QualityWarningCode.BLURRY`). |
| `images/reference_display.png` | Synthetic `800x600` PNG reference display baseline (`0` local quality warnings). |
| `scenarios.json` | 21 executable test cases spanning all 5 generic dealership groups, `manual_only`, and `correction_comparison`. |
| `sample_request.json` | Validated `initial_review` `AnalysisJobInput` example using `b3-v1.0`. |
| `sample_response.json` | Validated `initial_review` `AnalysisJobResult` JSON matching `AnalysisJobResult.model_validate()`. |
| `sample_correction_request.json` | Validated `correction_comparison` `AnalysisJobInput` example with `proof_id`, `approved_instruction`, `original_evidence_items`, and AFTER `evidence_items`. |
| `sample_correction_response.json` | Validated `correction_comparison` `AnalysisJobResult` JSON echoing `job_purpose` and `proof_id`. |
| `sample_manual_only_request.json` | Validated `manual_only` `AnalysisJobInput` example bypassing Gemini. |
| `sample_manual_only_response.json` | Validated `manual_only` `AnalysisJobResult` JSON (`completed`, `needs_review`, `model_name: null`). |

---

## Loading Fixtures in Python

```python
import json
from pathlib import Path

from auditra.vision.contracts import (
    AnalysisJobInput,
    AnalysisJobResult,
    EvidenceInput,
    JobPurpose,
    ReferenceImageInput,
    VerificationMode,
)

FIXTURE_DIR = Path("tests/fixtures/dealership_vision_b3")
pack = json.loads((FIXTURE_DIR / "scenarios.json").read_text(encoding="utf-8"))
case = pack["scenarios"][1]  # b3_case_02_visible_fail_with_box
req = case["request"]

job = AnalysisJobInput(
    job_id=req["job_id"],
    audit_id=req["audit_id"],
    submission_id=req["submission_id"],
    submission_version=req["submission_version"],
    rule_id=req["rule_id"],
    rule_version=req["rule_version"],
    rule_category=req["rule_category"],
    rule_criterion=req["rule_criterion"],
    required_view=req["required_view"],
    na_eligible=req["na_eligible"],
    job_purpose=JobPurpose(req.get("job_purpose", "initial_review")),
    verification_mode=VerificationMode(req.get("verification_mode", "visual_only")),
    proof_id=req.get("proof_id"),
    approved_instruction=req.get("approved_instruction"),
    original_evidence_items=[
        EvidenceInput(
            evidence_id=item["evidence_id"],
            media_type=item["media_type"],
            image_bytes=(FIXTURE_DIR / item["image_file"]).read_bytes(),
        )
        for item in req.get("original_evidence_items", [])
    ],
    evidence_items=[
        EvidenceInput(
            evidence_id=item["evidence_id"],
            media_type=item["media_type"],
            image_bytes=(FIXTURE_DIR / item["image_file"]).read_bytes(),
        )
        for item in req["evidence_items"]
    ],
    reference_image=(
        ReferenceImageInput(
            reference_image_id=req["reference_image"]["reference_image_id"],
            media_type=req["reference_image"]["media_type"],
            image_bytes=(FIXTURE_DIR / req["reference_image"]["image_file"]).read_bytes(),
        )
        if req["reference_image"] is not None
        else None
    ),
    reference_image_required=req["reference_image_required"],
    prompt_version=req["prompt_version"],
)

expected_response = AnalysisJobResult.model_validate_json(
    (FIXTURE_DIR / "sample_correction_response.json").read_text(encoding="utf-8")
)
```

---

## Mock Provider Setup (Zero Live Gemini Calls)

Inject a fake client into `GeminiVisionAnalyzer(api_key="dummy-key", model="gemini-4-hydrogen", client=fake_client)` and pass it to `VisionAnalysisService(analyzer=analyzer)`:

- `fake_client.interactions.create(...)` returns an object with `.status == "completed"`, `.output_text` JSON matching `_GeminiMultiRulePayload`, and optional `.usage`, OR raises typed SDK/transport exceptions (`TimeoutError`, `ServiceUnavailable`/503, `APIError` 429 quota exhausted).
- `GeminiVisionAnalyzer` configures zero internal provider retries (`retry_options={"attempts": 1}`, `automatic_continuation=False`).

---

## Batch 3 Semantics (`manual_only` & `correction_comparison`)

### `verification_mode="manual_only"`

- `VisionAnalysisService.analyze_job()` and `GeminiVisionAnalyzer.analyze_multirule()` short-circuit immediately without making any Gemini API calls (`provider_calls == 0`).
- Returns `processing_status="completed"`, `proposed_outcome="needs_review"`, `observation="Rule requires manual auditor verification; visual AI skipped."`, `advisory_only=true`, `model_name=null`, `token_usage=null`, `error_code=null`, `retryable=false`, and empty `bounding_regions`.

### `job_purpose="correction_comparison"` (BEFORE vs AFTER)

- Requires caller-supplied `proof_id`, frozen `approved_instruction`, and non-empty `original_evidence_items` (`BEFORE / ORIGINAL FAILURE`).
- `b3-v1.0` labels `BEFORE / ORIGINAL FAILURE` (`original_evidence_items`) separately from `AFTER / CURRENT CORRECTIVE PROOF` (`evidence_items`) and embeds `proof_id` and frozen `approved_instruction` without rewriting or inventing instructions.
- **Lineage & Identifier Rules:**
  - Output `ProposedFindingV2` preserves `job_id`, `audit_id`, `rule_id`, `submission_id`, `submission_version`, `job_purpose="correction_comparison"`, and `proof_id`.
  - Returned `finding.evidence_ids` and `bounding_regions[].evidence_id` MUST belong strictly to the AFTER `evidence_items`. Emitting any `original_evidence_items` ID, `reference_image_id`, or fabricated ID fails deterministically with `error_code="invalid_evidence_ref"`, `retryable=false`.
- **Missing Proof & Reference Non-Substitution:**
  - If `evidence_items` is empty during `correction_comparison`, the analyzer/service short-circuits (`provider_calls == 0`, `model_name=null`) and returns `processing_status="completed"` with `proposed_outcome="insufficient_evidence"` and targeted retake guidance requesting a current corrective proof photograph.
  - Supplying `reference_image` does **not** substitute for missing AFTER proof (`insufficient_evidence`).

---

## Covered Groups & Scenarios

1. **Exterior access and signage:** Clear `pass` (`b3_case_01_clear_pass`), cropped `insufficient_evidence` with retake guidance & zero fabricated boxes (`b3_case_03_cropped_insufficient`), prompt-injection ignored (`b3_case_08_prompt_injection_ignored`), `correction_comparison` still-failing box (`b3_case_11c_correction_still_failing_box`).
2. **Product and merchandising display:** Visible `fail` with localized box (`b3_case_02_visible_fail_with_box`), blurry detail emitting `blurry` quality warning (`b3_case_04_blurry_retake`), `correction_comparison` resolved `pass` (`b3_case_11b_correction_resolved_pass`), BEFORE ID leakage rejected (`b3_case_11g_correction_before_id_leak_rejected`).
3. **Promotional materials:** Conflicting views -> `needs_review` (`b3_case_06_conflicting_views`), unauthorized `evidence_id` rejected (`b3_case_09a_unauthorized_evidence_id`), inverted & absent-object boxes suppressed (`b3_case_09b_invalid_box_suppressed`), `correction_comparison` inconclusive cropped retake (`b3_case_11d_correction_insufficient_evidence`).
4. **Store operations and hygiene:** Unverifiable functional claim -> `needs_review` human guidance (`b3_case_07_functional_unverifiable`), timeout/503/429 error & retryability mapping (`b3_case_10a`, `b3_case_10b`, `b3_case_10c`), `manual_only` short-circuit (`b3_case_11a_manual_only_bypass`), missing AFTER proof short-circuit (`b3_case_11e_correction_missing_after_proof`).
5. **Approved reference display comparison:** Reference match `pass` (`b3_case_05a_reference_match_pass`), missing required reference -> `failed` / `missing_reference_image` with `provider_calls == 0` (`b3_case_05b_missing_required_reference`), reference cannot substitute for missing AFTER proof (`b3_case_11f_correction_reference_only_rejected`).

---

## Error Taxonomy & Retryability Reference

| `error_code` | `processing_status` | `retryable` | Condition |
|---|---|---|---|
| `timeout` | `provider_unavailable` | `true` | Provider or network request timed out. |
| `network_error` | `provider_unavailable` | `true` | Transient connection or transport error. |
| `rate_limited` | `provider_unavailable` | `true` | HTTP `429` transient throttling / rate limit. |
| `service_unavailable` | `provider_unavailable` | `true` | HTTP `5xx` or interaction `failed`/`cancelled`. |
| `quota_exhausted` | `provider_unavailable` | `false` | Quota / billing exhaustion (`RESOURCE_EXHAUSTED` / 429 quota). |
| `auth_error` | `provider_unavailable` | `false` | Missing or rejected Gemini credentials (`401`/`403`). |
| `unsupported_model` | `provider_unavailable` | `false` | Unknown or unauthorized model name. |
| `invalid_image` | `failed` | `false` | Corrupt/unreadable image bytes or media-type mismatch (BEFORE or AFTER). |
| `missing_reference_image` | `failed` | `false` | `reference_image_required=true` without `reference_image`. |
| `unsupported_prompt_version` | `failed` | `false` | Unknown `prompt_version` requested. |
| `empty_output` | `failed` | `false` | Completed interaction returned empty text. |
| `malformed_json` | `failed` | `false` | Provider output was invalid JSON or non-object. |
| `schema_validation_failed` | `failed` | `false` | Mismatched IDs/`job_purpose`/`proof_id`, invalid outcome, or invariant failure. |
| `invalid_evidence_ref` | `failed` | `false` | Returned `evidence_id` not in authorized AFTER `evidence_items` (including BEFORE/reference IDs). |
| `internal_error` | `failed` | `false` | Unexpected unhandled analyzer/service exception. |

---

## Evidence & Bounding-Region Validation Rules

- **Authorized `evidence_ids`:** Returned `finding.evidence_ids` and `bounding_regions[].evidence_id` must be a subset of the caller's authorized `evidence_items`; unauthorized IDs (including `original_evidence_items` or `reference_image_id`) fail deterministically with `error_code="invalid_evidence_ref"`, `retryable=false`.
- **Normalized coordinates & presence suppression:** Regions require finite `[0.0, 1.0]` floats with `x_min < x_max`, `y_min < y_max`, and visible presence (`object_present: true`, `visibility: "visible"`). Absent/cropped/inverted boxes are dropped while preserving `observation`.
