# Batch 1 Frontend UI & Verification Guide (Issue #3)

This document covers the Batch 1 dealer submission and auditor review frontend implemented in `apps/web` for Auditra AI (`aud_2026_12_voltra_s17` / `outlet_voltra_s17` / `rule_counter_unobstructed`).

## Feature Overview

- **Dealer Evidence Submission (`/dealer`):** Loads audit metadata from `GET /api/v1/audits/{audit_id}`, presents framing guidance ("Photograph the full checkout counter and customer approach in one frame."), validates JPEG/PNG/WebP image selection, previews full-frame photography (`object-contain`) with Replace/Remove controls, submits via `multipart/form-data` (`file` field) expecting HTTP `201 Created`, guards against double submission, and preserves the selected photo on failure for safe manual retry.
- **Auditor Evidence Review (`/auditor`):** Initializes independently in a separate browser tab or on browser reload directly from the backend, retrieves the private image stream via `GET /api/v1/evidence/{evidence_id}/file` into a lifecycle-managed object URL, displays all five `ProcessingStatus` states (`pending`, `processing`, `completed`, `provider_unavailable`, `failed`) and all four `ProposedOutcome` labels (`pass`, `fail`, `insufficient_evidence`, `needs_review`), clearly marks AI findings as advisory only, and enforces evidence-to-finding consistency and race-condition protection.
- **System Status (`/status` and `/`):** Preserves the foundation runtime checks (`GET /health/live` and `GET /health/ready`) and provides clear navigation across views.

## Routes

| Route | Purpose |
|---|---|
| `http://localhost:3000/` | Root entry page preserving foundation `ApiStatusPanel` and Batch 1 navigation cards |
| `http://localhost:3000/dealer` | Dealer evidence submission workflow |
| `http://localhost:3000/auditor` | Independent auditor evidence & advisory finding review |
| `http://localhost:3000/status` | Dedicated foundation runtime connectivity & PostgreSQL readiness check |

## Environment & Startup (Windows PowerShell)

Working directory: `apps/web/`

1. Configure environment file safely (never commit `.env.local`):
   ```powershell
   if (-not (Test-Path .env.local)) { Copy-Item ..\..\.env.example .env.local }
   ```
   `NEXT_PUBLIC_API_BASE_URL` defaults to `http://localhost:8000`.
2. Install dependencies:
   ```powershell
   npm.cmd install
   ```
3. Run development or production server:
   ```powershell
   npm.cmd run dev
   ```
   *(Or after `npm.cmd run build`, run `npm.cmd run start -- -p 3000`.)*

## Backend Prerequisites & Integration Status

- **Veer (Issue #5, merged in `#6`):** Gemini adapter (`auditra.vision.gemini.GeminiVisionAnalyzer`) and the four staged synthetic counter photos (`backend/evaluation/counter_photos/clear_counter.jpg`, `obstructed_counter.jpg`, `cropped_approach.jpg`, `corrected_counter.jpg`) are present on `main`.
- **Uchit (Issue #4, pending merge):** At the time of this PR, `backend/src/auditra/main.py` only exposes `GET /health/live` and `GET /health/ready`. The four `/api/v1/...` Batch 1 routes defined in [`contracts/batch-1/README.md`](../../../contracts/batch-1/README.md) are not yet merged into `main`:
  - `GET /api/v1/audits/{audit_id}` (authoritative `rules[].latest_evidence_id`)
  - `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence` (`201 Created`)
  - `GET /api/v1/evidence/{evidence_id}/file` (private binary image stream)
  - `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding` (`ProposedFinding`)
- Live foundation checks (`/health/live`, `/health/ready`) were verified against the running FastAPI backend (`uvicorn auditra.main:app`). Batch 1 `/api/v1/...` UI flows were verified using an isolated contract-conforming test server serving Veer's four staged photos, and live backend integration remains pending until Issue #4 merges.

## Supported Photo Formats

- **MIME types:** `image/jpeg`, `image/png`, `image/webp`
- **Extensions:** `.jpg`, `.jpeg`, `.png`, `.webp`
- Empty (0-byte) files, mismatched MIME/extension pairs, and unreadable/corrupted image files are rejected before upload. No client-side arbitrary max byte size is invented because none is specified in the Batch 1 contract.

## Processing Status & Proposed Outcome Behavior

- **`pending` / `processing`:** Displays status badge, progress/queue explanation, uploaded photograph (when available), and **Recheck analysis** action without inventing an outcome.
- **`completed`:** Requires non-null `proposed_outcome` (`pass` -> Pass, `fail` -> Fail, `insufficient_evidence` -> Insufficient Evidence, `needs_review` -> Needs Review) and `advisory_only: true`, displaying the backend-supplied observation and the notice: *"AI advisory only. Final assessment requires human review."*
- **`provider_unavailable`:** Displays unavailable message while keeping the uploaded photograph visible and offering **Recheck analysis**; never fabricates pass/fail.
- **`failed`:** Displays analysis failure distinctly from upload failure while keeping accessible evidence visible.

## Evidence Identity & Race-Condition Safeguards

Implemented in `apps/web/src/lib/audit-types.ts`, `apps/web/src/lib/review-state.ts`, and `apps/web/src/hooks/useAuditReview.ts`:

1. **Monotonic Request Generation + `AbortController`:** Every audit/review fetch increments `generationRef` and aborts any superseded `AbortController`. Late success responses, late image blobs, and late errors from older generations are discarded before touching React state.
2. **Authoritative Evidence Invalidations:** `GET /api/v1/audits/{audit_id}` supplies `rule.latest_evidence_id`. Whenever `latest_evidence_id` changes (e.g., `ev_A` -> `ev_B`), previous incompatible findings/observations are immediately cleared and previous object URLs are revoked.
3. **Triple-ID Match:** Before rendering any finding beside a photograph, `doesFindingMatchContext()` verifies `finding.audit_id`, `finding.rule_id`, and `finding.evidence_id` against the active audit, rule, and `latest_evidence_id`. Mismatches enter a safe synchronization waiting state (`evidence_mismatch`) rather than showing finding A beside photo B.

### Repeatable Race-Condition & Failure Verification Steps

1. **Automated regression tests (`apps/web/`):**
   ```powershell
   npm.cmd test
   ```
   Exercises `review-state.test.ts` (late finding A arriving after B, late image A arriving after B, stale request error suppression, `evidence_id` mismatch) and `api-client.test.ts` (`FormData` `"file"` field, HTTP 201 enforcement, no automatic POST retry, path/stack-trace sanitization, foundation health regression).
2. **Upload failure & retry (Browser):**
   - Select a valid counter photo on `/dealer`.
   - Simulate an HTTP `503` (or stop backend) on `POST /evidence`.
   - Verify the error alert appears, the selected photo remains previewed, and clicking **Retry upload** after restoring the backend completes HTTP `201`.
3. **Provider unavailable (Browser):**
   - Return `processing_status: "provider_unavailable"`, `proposed_outcome: null` from `/finding`.
   - Verify the uploaded photo remains visible in `EvidenceViewer` alongside the unavailable notice and **Recheck analysis** button.
4. **Two successive uploads (Browser):**
   - Load `/auditor` while `ev_A` finding request is artificially delayed in-flight.
   - Upload/seed `ev_B` and trigger **Refresh review** (or reload).
   - Release delayed finding A and confirm finding A never renders alongside photo B.

## Verification Commands & Observed Results (`apps/web/`)

| Check | Command | Result |
|---|---|---|
| Unit & Regression Tests | `npm.cmd test` | Passed (19/19 tests across 5 suites) |
| TypeScript | `npm.cmd run typecheck` | Passed (exit code `0`) |
| ESLint | `npm.cmd run lint` | Passed (exit code `0`) |
| Production Build | `npm.cmd run build` | Passed (exit code `0`, 8 static pages generated) |
| Browser Walkthrough | Headless Chrome CDP against `next start` | Scenarios A–G (isolated Batch 1 test server) + Scenario H (live FastAPI `/health/live` & `/health/ready`) + viewports `375px`, `390px`, `768px`, `1024px`, `1440px` passed with 0 console errors |
