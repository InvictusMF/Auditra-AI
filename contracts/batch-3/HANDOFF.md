# Batch 3 Teammate Handoff & Open Coordination Decisions

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

This handoff extracts the exact integration interface changes proposed for **Faaiz (`#19`)** and **Veer (`#21`)**. Implementation in Phases 2–6 waits for teammate review on open confirmations below.

---

## Section A: Handoff to Faaiz Ansari (`@InvictusMF`, Issue `#19` — Frontend & Proxy)

### 1. Proposed Endpoint Changes
- All existing `/api/v1/*` Batch 1–2 endpoints stay live and backward-compatible (`lifecycle_version = "v2"`).
- **Extended endpoints (`v3` audits):** `POST /api/v1/audits` (persists `lifecycle_version: "v2" | "v3"`), `GET /api/v1/audits/{id}` (scores, `revision`, `grade`, `superseded_by_audit_id`), `GET /api/v1/audits/{id}/review` (capture plan slots, reuse candidates, approval blockers), `POST /api/v1/audits/{id}/complete-review` (uses persisted `lifecycle_version` to discriminate `v2` vs `v3`; `v3` returns `CompleteReviewV3Response` with `baseline_id`, `original_score`, `current_score`, `grade`, `tasks[]`, `status: "correction_open" | "closed"`, returning `422` if mandatory headers/specs are omitted and reserving `412` strictly for stale revisions).
- **New route groups:**
  - Admin checklists/audits: `/admin/checklists/import/preview`, `/admin/checklists/import`, `/admin/checklists/{id}/diff`, `/admin/checklists/{id}/versions/{ver}/reference-approvals`, `/audits/{id}/supersede`
  - Dealer capture/staging: `/audits/{id}/capture-plan`, `/audits/{id}/consent`, `/audits/{id}/upload-batches`, `GET /audits/{id}/upload-batches/{batch_id}`, `/audits/{id}/upload-intents`, `/audits/{id}/upload-intents/{intent_id}/finalize`, `/audits/{id}/evidence/{ev_id}/link-views`, `/audits/{id}/draft/evidence/{ev_id}` (`DELETE`)
  - Auditor & simulation: `/audits/{id}/reuse-candidates/{cand_id}/disposition`, `/audits/{id}/approval-preview`, `/audits/{id}/simulate-score`
  - Corrective tasks: `/tasks`, `/tasks/{id}`, `/tasks/{id}/start`, `/tasks/{id}/proof-evidence`, `/tasks/{id}/proof`, `/tasks/{id}/decision`
  - Analytics, alerts, reports & jobs: `/analytics/{overview,categories,trends,rankings,corrective-actions,drilldown}`, `/notifications`, `/notifications/unread-count`, `/notifications/{id}/read`, `/audits/{id}/reports`, `/reports/{id}`, `/reports/{id}/retry`, `/reports/{id}/download`, `/audits/{id}/jobs`, `/jobs/{id}/retry`.

### 2. Required Proxy Allowlist Extensions (`apps/web/src/lib/proxy.ts`)
- Expand `ALLOWED_V1_PREFIXES` (`apps/web/src/lib/proxy.ts:5`) to add `"tasks"`, `"analytics"`, `"notifications"`, `"reports"`, and `"jobs"` alongside existing `["auth", "admin", "audits", "evidence", "reference-images"]`.
- Extend `isBinaryMedia` (`proxy.ts:156`) to cover `/api/v1/reports/<id>/download` while enforcing `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.

### 3. Required Forwarded Headers (`proxy.ts`)
- **Inbound to backend:** Forward `If-Match` and `Idempotency-Key` (in addition to `Accept`, `Content-Type`, `Content-Length`, `Origin`, `X-CSRF-Token`, `Cookie`).
- **Outbound to browser:** Forward `ETag`, optional `X-Idempotent-Replay`, and `Content-Disposition` cleanly (preserving attachment filenames on PDF downloads).

### 4. Strong `ETag` & `If-Match` Handling
- Every `GET /audits/{id}`, `GET /audits/{id}/review`, `GET /audits/{id}/approval-preview`, `GET /audits/{id}/draft`, `GET /audits/{id}/upload-batches/{batch_id}`, and `GET /tasks/{id}` returns a **strong opaque integer `ETag: "<revision>"`** header (`"7"`) plus numeric `revision` (and all routes stay under `"audits"` / `"tasks"` in `ALLOWED_V1_PREFIXES`). Weak ETags (`W/"..."`) are never accepted.
- Mutations send **`If-Match: "<revision>"`** targeting the authoritative resource (`audit.revision` for audit/batch-create/submit/decision/complete-review/supersede, `batch.revision` for upload intents/finalize, `draft.revision` for draft/links, and `task.revision` for `tasks/{id}/start`, `/proof-evidence`, `/proof`, and `/decision`).
- On **`412 PRECONDITION_FAILED`**, `apps/web` **must preserve the user's unsent form edits** (reason, task specs, proof selection) and display a conflict reload/reconcile banner — never silently discarding user input or retrying blindly.

### 5. `Idempotency-Key` & Exact Replay Behavior
- Generate a fresh per-attempt UUID key on button submit (preventing double-click duplicates cleanly); keep the same key ONLY when retrying the **identical** failed network request (the backend returns the **exact original response body** with zero added body fields, and MAY attach `X-Idempotent-Replay: true`). Generate a new key after any edit (`409 IDEMPOTENCY_CONFLICT` fires if content changes under the same key).

### 6. Error Envelope Compatibility
- All new HTTP errors preserve `{ error: { code, message, details, request_id }, detail }` so existing `parseStructuredApiError` works unchanged across every Batch 3 screen.

### 7. Upload Flow (`>20`-image & `>4.5 MiB` Hosted Proxy Path)
- Multi-batch wizard queries `GET /capture-plan`, captures consent via `POST /consent` (`If-Match: "<audit.revision>"`), opens an `upload_batches` container (`<=20` unique files per batch; inspectable via `GET /audits/{id}/upload-batches/{batch_id}`), and uses `POST /upload-intents` (`batch_revision`, `upload_mode`, `upload_url`, `required_headers`, `expires_at`) -> signed PUT -> `finalize` (or direct multipart `/evidence` in `local_multipart` mode, renewing expired intents safely via `supersedes_intent_id`) before deliberate single `POST /submissions`.

### 8. Role-Based UI Requirements
- `ADMIN`: Import preview (showing `5` groups / `26` focus areas / `54` questions / `2` missing answer-type blockers), version diff, `supersede` link on `T=0` audits, read-only oversight.
- `DEALER`: Guided mobile wizard across 54 questions, consent gate, generic reuse warnings only (zero cross-outlet info), task proof flow, read-only `closed` view, dealer-filtered PDFs & analytics (`null` rendered as `—`).
- `AUDITOR`: Queue sorted (`severity -> overdue -> repeat -> due -> id`), reuse disposition, box suppression, approval preview, task proof accept/reject on exact `proof_id`, internal PDFs.

### 9. Approval & Correction Payloads
- See [`examples/approval-complete.json`](examples/approval-complete.json), [`examples/approval-replay.json`](examples/approval-replay.json), [`examples/task-proof-accept.json`](examples/task-proof-accept.json), [`examples/task-proof-reject.json`](examples/task-proof-reject.json), and [`examples/task-proof-final-closure.json`](examples/task-proof-final-closure.json).

### 10. Analytics & PDF Contracts
- Grade bands (`Excellent`/`Good`/`Needs improvement`/`Poor`) MUST be labeled as **project policy thresholds pending company approval**. Unresolved `critical` count displays independently of percentage grade. Empty denominators (`null`) render as `—` (never `NaN` or `0%`).

### 11. Decisions Requiring Faaiz's Confirmation (`#19`)
1. Confirm extending `POST /api/v1/audits/{id}/complete-review` cleanly using persisted `lifecycle_version` (avoiding a separate `approve-baseline` alias unless frontend integration reveals a genuine requirement).
2. Confirm whether `If-Match` header + optional `expected_revision` body field both work cleanly through your Next.js API client (`api-b3.ts`).
3. Confirm whether `POST /audits/{id}/evidence` multipart uploads are kept as the local-mode fast path while `POST /upload-intents` handles hosted `>4.5 MiB` uploads.

---

## Section B: Handoff to Veer Bora (`@veerbora019-star`, Issue `#21` — Vision Adapter)

### 1. Proposed Vision DTO Extensions (`backend/src/auditra/vision/contracts.py`)
Optional additive fields on `AnalysisJobInput` and `ProposedFindingV2`:
- `job_purpose`: `"initial_review" | "retake_review" | "correction_comparison"` (default `"initial_review"`)
- `verification_mode`: `"visual_only" | "mixed" | "manual_only"` (default `"visual_only"`)
- `proof_id`: `str | None` (default `None`; echoed on `ProposedFindingV2.proof_id`)
- `approved_instruction`: `str | None` (default `None`)
- `original_evidence_items`: `list[EvidenceInput]` (default `[]`; failing baseline before-photos)
- `evidence_items`: `list[EvidenceInput]` (preserved; on correction comparison holds **only** the submitted after-proof evidence)
- `reference_image` / `reference_image_required` / `prompt_version` (`"b2-v1.0"` | `"b3-v1.0"`) / `submission_version` / `rule_version` (all preserved!).

### 2. Proposed Enum Values
- `job_purpose`: `"initial_review"`, `"retake_review"`, `"correction_comparison"`.
- `verification_mode`: `"visual_only"`, `"mixed"`, `"manual_only"`.
- `ProposedOutcome`: unchanged (`"pass"`, `"fail"`, `"insufficient_evidence"`, `"needs_review"`).
- `ProcessingStatus`: unchanged (`"pending"`, `"processing"`, `"completed"`, `"provider_unavailable"`, `"failed"`).

### 3. Compatibility Defaults
- Every new field on `AnalysisJobInput` / `ProposedFindingV2` MUST default cleanly (`job_purpose="initial_review"`, `verification_mode="visual_only"`, `proof_id=None`, `approved_instruction=None`, `original_evidence_items=[]`) so Batch 2 `b2-v1.0` callers and all existing Batch 2 tests pass unmodified.

### 4. Manual-Only Behavior
- When `verification_mode == "manual_only"`, `VisionAnalysisService.analyze_job` MUST short-circuit cleanly with `provider_calls = 0`: `processing_status = "completed"`, `proposed_outcome = "needs_review"`, `advisory_only = true`, `bounding_regions = []`, `observation = "Rule requires manual auditor verification; visual AI skipped."`.

### 5. Privacy Boundary
- The worker runs `privacy_pipeline` (consent check, EXIF strip, orientation normalization, sensitive masking) BEFORE constructing `AnalysisJobInput`. If external consent is absent/withdrawn, masking is uncertain, or clearance is incomplete, the worker records a worker-level `privacy_disposition` and returns `processing_status = "completed"`, `proposed_outcome = "needs_review"`, `error_code = null`, `retryable = false` (`0` Gemini calls) — NEVER reusing `missing_credentials` or `provider_unavailable`. Vision still forbids face recognition, personal attributes, or identity matching inside `b3-v1.0` prompts.

### 6. Proof Comparison Behavior (`job_purpose == "correction_comparison"`)
- `original_evidence_items` = failing baseline ("BEFORE"); `evidence_items` = dealer's new correction proof ("AFTER").
- `reference_image` (if present) may inform target appearance **but MUST NEVER substitute for missing `evidence_items`**. Empty `evidence_items` on correction comparison returns `insufficient_evidence` (`0` Gemini calls).

### 7. Evidence Lineage
- Output `ProposedFindingV2.evidence_ids` and every `BoundingRegion.evidence_id` MUST belong strictly to `job.evidence_items` (never `original_evidence_items`). Any leak is rejected with `error_code="invalid_evidence_ref"`, `retryable=False`.

### 8. Error Classification
- Keep exact Batch 2 retryable (`timeout`, `network_error`, `rate_limited`, `service_unavailable`) vs non-retryable (`quota_exhausted`, `auth_error`, `missing_credentials`, `unsupported_model`, schema/reference/evidence errors) taxonomy, with zero internal retries inside `gemini.py`/`service.py`.

### 9. Required Fixture Alignment
- Align `backend/tests/fixtures/dealership_vision_b3/` examples directly with [`schemas/vision-job-v3.schema.json`](schemas/vision-job-v3.schema.json), [`examples/vision-initial-review.json`](examples/vision-initial-review.json), and [`examples/vision-correction-comparison.json`](examples/vision-correction-comparison.json), using completely fictional identifiers only.

### 10. Decisions Requiring Veer's Confirmation (`#21`)
1. Confirm exact field names (`job_purpose`, `verification_mode`, `proof_id`, `approved_instruction`, `original_evidence_items`) on `AnalysisJobInput` and echoed `(job_purpose, proof_id)` on `ProposedFindingV2`.
2. Confirm exact return shape on `manual_only` short-circuit (`processing_status="completed", proposed_outcome="needs_review"` vs another non-error status).
3. Confirm validator behavior rejecting any response where an `original_evidence_items` ID leaks into `ProposedFindingV2.evidence_ids` (`invalid_evidence_ref`).
