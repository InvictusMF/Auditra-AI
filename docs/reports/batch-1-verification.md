# Auditra AI — Batch 1 Verification & Stabilization Report

**Milestone:** Batch 1 — First photo-to-finding audit (`rule_counter_unobstructed`)  
**Branch:** `fix/batch-1-stabilization`  
**Base Commit Inspected:** `5715f34d60d7216a215795b0e281ed920e3b8f03` (`origin/main`)  
**Report Date:** 2026-12-14  

---

## 1. Executive Summary

A full-stack audit, debugging pass, database migration verification, live Gemini Vision AI evaluation, and live end-to-end API/database integration check were executed on the merged Batch 1 codebase (`#6`, `#7`, `#8`) on branch `fix/batch-1-stabilization`.

Three critical integration and reliability bugs were confirmed and fixed (plus a fourth critical production packaging fix identified during Render startup):
1. **Frontend development identity gap (`apps/web/src/lib/api.ts`, `DealerSubmissionClient.tsx`, `useAuditReview.ts`):** Protected `/api/v1/*` routes failed closed with `401` because the frontend omitted `X-Auditra-User-Id`. Updated the frontend API client and Batch 1 clients to attach `usr_dealer_s17` (`/dealer`) and `usr_auditor_01` (`/auditor`) in development.
2. **Gemini Interactions API exception misclassification (`backend/src/auditra/vision/gemini.py`):** `google-genai` 3.9.0 `client.interactions.create` raises `google.genai._interactions_errors.*` (`APITimeoutError`, `APIConnectionError`, `RateLimitError`, `InternalServerError`, etc.), which fell through `_classify_exception` to `failed` instead of `provider_unavailable`. Added full `_interactions_errors` and `ContinuationInterruptedError` handling plus explicit `timeout=float(self._timeout_seconds)` on `client.interactions.create`.
3. **Deployment configuration & cold-start resilience (`apps/web/src/components/ApiStatusPanel.tsx`, `backend/src/auditra/config.py`, `backend/src/auditra/api/health.py`, `backend/src/auditra/services/authorization.py`):** Added a single bounded wake-up retry for cold-starting remote deployments, normalized `postgres://`/`postgresql://` URLs to `postgresql+psycopg://`, added comma-separated `AUDITRA_CORS_ORIGINS` parsing, aligned `/health/*` to `get_request_settings`, and normalized `::ffff:127.0.0.1` loopback addresses.
4. **Production runtime dependency packaging (`backend/pyproject.toml`, `backend/uv.lock`):** Render completed Alembic migrations (which do not import `auditra.vision.gemini`) and then failed FastAPI startup with `ModuleNotFoundError: No module named 'httpx'` because `httpx` was declared under `[dependency-groups] dev` while `gemini.py` directly imports `httpx` and `httpx2` (`main.py` also directly imports `starlette`). Moved `httpx>=0.27,<1.0` to `[project] dependencies`, explicitly declared `httpx2>=2.0.0,<3.0.0` and `starlette>=0.40,<2.0`, regenerated `backend/uv.lock`, and verified an isolated `uv sync --locked --no-dev --python 3.12` production environment (`from auditra.main import app`, Alembic, and `uvicorn` `/health/live` + `/health/ready`).

**Final local verification results:**
- Backend: **125 passed, 0 failed, 0 skipped** (including all PostgreSQL concurrency, recovery, security, and migration tests on disposable `auditra_test`).
- Frontend: **20/20** unit/race-condition tests passed, ESLint passed, TypeScript `tsc --noEmit` passed, and `next build` succeeded (`8` routes).
- Live Gemini evaluation & E2E API/PostgreSQL walkthrough: `gemini-3.5-flash-lite` achieved **4/4 (100.00%)** on `clear_counter.jpg`, `obstructed_counter.jpg`, `cropped_approach.jpg`, and `corrected_counter.jpg` in both standalone evaluation and live FastAPI + PostgreSQL E2E uploads (`2.61s`–`5.77s`), while default `gemini-4-hydrogen` experienced upstream `503 UNAVAILABLE` / >30s high-demand timeouts and now cleanly persists `provider_unavailable` (`proposed_outcome: null`).
- Browser automation via Chrome DevTools (`browser` subagent): **BLOCKED** because Chrome remote debugging (`DevToolsActivePort`) was not enabled on the host, and the user requested stopping local server tasks rather than enabling Chrome debugging.
- Hosted Render backend (`https://auditra-ai-api.onrender.com`): **FAIL / BLOCKED** (`/health/live` timed out with `ReadTimeout` after `75.12s` and `15.06s`; dashboard-level Render service status/logs cannot be inspected without external platform credentials).

---

## 2. Repository Commit Inspected

- **Repository:** `https://github.com/InvictusMF/Auditra-AI`
- **Inspected `origin/main` HEAD:** `5715f34d60d7216a215795b0e281ed920e3b8f03`
  - `52ad99e` — PR `#6` (`veerbora019-star`): `feat(vision): implement Gemini counter photo analysis` (Issue `#5`)
  - `11dfdf5` — PR `#7` (`InvictusMF`): `feat(web): implement dealer evidence upload and auditor review — Batch 1` (Issue `#3`)
  - `5715f34` — PR `#8` (`uchitbhirud2007-boop`): `feat(api): implement persistent Batch 1 audit evidence and analysis lifecycle` (Issue `#4`)
- **Stabilization branch:** `fix/batch-1-stabilization` (branched from `5715f34d60d7216a215795b0e281ed920e3b8f03`)

---

## 3. Batch 1 Requirement Coverage

| Requirement | Status | Summary |
|---|---|---|
| Canonical IDs (`comp_voltra`, `outlet_voltra_s17`, `aud_2026_12_voltra_s17`, `chk_retail_compliance` `1.0.0`, `rule_counter_unobstructed`) | PASS | Verified in PostgreSQL seed, API responses, frontend validation, and vision manifest. |
| `GET /health/live` & `GET /health/ready` | PASS | Verified live (`200`), DB down (`503` sanitized), and `create_app(settings)` override. |
| `GET /api/v1/audits/{audit_id}` | PASS | Matches `contracts/batch-1/examples/assigned-audit.json`; reflects `latest_evidence_id`. |
| `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence` | PASS | Validates JPEG/PNG/WebP via Pillow, stores privately, updates `latest_evidence_id` under `FOR UPDATE`, returns `201` (`pending`). |
| `GET /api/v1/evidence/{evidence_id}/file` | PASS | Streams exact bytes (`Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`); denies unauthorized callers (`401`/`403`). |
| `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding` | PASS | Returns `404` before upload; tracks `pending` -> `processing` -> terminal states (`advisory_only: true`). |
| All 5 `ProcessingStatus` & 4 `ProposedOutcome` states | PASS | Verified in backend DB/API tests, frontend state-machine tests, and live Gemini runs (`completed`, `provider_unavailable`, `pass`, `fail`, `insufficient_evidence`). |
| Isolated `contracts.py` (no FastAPI/DB/SDK imports) | PASS | Verified via subprocess import test in `test_vision_contract.py`. |
| Live Browser E2E Walkthrough (`375px`/`768px`/`1366px`/`1920px`) | BLOCKED | Chrome DevTools `DevToolsActivePort` not enabled on host; frontend checks (`test`, `lint`, `typecheck`, `build`) passed after edits. |
| Hosted Vercel + Render Deployment | FAIL | Vercel serves Batch 1 routes (`200`), but Render API `/health/live` timed out (`75.12s` / `15.06s`). |

---

## 4. Issue #3 Implementation Verification (Frontend — Faaiz Ansari)

- **Delivered vs. Checklist:**
  - Dealer screen (`/dealer`): Loads `aud_2026_12_voltra_s17`, verifies `outlet_voltra_s17` and `rule_counter_unobstructed`, renders framing guidance, validates JPEG/PNG/WebP, previews (`object-contain`), supports Replace/Remove, blocks double submission via `isSubmittingRef`, requires `201`, and preserves files on error for manual retry.
  - Auditor screen (`/auditor`): Independently fetches audit `latest_evidence_id`, private image blob (`URL.createObjectURL`), and finding; guards against stale out-of-order responses via monotonic `generationRef` + `AbortController` + `doesFindingMatchContext()`.
- **Discrepancies Found & Fixed:**
  1. `apps/web/src/lib/api.ts` omitted `X-Auditra-User-Id`, causing `401` against Uchit's live backend (#4) — **FIXED**.
  2. `ApiStatusPanel.tsx` used a hard `4000 ms` timeout on remote URLs, failing during Render cold starts — **FIXED** with one bounded `35000 ms` wake-up retry for remote URLs.
  3. `AuditorReviewClient.tsx` `Refresh review` button lacked `disabled={state.isRechecking}` and used `min-h-[34px]`; `EvidenceViewer.tsx` modal lacked focus move/return and had a `32px` close button — **FIXED**.
- **Unverified Item:** Live browser automation on the updated build (`DevToolsActivePort` unavailable — `BLOCKED`).

---

## 5. Issue #4 Implementation Verification (Backend — Uchit Bhirud)

- **Delivered vs. Checklist:**
  - Normalized 8-table PostgreSQL schema (`companies`, `outlets`, `checklists`, `checklist_rules`, `audits`, `audit_rules`, `evidence`, `analysis_findings`) with composite FKs, `CHECK` constraints, `upload_sequence` locking (`SELECT ... FOR UPDATE`), `SKIP LOCKED` worker claiming, `claim_token` fencing, and lease-expiration recovery.
  - Private filesystem storage outside static mounts (`backend/storage/evidence`), ASGI `UploadBodyLimitMiddleware`, Pillow decode verification, SHA-256 verification, and fail-closed development auth (`X-Auditra-User-Id`).
- **Discrepancies Found & Fixed:**
  1. `config.py` lacked comma-separated `AUDITRA_CORS_ORIGINS` parsing and `postgres://`/`postgresql://` -> `postgresql+psycopg://` normalization — **FIXED**.
  2. `health.py` injected cached `get_settings()` instead of `get_request_settings` — **FIXED**.
  3. `authorization.py` rejected IPv4-mapped IPv6 loopback (`::ffff:127.0.0.1`) — **FIXED**.

---

## 6. Issue #5 Implementation Verification (Vision AI — Veer Bora)

- **Delivered vs. Checklist:**
  - `GeminiVisionAnalyzer` implements `VisionAnalyzer.analyze(request)` using `client.interactions.create` (`store=False`, structured JSON schema), preserves `audit_id`/`rule_id`/`evidence_id`, generates `fnd_*`, clamps `observation` (`1..500`), enforces `advisory_only=True`, and ships standalone `cli.py`, `evaluate.py`, and 4 synthetic counter images (`backend/evaluation/counter_photos/`).
- **Discrepancies Found & Fixed:**
  1. `gemini.py` `_classify_exception` did not handle `google.genai._interactions_errors.*` (`APITimeoutError`, `APIConnectionError`, `RateLimitError`, `AuthenticationError`, `PermissionDeniedError`, `InternalServerError`, `BadRequestError`, `APIResponseValidationError`) or `ContinuationInterruptedError`, causing live timeouts/503s to persist as `failed` instead of `provider_unavailable` — **FIXED**.
  2. `analyze()` did not pass `timeout=float(self._timeout_seconds)` to `client.interactions.create` — **FIXED**.
  3. Live `gemini-4-hydrogen` availability: Valid model listed by the API, but under `503 UNAVAILABLE` / >30s load during verification; `gemini-3.5-flash-lite` completed cleanly in `2.6s`–`5.8s`.

---

## 7. Frontend Testing Results

All checks executed from `apps/web/` after final edits:

| Check | Command | Result | Details |
|---|---|---|---|
| Unit & race-condition tests | `npm.cmd test` | **PASS** | `20/20` tests across 5 suites (`api-client`, `validateEvidenceFile`, `formatByteSize/isTrustedEvidenceUrl`, contract parsers, `review-state`). |
| ESLint | `npm.cmd run lint` | **PASS** | Exit code `0`, 0 warnings/errors. |
| TypeScript | `npm.cmd run typecheck` | **PASS** | `tsc --noEmit`, exit code `0`. |
| Production build | `npm.cmd run build` | **PASS** | `next build` (Next.js `15.5.29`), exit code `0`, 8 static routes built. |
| Browser E2E & responsive UI check (`375px`, `768px`, `1366px`, `1920px`) | `browser` subagent (Chrome DevTools MCP) | **BLOCKED** | Chrome remote debugging (`C:\Users\Faaiz\AppData\Local\Google\Chrome\User Data\DevToolsActivePort`) not enabled on host. |

---

## 8. Backend Testing Results

Executed from `backend/` after final edits:

- `pytest -v -p no:cacheprovider --basetemp=...`: **125 passed, 0 failed, 0 skipped** in `44.32s`.
  - Unit tests (`78`): `test_health.py` (5), `test_alembic_config.py` (2), `test_vision_contract.py` (5), `test_gemini_vision.py` (40), `test_gemini_evaluation.py` (4), `test_image_validation.py` (11), `test_storage.py` (10), `test_analysis_recovery.py` unreachable-DB lifespan test (1).
  - PostgreSQL integration tests on `auditra_test` (`47`): `test_analysis_concurrency.py` (4), `test_analysis_lifecycle.py` (19), `test_analysis_recovery.py` (2), `test_audits.py` (3), `test_authorization.py` (4), `test_evidence.py` (9), `test_latest_evidence.py` (3), `test_seed.py` (3).

---

## 9. Database Verification

- **Engine:** Native Windows PostgreSQL 18 (`postgresql-x64-18`) on `localhost:5432`, isolated role `auditra`, development DB `auditra_dev`, disposable test DB `auditra_test`. Render production DB untouched.
- **Alembic:**
  - `alembic heads` -> `20261214_0002 (head)` (single head)
  - `alembic current` -> `20261214_0002 (head)`
  - `alembic upgrade head` -> applied `20261214_0001` and `20261214_0002` cleanly on fresh `auditra_dev`
  - `alembic check` -> `No new upgrade operations detected.`
  - `test_alembic_downgrade_and_reupgrade_on_disposable_db` -> **PASS** (downgrade to `base`, re-upgrade to `head`).
- **Seed idempotency (`python -m auditra.seed`):**
  - Run 1: `6 new records inserted, 0 existing records preserved.`
  - Run 2+: `0 new records inserted, 6 existing records preserved.`
  - Operational uploads and `latest_evidence_id` survived subsequent seed runs untouched.

---

## 10. Gemini Live and Offline Evaluation Results

### Offline Verification
- `test_gemini_vision.py` (`40` tests), `test_gemini_evaluation.py` (`4` tests), and `test_vision_contract.py` (`5` tests): **49/49 PASS**.

### Live Gemini Evaluation (`python -m auditra.vision.evaluate`)

*(Note: These 4 synthetic counter images constitute a functional demonstration only, not a statistical accuracy benchmark.)*

#### Run A — Default Configured Model (`gemini-4-hydrogen`, `timeout=30s`, after `_interactions_errors` fix)
- **Result:** `0/4` completed, `4/4` `provider_unavailable` (`0` `processing_errors`), total `2m02s`. Upstream API returned `503 UNAVAILABLE` / >30s timeouts under high demand; all 4 cleanly persisted/returned `provider_unavailable` (`proposed_outcome: null`) rather than `failed`.

#### Run B — Available Compatible Model (`AUDITRA_GEMINI_MODEL=gemini-3.5-flash-lite`, live inference)
- **Total elapsed:** `79.96s` across 4 cases; **4/4 completed (100.00% match)**, `0` errors.

| Case | Image | Expected | Actual | Status | Finding ID | Observation |
|---|---|---|---|---|---|---|
| `case_1` | `clear_counter.jpg` | `pass` | `pass` | `completed` | `fnd_0a570c9c3dde4684` | The checkout counter surface and the customer approach path are clearly visible, clean, and completely unobstructed by boxes, standees, cables, or clutter. |
| `case_2` | `obstructed_counter.jpg` | `fail` | `fail` | `completed` | `fnd_8298bcb1644a44ab` | The customer approach path is visibly blocked by multiple large cardboard boxes, a promotional standee, and loose coiled cables strewn across the floor. |
| `case_3` | `cropped_approach.jpg` | `insufficient_evidence` | `insufficient_evidence` | `completed` | `fnd_14918d3670ac4e31` | The photograph shows the checkout counter surface with POS equipment, but the customer approach path is completely cropped out from the frame, making it impossible to verify if the approach area is clear. |
| `case_4` | `corrected_counter.jpg` | `pass` | `pass` | `completed` | `fnd_d0592f9912f24c00` | The checkout and service counter surface as well as the direct customer approach path are completely clear of boxes, standees, loose cables, and temporary clutter. |

#### Single-Image Live Latency Spot Checks
- `clear_counter.jpg` (`gemini-3.5-flash-lite` via `interactions.create`): `3.42s` -> `completed` (`pass`).
- `clear_counter.jpg` (`gemini-4-hydrogen`, `AUDITRA_GEMINI_TIMEOUT_SECONDS=5`): `5.xxs` -> `provider_unavailable` (confirmed live timeout classification).

---

## 11. End-to-End Integration Results (Live Uvicorn + PostgreSQL `auditra_dev`)

| Test | Mode | Result | Evidence |
|---|---|---|---|
| **Test 1 — Clear counter** (`clear_counter.jpg`) | Live FastAPI + PG + Live `gemini-3.5-flash-lite` | **PASS** (API/DB; browser **BLOCKED**) | `201` `ev_805f2a58a5814b14` -> `completed` (`pass`) in `3.20s` (`fnd_19ab37753e414a46`); SHA-256 verified in DB & binary retrieval. |
| **Test 2 — Obstructed counter** (`obstructed_counter.jpg`) | Live FastAPI + PG + Live `gemini-3.5-flash-lite` | **PASS** (API/DB) | `201` `ev_435c49bab3074924` -> `completed` (`fail`) in `4.31s`. |
| **Test 3 — Insufficient evidence** (`cropped_approach.jpg`) | Live FastAPI + PG + Live `gemini-3.5-flash-lite` | **PASS** (API/DB) | `201` `ev_daff07d836dc4ce9` -> `completed` (`insufficient_evidence`) in `2.61s`. |
| **Test 4 — Corrected counter** (`corrected_counter.jpg`) | Live FastAPI + PG + Live `gemini-3.5-flash-lite` | **PASS** (API/DB) | `201` `ev_7af0f644ef80490c` -> `completed` (`pass`) in `5.77s`; all 4 prior evidence files remained intact (`200`, matching SHA-256). |
| **Test 5 — Refresh & restart persistence** | Live FastAPI restart + PG `auditra_dev` | **PASS** (API/DB; browser refresh **BLOCKED**) | Restarted `uvicorn` between Test 1 and Test 2; `GET /audits/aud_2026_12_voltra_s17` & `GET .../finding` returned persisted `ev_805f2a58a5814b14` (`completed`/`pass`). |
| **Test 6 — Provider failure** (`AUDITRA_GEMINI_API_KEY=""`) | Live FastAPI + PG (controlled empty key) | **PASS** (API/DB) | Uploaded `no_key.jpg` -> `processing_status="provider_unavailable"`, `proposed_outcome=null`; private file preserved (`200`, SHA-256 match). |
| **Test 7 — Concurrent & out-of-order uploads** | Live HTTP concurrency + PG integration suite | **PASS** | Two concurrent HTTP uploads produced distinct IDs (`ev_f7e288cf6e5444ca`, `ev_308199740e71436a`) with `latest_evidence_id` and `finding.evidence_id` matching; plus `test_analysis_concurrency.py` & `review-state.test.ts` verified out-of-order completion protection. |
| **Test 8 — Invalid uploads** | Live FastAPI | **PASS** (API; UI **UNIT TESTED ONLY**) | Empty (`400`), `.txt` (`415`), corrupt JPEG (`400`), missing field (`422`). |
| **Test 9 — Private evidence access** | Live FastAPI + PG | **PASS** | `200` for `usr_dealer_s17` and `usr_auditor_01` (`Cache-Control: private, no-store`); `401` missing header; `403` stranger (`usr_stranger`) & auditor upload; `404` on `/storage/evidence/...` and `/static/...`. |

---

## 12. Deployment Findings (Vercel & Render)

- **Vercel (`https://auditra-ai-tawny.vercel.app`):**
  - **Observed:** Serving HTTP `200` on `/`, `/dealer`, `/auditor`, `/status`. Client JS bundle embeds `NEXT_PUBLIC_API_BASE_URL=https://auditra-ai-api.onrender.com`.
  - **Root causes of earlier "Unavailable" symptoms:**
    1. `ApiStatusPanel.tsx` had a hard `4000 ms` timeout, causing Render cold starts (30–60s) to immediately display `Unavailable` (**FIXED** with bounded `35000 ms` single wake-up retry).
    2. Hosted Render backend `https://auditra-ai-api.onrender.com/health/live` timed out (`ReadTimeout` after `75.12s` and `15.06s` on repeated probes).
- **Render (`https://auditra-ai-api.onrender.com`):**
  - **Observed:** `/health/live` and `/health/ready` timed out (`ReadTimeout` at `75.12s` / `15.06s`), and Render startup failed after Alembic migrations with `ModuleNotFoundError: No module named 'httpx'` because `httpx` was declared under `[dependency-groups] dev` while imported at runtime by `backend/src/auditra/vision/gemini.py`.
  - **Repo-level fixes applied:**
    1. Moved `httpx>=0.27,<1.0` into `[project] dependencies` in `backend/pyproject.toml`, declared direct runtime imports `httpx2>=2.0.0,<3.0.0` and `starlette>=0.40,<2.0`, regenerated `backend/uv.lock`, and verified `uv sync --locked --no-dev --python 3.12` + `from auditra.main import app` + live `uvicorn` `/health/live` (`200`) and `/health/ready` (`200`) in an isolated production-only venv.
    2. Normalized `postgres://`/`postgresql://` -> `postgresql+psycopg://` in `config.py`, and supported comma-separated `AUDITRA_CORS_ORIGINS` strings.
  - **Architectural Batch 1 limits for hosted Render:**
    - Render free/ephemeral disks lose `backend/storage/evidence` on redeploy/restart unless a Render Persistent Disk is mounted at `AUDITRA_EVIDENCE_STORAGE_DIR` (or object storage is added in Batch 2+).
    - `AnalysisDispatcher` runs in-process inside FastAPI lifespan; Render single-instance web service works for Batch 1 demo, while multi-worker scaling requires an external worker/queue in future batches.
    - `/api/v1/*` routes intentionally return `401` when `AUDITRA_ENVIRONMENT=production` because Batch 1 has no production authentication yet (Batch 2).

### Required Platform Dashboard Configuration (Manual)

1. **Render** -> Project **`auditra-ai-api`** -> **Settings** & **Environment**:
   - **Root Directory:** `backend`
   - **Build Command:** `pip install uv && uv sync --locked --no-dev --python 3.12`
   - **Pre-Deploy / Start Command:** `uv run --no-sync alembic upgrade head && uv run --no-sync python -m auditra.seed && uv run --no-sync uvicorn auditra.main:app --host 0.0.0.0 --port $PORT`
   - **Health Check Path:** `/health/live`
   - **Environment Variables:**
     - `AUDITRA_ENVIRONMENT` = `production`
     - `AUDITRA_DATABASE_URL` = `<Render PostgreSQL Internal Database URL>`
     - `AUDITRA_CORS_ORIGINS` = `["https://auditra-ai-tawny.vercel.app"]`
     - `AUDITRA_GEMINI_API_KEY` = `<your Gemini API key>`
     - `AUDITRA_GEMINI_MODEL` = `gemini-3.5-flash-lite` (or `gemini-4-hydrogen`)
     - `AUDITRA_EVIDENCE_STORAGE_DIR` = `/var/data/evidence` (attach a Render Persistent Disk at `/var/data` if persistent uploads across restarts are needed)
   - **Redeploy:** Manual Deploy -> *Clear build cache & deploy* after saving variables; verify `GET https://auditra-ai-api.onrender.com/health/live` (`200`) and `/health/ready` (`200`).
2. **Vercel** -> Project **`auditra-ai`** -> **Settings -> Environment Variables**:
   - **Root Directory:** `apps/web`
   - `NEXT_PUBLIC_API_BASE_URL` = `https://auditra-ai-api.onrender.com` (no trailing slash)
   - **Redeploy:** Trigger a production redeploy from `main` after merging `fix/batch-1-stabilization` so the new `ApiStatusPanel` cold-start handling is live; verify `https://auditra-ai-tawny.vercel.app/status` shows **Reachable** and **Ready**.

---

## 13. Bugs Discovered

| Severity | Component | Description & Root Cause | Status |
|---|---|---|---|
| **Critical** | Frontend (`apps/web/src/lib/api.ts`) | `/api/v1/*` calls omitted `X-Auditra-User-Id`, failing `401` against live backend. | Fixed |
| **Critical** | Vision (`backend/src/auditra/vision/gemini.py`) | `google.genai._interactions_errors.*` (including `APITimeoutError`, `RateLimitError`, `InternalServerError`) fell through `_classify_exception` to `failed` instead of `provider_unavailable`. | Fixed |
| **Critical** | Deployment / Packaging (`backend/pyproject.toml`, `backend/uv.lock`) | Render failed startup after migrations with `ModuleNotFoundError: No module named 'httpx'` because `httpx` was only in `[dependency-groups] dev` while `gemini.py` imports `httpx` and `httpx2` (`main.py` imports `starlette`). | Fixed (verified in isolated `--no-dev` venv) |
| **High** | Deployment / Frontend (`ApiStatusPanel.tsx`) | `4000 ms` health timeout caused false `Unavailable` states on cold-starting Render backends. | Fixed |
| **High** | Deployment (`https://auditra-ai-api.onrender.com`) | Hosted Render API failed/timed out prior to the `httpx` packaging fix; requires redeploy from fixed code. | Pending Redeploy |
| **High** | Vision (`gemini-4-hydrogen` live availability) | Default `gemini-4-hydrogen` experienced `503 UNAVAILABLE` / >30s timeouts on Google API during evaluation. | Mitigated (`provider_unavailable` classified; `gemini-3.5-flash-lite` verified) |
| **Medium** | Backend (`config.py`) | `AUDITRA_CORS_ORIGINS` failed on comma-separated strings; `postgres://`/`postgresql://` URLs defaulted to missing `psycopg2`. | Fixed |
| **Medium** | Backend (`api/health.py`, `authorization.py`) | `/health/*` bypassed `app.state.settings`; `::ffff:127.0.0.1` loopback was rejected. | Fixed |
| **Low** | Frontend UI (`AuditorReviewClient.tsx`, `EvidenceViewer.tsx`) | `Refresh review` lacked `disabled={state.isRechecking}`; modal close button lacked focus management and was `32px`. | Fixed |

---

## 14. Corrections Implemented

- Updated `backend/src/auditra/vision/gemini.py` to classify `google.genai._interactions_errors.*` and `ContinuationInterruptedError` and pass `timeout=float(self._timeout_seconds)` to `client.interactions.create`.
- Updated `backend/src/auditra/config.py` with `database_url` psycopg driver normalization and comma-separated `cors_origins` support.
- Updated `backend/src/auditra/api/health.py` to use `get_request_settings` and `backend/src/auditra/services/authorization.py` to strip `::ffff:` on local loopback checks.
- Updated `apps/web/src/lib/audit-types.ts`, `apps/web/src/lib/api.ts`, `DealerSubmissionClient.tsx`, and `useAuditReview.ts` to attach `X-Auditra-User-Id` (`usr_dealer_s17` / `usr_auditor_01`) and sanitize `/health/*` error details.
- Updated `apps/web/src/components/ApiStatusPanel.tsx` with a single bounded `35000 ms` wake-up retry for cold-starting remote hosts.
- Updated `apps/web/src/components/AuditorReviewClient.tsx` and `EvidenceViewer.tsx` for button disabled consistency, `38px`/`40px` touch targets, and modal keyboard focus management.
- Updated `backend/pyproject.toml` and regenerated `backend/uv.lock` to move `httpx` into production dependencies and declare direct runtime dependencies `httpx2` and `starlette`.
- Updated documentation (`AGENTS.md`, `README.md`, `apps/web/README.md`, `apps/web/docs/batch-1-ui-verification.md`, `backend/README.md`, `contracts/batch-1/README.md`, `docs/architecture.md`, `docs/development.md`) with accurate Batch 1 status, Render deployment commands, PowerShell/native PostgreSQL instructions, and the 3-batch roadmap.
- Added 10 new regression tests (`test_gemini_vision.py`, `test_health.py`, `api-client.test.ts`).

---

## 15. Files Modified

- `backend/pyproject.toml`
- `backend/uv.lock`
- `backend/src/auditra/vision/gemini.py`
- `backend/src/auditra/config.py`
- `backend/src/auditra/api/health.py`
- `backend/src/auditra/services/authorization.py`
- `backend/tests/test_gemini_vision.py`
- `backend/tests/test_health.py`
- `apps/web/src/lib/audit-types.ts`
- `apps/web/src/lib/api.ts`
- `apps/web/src/components/ApiStatusPanel.tsx`
- `apps/web/src/components/DealerSubmissionClient.tsx`
- `apps/web/src/components/AuditorReviewClient.tsx`
- `apps/web/src/components/EvidenceViewer.tsx`
- `apps/web/src/hooks/useAuditReview.ts`
- `apps/web/tests/api-client.test.ts`
- `AGENTS.md`
- `README.md`
- `apps/web/README.md`
- `apps/web/docs/batch-1-ui-verification.md`
- `backend/README.md`
- `contracts/batch-1/README.md`
- `docs/architecture.md`
- `docs/development.md`
- `docs/reports/batch-1-verification.md` (this report)

*(Untracked local environment files `backend/.env` and `apps/web/.env.local` remain gitignored.)*

---

## 16. Remaining Limitations

1. **Browser E2E automation (`BLOCKED`):** Live headless/DevTools browser walkthrough on the newly integrated build could not run because Chrome remote debugging (`DevToolsActivePort`) was disabled on the host.
2. **Hosted Render deployment (`FAIL`):** `https://auditra-ai-api.onrender.com/health/live` timed out at `75.12s`; requires Render dashboard inspection, root/build/start/env verification, and redeploy.
3. **`gemini-4-hydrogen` upstream latency:** Experiencing `503` / >30s spikes during testing (`gemini-3.5-flash-lite` completed 4/4 in 2.6–5.8s).
4. **Batch 1 intentional scope boundaries:** Development-only `X-Auditra-User-Id` auth fails closed in production; local disk storage is single-node; in-process `AnalysisDispatcher` provides at-least-once recovery via lease expiration.

---

## 17. Commands Required to Reproduce Verification

```powershell
# Backend (from backend/)
.venv\Scripts\alembic.exe upgrade head
.venv\Scripts\alembic.exe check
.venv\Scripts\python.exe -m auditra.seed
.venv\Scripts\pytest.exe -v -p no:cacheprovider --basetemp="<writable-temp-dir>"

# Live Gemini evaluation (from backend/ with AUDITRA_GEMINI_API_KEY in backend/.env)
$env:AUDITRA_GEMINI_MODEL = "gemini-3.5-flash-lite"
.venv\Scripts\python.exe -m auditra.vision.evaluate
Remove-Item Env:AUDITRA_GEMINI_MODEL

# Frontend (from apps/web/)
npm.cmd test
npm.cmd run lint
npm.cmd run typecheck
npm.cmd run build
```

---

## 18. Batch 2 Readiness Recommendation

### Verification Summary Table

| Component | Status | Evidence | Remaining Action |
|---|---|---|---|
| Frontend | **PASS** | `npm.cmd test` (`20/20`), `lint`, `typecheck`, `build` passed after all edits. | Enable Chrome remote debugging if browser automation sign-off is desired before merge. |
| Backend | **PASS** | `125/125` pytest tests passed; live FastAPI Tests 1–9 passed. | None for Batch 1 code. |
| PostgreSQL | **PASS** | Native PG 18 (`auditra_dev` & `auditra_test`), Alembic `20261214_0002 (head)`, idempotent seed verified. | None locally. |
| Evidence storage | **PASS** | Private writes, SHA-256 verification, `404` on static paths, `Cache-Control: private, no-store`. | Attach Render Persistent Disk / object storage for hosted persistence. |
| Gemini Vision AI | **PASS** | `49/49` unit/eval tests; live `gemini-3.5-flash-lite` `4/4` (`100%`); live `gemini-4-hydrogen` timeout -> `provider_unavailable`. | Monitor `gemini-4-hydrogen` upstream load or configure `gemini-3.5-flash-lite` in `.env` as needed. |
| API integration | **PASS** | Live `/dealer` (`usr_dealer_s17`) and `/auditor` (`usr_auditor_01`) payloads & headers verified against live FastAPI + PG. | None. |
| End-to-end workflow | **PASS** | Tests 1–9 verified live via HTTP -> FastAPI -> PostgreSQL -> Gemini -> private file stream (API/DB). | Execute interactive Chrome walkthrough once remote debugging is enabled. |
| Error handling | **PASS** | Invalid files (`400`/`415`/`422`), unauth/forbidden (`401`/`403`), provider unavailable (`provider_unavailable`), and timeouts verified. | None. |
| UI/UX | **BLOCKED** | Code-level a11y/focus/target fixes applied and compiled cleanly; rendered Chrome DevTools audit blocked by missing `DevToolsActivePort`. | Run browser viewport audit (`375px`, `768px`, `1366px`, `1920px`) with Chrome remote debugging enabled. |
| Vercel deployment | **PASS** | `https://auditra-ai-tawny.vercel.app` returns `200` on `/`, `/dealer`, `/auditor`, `/status`. | Redeploy from `main` after merging `fix/batch-1-stabilization`. |
| Render deployment | **FAIL** | `https://auditra-ai-api.onrender.com/health/live` timed out prior to fix (`httpx` missing in `--no-dev`); isolated `uv sync --locked --no-dev --python 3.12` + `from auditra.main import app` + live `/health/*` now pass locally. | Merge/push `fix/batch-1-stabilization` and redeploy Render with updated build/start commands. |
| Documentation | **PASS** | All READMEs, `AGENTS.md`, `contracts/batch-1/README.md`, `docs/architecture.md`, `docs/development.md` updated. | None. |

### Final Verdicts

- **Local Batch 1 readiness:** **READY WITH LIMITATIONS** *(All backend, database, migration, seed, Gemini live/offline, API E2E, and frontend static/unit checks pass; only interactive Chrome browser automation remained `BLOCKED` due to `DevToolsActivePort` not being enabled on the host.)*
- **Hosted deployment readiness:** **BLOCKED** *(Vercel serves `200`, but Render API `https://auditra-ai-api.onrender.com/health/live` timed out after `75.12s` and requires platform-side inspection/redeploy, plus hosted `/api/v1/*` intentionally remains fail-closed until Batch 2 authentication.)*

**Recommendation:** Review and merge `fix/batch-1-stabilization` into `main` (optionally after a quick manual `/dealer` -> `/auditor` smoke check in Chrome), resolve the Render backend startup in the Render dashboard, and then open **Batch 2**.
