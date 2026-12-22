# Dealership Vision Batch 3 Synthetic Fixture Pack (`dealership_vision_b3`)

This directory provides deterministic, non-sensitive synthetic fixtures and mocked response contracts for `auditra.vision` using `prompt_version="b3-v1.0"` alongside current `contracts.py` models (`AnalysisJobInput`, `EvidenceInput`, `ReferenceImageInput`, `ProposedFindingV2`, `AnalysisJobResult`).

> **Scope & Coordination Boundary:**
> Executable fixtures here strictly use existing frozen Batch 1/Batch 2 Pydantic fields (`contracts.py` untouched). Proposed Batch 3 fields (`job_purpose`, `verification_mode`, `proof_id`, `approved_instruction`, `original_evidence_items`) are documented separately in [`proposed_pending_contract_specs.json`](proposed_pending_contract_specs.json) pending Issue `#20` contract freeze inside `contracts/batch-3/`.

---

## Directory Contents

| File | Purpose |
|---|---|
| `images/clear_sharp.jpg` | Synthetic `800x600` crisp checkerboard JPEG (`0` local quality warnings). |
| `images/blurry_detail.jpg` | Synthetic `800x600` Gaussian-blurred JPEG (triggers `QualityWarningCode.BLURRY`). |
| `images/reference_display.png` | Synthetic `800x600` PNG reference display baseline (`0` local quality warnings). |
| `scenarios.json` | 14 executable test cases spanning all 5 generic dealership groups and 10 scenario categories. |
| `sample_request.json` | Example `AnalysisJobInput` contract shape (using `b3-v1.0`). |
| `sample_response.json` | Validated `AnalysisJobResult` JSON matching `AnalysisJobResult.model_validate()`. |
| `proposed_pending_contract_specs.json` | Non-executable design specifications for `correction_verification` and `manual_only`. |

---

## Loading Fixtures in Python

```python
import json
from pathlib import Path

from auditra.vision.contracts import (
    AnalysisJobInput,
    AnalysisJobResult,
    EvidenceInput,
    ReferenceImageInput,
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
    prompt_version=req["prompt_version"],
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
)

expected_response = AnalysisJobResult.model_validate_json(
    (FIXTURE_DIR / "sample_response.json").read_text(encoding="utf-8")
)
```

---

## Mock Provider Setup (Zero Live Gemini Calls)

Inject a fake client into `GeminiVisionAnalyzer(api_key="dummy-key", model="gemini-4-hydrogen", client=fake_client)` and pass it to `VisionAnalysisService(analyzer=analyzer)`:

- `fake_client.interactions.create(...)` returns an object with `.status == "completed"`, `.output_text` JSON matching `_GeminiMultiRulePayload`, and optional `.usage`, OR raises typed SDK/transport exceptions (`TimeoutError`, `ServiceUnavailable`/503, `APIError` 429 quota exhausted).
- `GeminiVisionAnalyzer` keeps `retry_options={"attempts": 1}` and `automatic_continuation=False` (zero internal retries).

---

## Covered Groups & Scenarios

1. **Exterior access and signage:** Clear `pass` (`b3_case_01_clear_pass`), cropped `insufficient_evidence` with retake guidance & zero fabricated boxes (`b3_case_03_cropped_insufficient`), prompt-injection ignored (`b3_case_08_prompt_injection_ignored`).
2. **Product and merchandising display:** Visible `fail` with localized box (`b3_case_02_visible_fail_with_box`), blurry detail emitting `blurry` quality warning (`b3_case_04_blurry_retake`).
3. **Promotional materials:** Conflicting views -> `needs_review` (`b3_case_06_conflicting_views`), unauthorized `evidence_id` rejected (`b3_case_09a_unauthorized_evidence_id`), inverted & absent-object boxes suppressed (`b3_case_09b_invalid_box_suppressed`).
4. **Store operations and hygiene:** Unverifiable functional claim -> `needs_review` human guidance (`b3_case_07_functional_unverifiable`), timeout/503/429 error & retryability mapping (`b3_case_10a`, `b3_case_10b`, `b3_case_10c`).
5. **Approved reference display comparison:** Reference match `pass` (`b3_case_05a_reference_match_pass`), missing required reference -> `failed` / `missing_reference_image` with `provider_calls == 0` (`b3_case_05b_missing_required_reference`).

---

## Evidence & Bounding-Region Validation Rules

- **Authorized `evidence_ids`:** Returned `finding.evidence_ids` and `bounding_regions[].evidence_id` must be a subset of the caller's authorized `evidence_items`; unauthorized IDs fail deterministically with `error_code="invalid_evidence_ref"`, `retryable=False`. `reference_image_id` must never appear in `evidence_ids` or `bounding_regions`.
- **Normalized coordinates & presence suppression:** Regions require finite `[0.0, 1.0]` floats with `x_min < x_max`, `y_min < y_max`, and visible presence (`object_present: true`, `visibility: "visible"`). Absent/cropped/inverted boxes are dropped while preserving `observation`.

---

## Pending Shared-Contract Dependencies (Issue `#20`)

1. **Correction comparison (`job_purpose="correction_verification"`):** Requires shared `job_purpose`, `proof_id`, `approved_instruction`, and `original_evidence_items` fields in `contracts/batch-3/` and `contracts.py` before executable tests are enabled. Must label `ORIGINAL FAILING EVIDENCE` vs `CORRECTIVE PROOF EVIDENCE` separately, reject missing after-proof (`insufficient_evidence`) without substituting `reference_image`, and never emit `original_evidence_items` IDs in `finding.evidence_ids`.
2. **`manual_only` short-circuit (`verification_mode="manual_only"`):** Requires canonical `verification_mode` field in `contracts/batch-3/` and `contracts.py` before executable tests are enabled; must bypass Gemini (`provider_calls == 0`) and return `completed` + `needs_review` + `advisory_only=True`.
