# Batch 1 Integration Contract

**Status:** Planned API agreement for Batch 1 (`rule_counter_unobstructed` photo-to-finding flow).

> **Foundation boundary:** None of the `/api/v1/...` routes below exist in the foundation build yet. Today's running backend exposes only `GET /health/live` and `GET /health/ready`. The JSON files in [`examples/`](examples/) are development fixtures for parallel work—keep them out of the live UI and production request paths.

## Canonical Pilot Identifiers

All Batch 1 examples use one fictional electronics retailer and one stable rule ID:

- **Company:** `comp_voltra` ("Voltra Electronics Retail")
- **Outlet:** `outlet_voltra_s17` ("Voltra Electronics - Sector 17 Flagship")
- **Audit:** `aud_2026_12_voltra_s17`
- **Checklist:** `chk_retail_compliance` (`1.0.0`)
- **Rule ID:** `rule_counter_unobstructed` ("Counter Unobstructed")
- **Required view:** Full checkout counter and unobstructed customer approach captured in one frame.

## Proposed Batch 1 Routes (Planned)

| Method & Path | Purpose | Request / Upload Format | Response Example |
|---|---|---|---|
| `GET /api/v1/audits/{audit_id}` | Retrieve an assigned audit and its required checklist rules | Path param `audit_id` | [`examples/assigned-audit.json`](examples/assigned-audit.json) |
| `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence` | Upload an evidence photograph for a specific audit rule | `multipart/form-data` with binary image field `file` (`image/jpeg`, `image/png`, `image/webp`) | `201 Created` -> [`examples/uploaded-evidence.json`](examples/uploaded-evidence.json) |
| `GET /api/v1/evidence/{evidence_id}/file` | Retrieve an uploaded evidence photo privately for authorized dealer/auditor display | Path param `evidence_id` (authenticated/private route, never public static directory) | Binary image stream (`Content-Type: image/jpeg` etc.) |
| `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding` | Read the current analysis processing status and latest advisory finding for that rule | Path params `audit_id`, `rule_id` | [`examples/proposed-finding.json`](examples/proposed-finding.json) |

## Correlation and Identifiers

1. **Upload identification:** The dealer client sends the photo to `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence`, identifying both `audit_id` and `rule_id` in the route path.
2. **Evidence identification:** The backend persists the private binary asset and returns a unique `evidence_id` (for example `ev_20261211_s17_counter_01`) along with `private_url` and initial `processing_status: "pending"`.
3. **UI correlation:** Every subsequent finding payload includes `audit_id`, `rule_id`, and `evidence_id`, allowing the frontend to match the advisory finding directly to the uploaded photograph thumbnail and rule card.

## Processing Status vs. Proposed Visual Outcome

Keep job execution state strictly separate from the visual compliance proposal:

- **`processing_status`** (`auditra.vision.contracts.ProcessingStatus`):
  - `pending`: Upload accepted; vision analysis has not started.
  - `processing`: Vision analyzer is running.
  - `completed`: Vision analyzer finished and returned a `proposed_outcome`.
  - `provider_unavailable`: External AI provider could not be reached or lacked credentials; `proposed_outcome` MUST be `null`.
  - `failed`: Analysis failed due to an invalid image or processing error; `proposed_outcome` MUST be `null`.

- **`proposed_outcome`** (`auditra.vision.contracts.ProposedOutcome`, present **only** when `processing_status == "completed"`):
  - `pass`: Counter and customer approach appear unobstructed.
  - `fail`: Visible obstruction on the counter or customer approach path.
  - `insufficient_evidence`: Photo is usable as an image file but omits required visual proof (for example, cropped above floor level so the customer approach cannot be verified).
  - `needs_review`: Ambiguous scene requiring human inspection.

## Ownership of Final Decisions

Every completed AI proposal sets `"advisory_only": true`. Vision AI proposes an outcome and a short observation; **the human auditor owns the final compliance decision, retake request, and correction acceptance.**

## How Each Contributor Works Independently

- **Faaiz (`apps/web/`):** Reads the three JSON files in [`examples/`](examples/) without running Python or Gemini to build the Batch 1 dealer upload and auditor review screens against the agreed shapes.
- **Uchit (`backend/`):** Implements PostgreSQL models, seeded audit, private evidence storage/serving, and the planned `/api/v1/...` routes using `auditra.vision.contracts.VisionAnalyzer` without requiring a live Gemini API key.
- **Veer (`backend/src/auditra/vision/`):** Implements the Gemini adapter conforming to [`AnalysisRequest`](../../backend/src/auditra/vision/contracts.py) and [`ProposedFinding`](../../backend/src/auditra/vision/contracts.py) without requiring PostgreSQL or FastAPI.

Validation test [`backend/tests/test_vision_contract.py`](../../backend/tests/test_vision_contract.py) verifies [`examples/proposed-finding.json`](examples/proposed-finding.json) against `auditra.vision.contracts.ProposedFinding` and checks ID consistency across all three examples.
