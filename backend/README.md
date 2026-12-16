# Auditra AI Backend

Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, and isolated vision analysis contracts for Auditra AI.

## Dependency Workflow and Environment

This package uses [`uv`](https://docs.astral.sh/uv/) with [`pyproject.toml`](pyproject.toml) and the committed [`uv.lock`](uv.lock) lockfile.

All commands below assume your working directory is `backend/`.

### Install Dependencies

```powershell
uv sync --dev
```

### Configuration Loading

`auditra.config.Settings` (in [`src/auditra/config.py`](src/auditra/config.py)) loads settings deterministically from:

1. Process environment variables (`AUDITRA_` prefix).
2. `backend/.env` (resolved relative to `backend/`, never the repository root).

Create `backend/.env` safely without overwriting an existing file:

```powershell
if (-not (Test-Path .env)) { Copy-Item ..\.env.example .env }
```

No Gemini API key is required to start the backend, upload evidence, or run the offline test suite (without a key, background analysis cleanly persists `provider_unavailable` with `proposed_outcome: null`).

## Starting the API Server

```powershell
uv run uvicorn auditra.main:app --reload --host 127.0.0.1 --port 8000
```

## Production Deployment (Render)

When deploying `backend/` without dev dependencies:

- **Root Directory:** `backend`
- **Build Command:** `pip install uv && uv sync --locked --no-dev --python 3.12`
- **Start Command:** `uv run --no-sync alembic upgrade head && uv run --no-sync python -m auditra.seed && uv run --no-sync uvicorn auditra.main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/health/live`
- **Required Env Vars:** `AUDITRA_ENVIRONMENT=production`, `AUDITRA_DATABASE_URL`, `AUDITRA_CORS_ORIGINS`, `AUDITRA_GEMINI_API_KEY`, `AUDITRA_GEMINI_MODEL`, and `AUDITRA_EVIDENCE_STORAGE_DIR` (pointing to a mounted Persistent Disk if uploaded photos must survive restarts).

Runtime dependencies imported by `auditra` (including `httpx`, `httpx2`, and `starlette`) are declared in `[project] dependencies` in [`pyproject.toml`](pyproject.toml) so `uv sync --locked --no-dev` installs everything needed for `from auditra.main import app`.

## Implemented Health Endpoints

| Method & Path | Purpose | Status Codes | Example Response |
|---|---|---|---|
| `GET /health/live` | Confirms the API process is running (independent of PostgreSQL) | `200 OK` | `{"status":"live","service":"auditra-api","version":"0.1.0"}` |
| `GET /health/ready` | Runs a bounded `SELECT 1` connectivity check against PostgreSQL | `200 OK` (healthy) / `503 Service Unavailable` (DB unreachable) | `200`: `{"status":"ready","service":"auditra-api","database":"connected","detail":null}`<br>`503`: `{"status":"unavailable","service":"auditra-api","database":"unavailable","detail":"Database connectivity check failed."}` |

## Database Migrations & Canonical Seeding

Alembic ([`alembic.ini`](alembic.ini) and [`migrations/env.py`](migrations/env.py)) uses `get_settings().database_url` and `auditra.db.Base.metadata` so migrations share the exact database configuration as FastAPI.

With PostgreSQL running (`docker compose up -d` from repository root or native PostgreSQL) and `backend/.env` configured:

```powershell
uv run alembic upgrade head
uv run alembic current
uv run alembic heads
uv run python -m auditra.seed
```

The seed command (`python -m auditra.seed`) is idempotent: running it multiple times preserves existing operational records (`evidence`, `analysis_findings`, and `latest_evidence_id`) without creating duplicates or resetting uploaded evidence.

Canonical Batch 1 identifiers seeded:
- **Company:** `comp_voltra` (`Voltra Electronics Retail`)
- **Outlet:** `outlet_voltra_s17` (`Voltra Electronics - Sector 17 Flagship`, `Chandigarh`)
- **Dealer:** `usr_dealer_s17`
- **Auditor:** `usr_auditor_01` (`Rohan Kulkarni`)
- **Checklist:** `chk_retail_compliance` (`1.0.0`)
- **Rule:** `rule_counter_unobstructed` (`Counter Unobstructed`)
- **Audit:** `aud_2026_12_voltra_s17` (`status: assigned`, `due_at: 2026-12-18T18:00:00Z`)

## Batch 1 Evidence Storage & Validation

- **Private storage directory:** `backend/storage/evidence` by default (configurable via `AUDITRA_EVIDENCE_STORAGE_DIR`, resolved deterministically relative to `backend/`). Never mounted as a public static directory and ignored by Git.
- **Upload size limit:** `10485760` bytes (10 MiB, configurable via `AUDITRA_MAX_UPLOAD_BYTES`).
- **Image pixel limit:** `25000000` pixels (25 MP, configurable via `AUDITRA_MAX_IMAGE_PIXELS`).
- **Supported image formats:** `image/jpeg`, `image/png`, and `image/webp` only. Uploads are validated via Pillow (`verify()` + full `load()` pixel decode), checked against declared MIME types to block spoofing, and must be single-frame static photographs (animated/multi-frame images are rejected with HTTP `415`).
- **Original bytes:** Accepted evidence bytes are stored atomically using server-generated opaque keys (`<evidence_id>.<ext>`) without recompression or path dependence on original filenames.

## Development Identity & Access Control

In `AUDITRA_ENVIRONMENT=development` (on local requests only), protected `/api/v1` endpoints resolve the caller identity from:

```http
X-Auditra-User-Id: usr_dealer_s17   # Assigned dealer (read audit, upload evidence, read evidence & finding)
X-Auditra-User-Id: usr_auditor_01   # Assigned auditor (read audit, read evidence & finding; cannot upload)
```

- Outside `development` (`test` or `production`), `X-Auditra-User-Id` is rejected fail-closed with HTTP `401`.
- Health endpoints (`/health/live`, `/health/ready`) remain open without identity headers.
- Client-supplied role headers are never trusted; permissions are resolved from PostgreSQL outlet/audit assignments.
- **Frontend integration (`apps/web/`):** [`apps/web/src/lib/api.ts`](../apps/web/src/lib/api.ts) attaches `X-Auditra-User-Id` (`usr_dealer_s17` on `/dealer`, `usr_auditor_01` on `/auditor`) when calling `/api/v1/...` in local development. Because plain `<img>` elements cannot attach custom headers, the frontend retrieves private evidence via authenticated `fetch` and renders the returned `Blob` through an object URL.

## Batch 1 API Endpoints & Error Conventions

All business routes are mounted under `/api/v1`:

| Method & Path | Purpose | Success Status |
|---|---|---|
| `GET /api/v1/audits/{audit_id}` | Retrieve assigned audit metadata and rule assignments | `200 OK` |
| `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence` | Upload multipart `file` (`JPEG`/`PNG`/`WebP`), store privately, and persist a `pending` finding | `201 Created` |
| `GET /api/v1/evidence/{evidence_id}/file` | Stream original privately stored image bytes (`Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`) | `200 OK` (binary) |
| `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding` | Retrieve finding for `latest_evidence_id` (transitions `pending` → `processing` → terminal state) | `200 OK` |

**Error status conventions:**
- `400`: Empty, corrupt, or truncated image payload.
- `401`: Missing or invalid identity, or `X-Auditra-User-Id` used outside `development`.
- `403`: Caller lacks authorization for the audit/outlet or auditor attempted dealer upload.
- `404`: Unknown audit/rule/evidence, or `GET .../finding` before any evidence has been uploaded (`"No evidence has been uploaded for this audit rule yet."`, matched by `apps/web/src/lib/review-state.ts`).
- `413`: Upload exceeds `AUDITRA_MAX_UPLOAD_BYTES` or `AUDITRA_MAX_IMAGE_PIXELS`.
- `415`: Unsupported format, animated/multi-frame image, or MIME-type mismatch.
- `422`: Missing or malformed multipart form request.
- `500` / `503`: Storage inconsistency (sanitized without leaking paths) or database persistence failure.

**Latest-evidence behavior:** Each accepted upload acquires a `SELECT ... FOR UPDATE` row lock on `audit_rules`, increments a monotonic `upload_sequence`, stores every upload independently, and updates `latest_evidence_id` transactionally. Analysis workers only update their own `analysis_findings` row and never mutate `latest_evidence_id` or `upload_sequence`. Older uploads remain retrievable via `/api/v1/evidence/{evidence_id}/file`, and `GET .../finding` always resolves by `latest_evidence_id`.

## Background Vision Analysis Lifecycle (Phase 2)

- **Service & dependency injection:** [`src/auditra/services/analysis.py`](src/auditra/services/analysis.py) manages claiming, integrity checks, `AnalysisRequest` construction, result validation, and terminal persistence. [`create_app`](src/auditra/main.py) accepts optional `analyzer` or `analyzer_factory` overrides for tests and defaults in runtime to per-invocation `GeminiVisionAnalyzer(settings=resolved)` instances (preventing shared mutable client state across threads).
- **Worker dispatcher & lifecycle:** FastAPI `lifespan` starts and cleanly stops `AnalysisDispatcher` (bounded `ThreadPoolExecutor`, default `AUDITRA_ANALYSIS_WORKER_COUNT=2`, `AUDITRA_ANALYSIS_POLL_INTERVAL_SECONDS=0.5`, `AUDITRA_ANALYSIS_LEASE_SECONDS=120`, toggleable via `AUDITRA_ANALYSIS_AUTO_DISPATCH`). `POST .../evidence` commits the `pending` row, wakes the dispatcher, and immediately returns HTTP `201` without blocking on inference.
- **State machine:**
  - `pending` (`proposed_outcome: null`) — upload accepted, awaiting worker claim.
  - `processing` (`proposed_outcome: null`) — committed before analyzer invocation so concurrent `GET .../finding` calls observe active progress.
  - `completed` (`proposed_outcome`: `pass` | `fail` | `insufficient_evidence` | `needs_review`, `advisory_only: true`).
  - `provider_unavailable` (`proposed_outcome: null`) — missing `AUDITRA_GEMINI_API_KEY`, timeout, network failure, quota (`429`), or `5xx` from Gemini; original evidence preserved.
  - `failed` (`proposed_outcome: null`) — missing/corrupt stored file, SHA-256 mismatch, unexpected analyzer exception, mismatched IDs, or invalid response payload; original evidence preserved.
- **Claiming & stale-worker protection:** Workers claim eligible `pending` or expired-lease `processing` rows using PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED`, assign a unique `claim_token` and `lease_expires_at`, release DB locks before invoking Gemini, and perform a conditional `UPDATE ... WHERE finding_id = :id AND processing_status = 'processing' AND claim_token = :token` so stale workers cannot overwrite newer attempts.
- **Restart recovery:** Clean shutdown releases uncompleted claims owned by the stopping process's `claim_token`s back to `pending`; hard crashes recover automatically once `lease_expires_at <= now` without stealing active leases from live workers. Terminal states (`completed`, `provider_unavailable`, `failed`) survive restarts and are never re-executed automatically.
- **Finding ID strategy:** The backend owns a stable `fnd_<hex>` primary key created at upload time (`analysis_findings.finding_id`) and preserves it across all transitions; the adapter's generated ID is recorded internally in `analysis_findings.provider_finding_id`.

### Backend Analyzer Invocation Pattern (For Veer)

From [`src/auditra/services/analysis.py`](src/auditra/services/analysis.py), the backend loads persisted evidence and rule context, builds `AnalysisRequest` with verified original bytes, invokes `VisionAnalyzer.analyze`, and validates before persisting:

```python
job = claim_next_analysis_job(session_factory, lease_seconds=120)
request = build_analysis_request(job, storage)
# Constructs:
# AnalysisRequest(
#     audit_id=job.audit_id,
#     rule_id=job.rule_id,
#     rule_criterion=job.rule_criterion,
#     required_view=job.required_view,
#     evidence_id=job.evidence_id,
#     image_bytes=verified_original_bytes,
#     media_type=job.media_type,
# )
raw_result = analyzer_factory().analyze(request)
outcome = validate_analyzer_result(raw_result, job)
persist_terminal_outcome(session_factory, job, outcome)
```

### Frontend Integration Handoff Summary (For Faaiz)

- **Headers in development:** Include `X-Auditra-User-Id: usr_dealer_s17` (dealer upload/read) or `X-Auditra-User-Id: usr_auditor_01` (auditor read) on all `/api/v1/*` requests.
- **Private image rendering:** Fetch `/api/v1/evidence/{evidence_id}/file` with `X-Auditra-User-Id` and render the returned `Blob` via `URL.createObjectURL(...)`.
- **Finding lifecycle:** `GET .../finding` returns `404` before any upload (`"No evidence has been uploaded for this audit rule yet."`), then `200` with `processing_status` (`pending` → `processing` → `completed` | `provider_unavailable` | `failed`). `proposed_outcome` is non-null (`pass` | `fail` | `insufficient_evidence` | `needs_review`) **only** when `processing_status == "completed"`, and `advisory_only` is always `true`.
- **Latest-evidence correlation:** Always re-read `latest_evidence_id` from `GET /api/v1/audits/{audit_id}` and correlate `finding.evidence_id` against it.

## Reproducible PowerShell 5.1 Verification Examples

Working directory: `backend/` (with API running via `uv run uvicorn auditra.main:app --host 127.0.0.1 --port 8000`).

```powershell
$base = "http://127.0.0.1:8000"
$audit = "aud_2026_12_voltra_s17"
$rule = "rule_counter_unobstructed"
$dealer = "X-Auditra-User-Id: usr_dealer_s17"
$auditor = "X-Auditra-User-Id: usr_auditor_01"

# 1. Retrieve assigned audit
curl.exe -H $dealer "$base/api/v1/audits/$audit"

# 2. Upload counter photograph (dealer only)
curl.exe -X POST `
  -H $dealer `
  -F "file=@evaluation/counter_photos/obstructed_counter.jpg;type=image/jpeg" `
  "$base/api/v1/audits/$audit/rules/$rule/evidence"

# 3. Retrieve private evidence file (binary stream; replace <evidence_id>)
curl.exe -i -H $auditor `
  "$base/api/v1/evidence/<evidence_id>/file" `
  -o retrieved-counter.jpg

# 4. Retrieve current finding (transitions from pending -> processing -> terminal)
curl.exe -H $auditor "$base/api/v1/audits/$audit/rules/$rule/finding"
```

Observed local verification responses (`obstructed_counter.jpg`, `690334` bytes, SHA-256 `b612a0089e3c266042649e6b0cf6e634264f254b397fe33054591e87f43cee96`):
- `POST .../evidence` -> `HTTP 201`:
  `{"evidence_id":"ev_ff3f90a39e0e4115","audit_id":"aud_2026_12_voltra_s17","rule_id":"rule_counter_unobstructed","uploaded_by":"usr_dealer_s17","media_type":"image/jpeg","byte_size":690334,"private_url":"/api/v1/evidence/ev_ff3f90a39e0e4115/file","processing_status":"pending","uploaded_at":"2026-12-14T09:42:17.241590Z"}`
- `GET /api/v1/evidence/ev_ff3f90a39e0e4115/file` -> `HTTP 200`, `Content-Type: image/jpeg`, `Content-Length: 690334`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`; downloaded SHA-256 matched `b612a0089e3c266042649e6b0cf6e634264f254b397fe33054591e87f43cee96`.
- `GET .../finding` (live `GeminiVisionAnalyzer` with `AUDITRA_GEMINI_API_KEY` set) -> `HTTP 200`:
  `{"finding_id":"fnd_0c34b74d8f1f403f","audit_id":"aud_2026_12_voltra_s17","rule_id":"rule_counter_unobstructed","evidence_id":"ev_ff3f90a39e0e4115","processing_status":"completed","proposed_outcome":"fail","observation":"Stacked cardboard boxes, a tall promotional standee, and multiple loose cables on the floor directly obstruct the customer approach path in front of the checkout counter.","advisory_only":true}`
- `GET .../finding` (live `GeminiVisionAnalyzer` without `AUDITRA_GEMINI_API_KEY`) -> `HTTP 200`:
  `{"finding_id":"fnd_5d492128879c4b30","audit_id":"aud_2026_12_voltra_s17","rule_id":"rule_counter_unobstructed","evidence_id":"ev_ee2775cb955c4a37","processing_status":"provider_unavailable","proposed_outcome":null,"observation":"Gemini API credentials are not configured; set AUDITRA_GEMINI_API_KEY to run vision analysis.","advisory_only":true}`

## Batch 2 Operations (Auth, Bootstrap, Storage, Worker)

Canonical API contracts live in [`../contracts/batch-2/README.md`](../contracts/batch-2/README.md). Key Batch 2 backend additions:

- **Migrations & Seed:** `uv run alembic upgrade head` applies Batch 2 additive schema `20261215_0003` while preserving Batch 1 rows and historical WebP evidence. `uv run python -m auditra.seed` idempotently seeds canonical Batch 1 + Batch 2 demo entities (`comp_voltra`, `outlet_voltra_s17`, `outlet_voltra_s22`, `chk_retail_compliance`, `chk_electronics_dealer_v2`, `aud_2026_12_voltra_s17`) with placeholder `pending_activation` accounts (no hardcoded passwords).
- **Admin Bootstrap CLI:** Create or promote an active `ADMIN` account securely via interactive prompt, `--password-stdin`, or `AUDITRA_BOOTSTRAP_ADMIN_PASSWORD`:
  ```powershell
  uv run python -m auditra.bootstrap_admin --email admin@voltra.example --full-name "Admin User"
  ```
- **Authentication & RBAC:** Session authentication uses Argon2id (`argon2-cffi`), 32-byte tokens stored as SHA-256 digests in PostgreSQL (`auth_sessions`), `auditra_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` on HTTPS/prod/staging) and session-bound HMAC-SHA256 `auditra_csrf` (`X-CSRF-Token`), `AUDITRA_TRUSTED_ORIGINS` validation, failed-login rate limiting (`429`), and strict `ADMIN` / `AUDITOR` / `DEALER` RBAC across all routes (including `GET /api/v1/audits/{id}/rules/{rule_id}/finding` and private media). Legacy `X-Auditra-User-Id` requires explicit `AUDITRA_ALLOW_DEV_HEADER_AUTH=true` in `development`/`test` only and never works in `production`/`staging` or alongside session cookies.
- **Durable Private Storage:** Configured via `AUDITRA_STORAGE_BACKEND=local` (`LocalEvidenceStorage`) or `s3` (`S3CompatibleEvidenceStorage` using `boto3` with SHA-256 verification and zero public URLs).
- **Standalone Analysis Worker & Vision Integration (`#10` <-> `#11`):**
  ```powershell
  uv run python -m auditra.worker        # continuous SKIP LOCKED polling
  uv run python -m auditra.worker --once # drain eligible jobs and exit cleanly
  ```
  - `AnalysisWorker` (`src/auditra/worker.py`) and `process_one_job` (`src/auditra/services/jobs.py`) default to `VisionAnalysisService` (`src/auditra/vision/service.py`) configured from `Settings` (`gemini_model`, `gemini_prompt_version="b2-v1.0"`, `gemini_timeout_seconds`, `max_image_pixels`), using `GeminiVisionAnalyzer` with `retry_options={"attempts": 1}` and `automatic_continuation=False` so the worker remains the sole retry owner (up to 2 retries on transient provider errors).
  - `create_app` (`src/auditra/main.py`) and `POST /api/v1/audits/{audit_id}/evidence` (`src/auditra/api/audits.py`) default to `assess_image_quality` (`src/auditra/vision/quality.py`) honoring `settings.max_image_pixels` to emit non-blocking `QualityWarning` items synchronously without calling Gemini.
  - `src/auditra/services/vision_boundary.py` re-exports the canonical models from `auditra.vision.contracts` and retains explicit `analyzer=` / `quality_assessor=` test dependency injection. In deployment, run `uv run --no-sync python -m auditra.worker` as a separate service alongside `uvicorn`.

### Render Deployment Checklist (API & Standalone Worker)

Deploy two coordinated Render background/web services sharing the same PostgreSQL instance and shared private object storage (never rely on ephemeral container filesystems across separate Render services; configure private S3-compatible storage when API and worker run as separate services):

1. **API Service (`web`):**
   - Root/working directory: `backend`
   - Build / install command: `uv sync --locked --no-dev --python 3.12`
   - Release / pre-deploy migrations: `uv run --no-sync alembic upgrade head` and `uv run --no-sync python -m auditra.seed` (after taking a PostgreSQL backup)
   - Startup command: `uv run --no-sync uvicorn auditra.main:app --host 0.0.0.0 --port "$PORT"`
   - Required production env vars: `AUDITRA_ENVIRONMENT=production`, `AUDITRA_ALLOW_DEV_HEADER_AUTH=false`, strong 32+ byte `AUDITRA_SESSION_SECRET`, exact `AUDITRA_TRUSTED_ORIGINS` & `AUDITRA_CORS_ORIGINS` (e.g. `https://<vercel-app>.vercel.app`), `AUDITRA_FRONTEND_BASE_URL`, `AUDITRA_DATABASE_URL`, `AUDITRA_STORAGE_BACKEND=s3`, `AUDITRA_S3_BUCKET`, `AUDITRA_S3_REGION`, optional `AUDITRA_S3_ENDPOINT_URL`, `AUDITRA_S3_ACCESS_KEY_ID`, `AUDITRA_S3_SECRET_ACCESS_KEY`
   - Initial admin setup (one-time interactive/secure shell): `uv run --no-sync python -m auditra.bootstrap_admin --email <admin-email> --full-name "<name>"`
   - Health probes: `GET /health/live` (process liveness) and `GET /health/ready` (DB readiness)
2. **Worker Service (`worker`):**
   - Root/working directory: `backend`
   - Build / install command: `uv sync --locked --no-dev --python 3.12`
   - Startup command: `uv run --no-sync python -m auditra.worker`
   - Must share the exact `AUDITRA_DATABASE_URL` and private S3-compatible storage config (`AUDITRA_STORAGE_BACKEND=s3`, bucket/credentials) with the API service.
3. **Frontend & Hosted Upload Size Risk:**
   - Set `BACKEND_API_BASE_URL` on Vercel (`apps/web`) to the Render API service URL.
   - **Hosted Upload Size Warning:** Next.js `/api/proxy` verified up to `9,604,880` bytes (~9.16 MiB) locally, but Vercel Serverless Functions enforce an approximate `4.5 MiB` request body ceiling on hosted deployments; validate 4.5–10 MiB uploads on staging before production cutover.
4. **Safe Rollback Procedure:**
   - Always take a PostgreSQL snapshot before running `alembic upgrade head`. Because `20261215_0003` is additive and preserves Batch 1 tables/evidence, point-in-time DB snapshot restore is recommended if rollback is required rather than destructive schema downgrades on populated production tables.

## Running Tests (Unit & PostgreSQL Integration)

The test suite includes DB-independent unit tests and PostgreSQL integration tests (targeting disposable `auditra_test` — never `auditra_dev`):

```powershell
# Optional override (database name must end with _test):
# $env:AUDITRA_TEST_DATABASE_URL = "postgresql+psycopg://auditra:auditra_dev_password@localhost:5432/auditra_test"
uv run pytest -v

# If Windows denies access to default cache or %LOCALAPPDATA%\Temp pytest folders:
uv run pytest -v -p no:cacheprovider --basetemp="<writable-disposable-temp-dir>"
```

> **Known runtime & environment limitations:**
> - Background analysis uses an in-process PostgreSQL-backed dispatcher with lease recovery (at-least-once semantics across hard process crashes).
> - `UploadBodyLimitMiddleware` bounds both `Content-Length` and chunked upload streams on `POST /api/v1/audits/*/rules/*/evidence` (`AUDITRA_MAX_UPLOAD_BYTES + 64 KiB`) before multipart parsing; upstream proxy/ASGI request-body limits remain recommended for production.
> - PostgreSQL and private filesystem writes do not share a distributed atomic transaction; confirmed DB rollback deletes the new file, while transport ambiguity during `COMMIT` preserves it.
> - `compose.yaml` binds PostgreSQL port `5432` on all interfaces by default; restrict to `127.0.0.1` in local-only setups when coordinated.
> - `X-Auditra-User-Id` is a development-only identity simulation restricted to local `development` mode and is not production authentication.
> - Live Gemini inference requires `AUDITRA_GEMINI_API_KEY` in `backend/.env`. When `AUDITRA_GEMINI_MODEL=gemini-4-hydrogen` experiences high-demand spikes exceeding `AUDITRA_GEMINI_TIMEOUT_SECONDS=30`, `google.genai._interactions_errors.APITimeoutError` or `InternalServerError` (`503`) is classified cleanly as `provider_unavailable` (`proposed_outcome: null`) with evidence preserved. Alternative compatible models (such as `gemini-3.5-flash-lite`) can be selected via `AUDITRA_GEMINI_MODEL`.

The vision contract in [`src/auditra/vision/contracts.py`](src/auditra/vision/contracts.py) can also be imported directly without initializing FastAPI, SQLAlchemy, or any AI SDK:

```powershell
uv run python -c "from auditra.vision.contracts import AnalysisRequest, ProposedFinding, VisionAnalyzer; print(ProposedFinding.__name__)"
```

[`tests/test_vision_contract.py`](tests/test_vision_contract.py) verifies that [`../contracts/batch-1/examples/proposed-finding.json`](../contracts/batch-1/examples/proposed-finding.json) validates against `ProposedFinding` and matches the IDs across all Batch 1 fixture files.

## Vision Analysis (Gemini Adapter)

`auditra.vision.gemini.GeminiVisionAnalyzer` implements `auditra.vision.contracts.VisionAnalyzer` synchronously using the `google-genai` Interactions API while keeping [`src/auditra/vision/contracts.py`](src/auditra/vision/contracts.py) free of model SDK imports.

### Configuration

Set your local Gemini credentials in `backend/.env` (ignored by Git; copy from [`backend/.env.example`](.env.example) or [`../.env.example`](../.env.example) and never commit real keys):

```ini
AUDITRA_GEMINI_API_KEY=<your-local-api-key>
AUDITRA_GEMINI_MODEL=gemini-4-hydrogen
AUDITRA_GEMINI_TIMEOUT_SECONDS=30
```

### Standalone Local CLI Runner

Analyze a local counter image without starting PostgreSQL, FastAPI, or the web frontend:

```powershell
uv run python -m auditra.vision.cli path\to\counter.jpg
```

### Four-Photo Batch Evaluation

1. Place four permitted, non-sensitive counter photographs inside `backend/evaluation/counter_photos/` matching [`evaluation/counter_photos/manifest.json`](evaluation/counter_photos/manifest.json):
   - `clear_counter.jpg` (expected: `pass`)
   - `obstructed_counter.jpg` (expected: `fail`)
   - `cropped_approach.jpg` (expected: `insufficient_evidence`)
   - `corrected_counter.jpg` (expected: `pass`)
   - Supported formats: JPEG (`.jpg` / `.jpeg`), PNG (`.png`), or WebP (`.webp`). If using PNG or WebP filenames, update the corresponding `image` entry in `manifest.json`.
2. Ensure `AUDITRA_GEMINI_API_KEY` is set in `backend/.env`.
3. Run the evaluation from `backend/`:

```powershell
uv run python -m auditra.vision.evaluate
```

4. Inspect the generated reports in `backend/evaluation/reports/`:
   - `evaluation_report.json` — summary metrics (`completed_cases`, `correct_predictions`, `incorrect_predictions`, `provider_errors`, `processing_errors`, `input_errors`, `accuracy_on_completed`) and per-case details.
   - `evaluation_report.csv` — tabular expected vs. actual outcomes, processing statuses, result categories, and observations.
   - Accuracy is computed strictly over `completed` cases (`correct_predictions / completed_cases`); `provider_unavailable`, `failed`, and missing-image cases are tracked separately as errors and never counted as predictions.

### Batch 2 Multi-Rule Vision Evaluation

> **Current Dataset Status:** `backend/evaluation/batch2_pilot/` currently holds only **6 synthetic `dev/` seed images** (`dataset_status: "incomplete"`) against the Issue `#11` target of **60–100** real/staged dealership images. `held_out/` collection and independent dual-annotator reviews are **pending**, and **live Batch 2 Gemini evaluation has not yet been completed**.

1. **Directory layout ([`evaluation/batch2_pilot/`](evaluation/batch2_pilot/README.md)):**
   - `dev/` — Development split (currently `scene_synth_counter_01/` with 6 non-empty synthetic JPEGs).
   - `held_out/` — Physically separated evaluation split (currently empty; pending disjoint outlet photos and dual-annotator review).
   - `manifest.json` — Versioned manifest (`b2-pilot-v0.1`) recording `images`, `reference_images`, `test_cases`, and uncollected `missing_assets` gaps.
   - `reports/` — Output directory for `evaluation_results.json` and `evaluation_results.csv`.
2. **Six canonical Batch 2 inspection rules ([`src/auditra/vision/rules.py`](src/auditra/vision/rules.py)):**
   - `rule_counter_unobstructed` (`store_operations`)
   - `rule_promo_signage_visible` (`brand_merchandising`)
   - `rule_product_display_organized` (`merchandising_display`)
   - `rule_promotional_material_present` (`brand_merchandising`)
   - `rule_inspection_area_clean` (`store_hygiene`)
   - `rule_reference_display_match` (`visual_merchandising`, requires an approved reference image)
   - Note: `VisionAnalysisService` and `GeminiVisionAnalyzer` remain rule-agnostic and accept dynamically supplied frozen rules outside this catalog.
3. **Split isolation, provenance & annotation rules:**
   - Scenes (`scene_id`), outlets (`outlet_id`), and corrected-evidence sequences must stay strictly in one split (`dev` or `held_out`); `load_batch2_manifest()` rejects cross-split overlap.
   - Every image records `provenance`, `license`, `image_type` (`real`, `staged`, or `synthetic`), `expected_outcome`, `supporting_evidence`, `known_visual_limitations`, and `annotation_source`.
   - `held_out` entries require two independent submitted annotators (`annotator_1`, `annotator_2`), explicit `agreement`, `reconciliation_decision`, and `reconciliation_rationale` (`annotation_status: "reconciled"`); unreviewed entries remain `pending` and fail preflight.
4. **Offline evaluation tests (mocked, no Gemini key required):**

```powershell
uv run pytest tests/test_gemini_evaluation.py tests/test_vision_service_b2.py tests/test_vision_contract.py tests/test_image_quality.py tests/test_multirule_routing.py tests/test_gemini_vision.py -v
```

5. **Live Gemini evaluation commands (opt-in, requires `AUDITRA_GEMINI_API_KEY` in `backend/.env`):**

```powershell
# Development split (writes evaluation/batch2_pilot/reports/evaluation_results.{json,csv}):
uv run python -m auditra.vision.evaluate --dataset-dir evaluation\batch2_pilot --split dev --live

# Held-out split (requires frozen prompt/model confirmation via --confirm-held-out and reconciled held_out annotations):
uv run python -m auditra.vision.evaluate --dataset-dir evaluation\batch2_pilot --split held_out --live --confirm-held-out

# Custom dataset directory compatibility via --photos-dir or --dataset-dir:
uv run python -m auditra.vision.evaluate --photos-dir evaluation\batch2_pilot --split dev --live
```

- Supported CLI flags in `auditra.vision.evaluate`: `--dataset-dir`, `--photos-dir`, `--split {dev,held_out,all}`, `--manifest`, `--output-dir`, `--prompt-version`, `--model-name`, `--review-methodology {dual_reviewer,single_reviewer}`, `--unpaid-tier`, `--checkpoint-path`, `--resume`, `--rpm-limit`, `--min-interval-seconds`, `--max-requests`, `--freeze-config-path`, `--live`, and `--confirm-held-out`.
- Generated reports (`evaluation_results.json` and `evaluation_results.csv` in `--output-dir` or `<dataset_dir>\reports\`) report `dev` and `held_out` metrics separately without blending splits, declare `review_methodology` and `methodology_limitations` explicitly, exclude provider/processing errors from accuracy, and include 4-outcome confusion matrices, binary FP/FN definitions, latency (`avg_latency_ms`, `median_latency_ms`), and optional SDK token/cost telemetry.

6. **Private dataset archive intake & single-reviewer / optional dual-annotator reconciliation (external to Git):**

```powershell
# Validate private ZIP/CSV + optional requirements XLSX without writing files:
uv run python -m auditra.vision.mahindra_intake --zip-path <PATH_TO_PRIVATE_ZIP> --xlsx-path <PATH_TO_XLSX> --output-dir <PRIVATE_OUT_DIR> --dry-run

# Write pseudonymized dev/held_out split and blinded annotator sheets outside all Git worktrees:
uv run python -m auditra.vision.mahindra_intake --zip-path <PATH_TO_PRIVATE_ZIP> --xlsx-path <PATH_TO_XLSX> --output-dir <PRIVATE_OUT_DIR>

# Validate annotator submissions or near-duplicate adjudication CSVs:
uv run python -m auditra.vision.mahindra_intake --validate-annotations --output-dir <PRIVATE_OUT_DIR> --annotator1-csv <SHEET_1>
uv run python -m auditra.vision.mahindra_intake --validate-duplicates --output-dir <PRIVATE_OUT_DIR> --duplicates-csv <DUP_CSV>

# Combine initial (84-case) and supplemental (41-case) reviewer CSVs into one 125-case reviewer CSV:
uv run python -m auditra.vision.mahindra_intake --output-dir <PRIVATE_OUT_DIR> --combine-batches --primary-csv <PRIMARY_CSV> --supplemental-csv <SUPP_CSV> --combined-csv <COMBINED_CSV>

# Record provisional dev single-reviewer ground truth (held_out stays locked for dual-reviewer default),
# OR explicitly record approved single-reviewer Batch 2 methodology across dev and held_out:
uv run python -m auditra.vision.mahindra_intake --apply-single-reviewer --output-dir <PRIVATE_OUT_DIR> --annotator1-csv <SHEET_1>
uv run python -m auditra.vision.mahindra_intake --apply-single-reviewer --single-reviewer-methodology --cloud-processing-authorized --permission-reference "<PERMISSION_REF>" --output-dir <PRIVATE_OUT_DIR> --annotator1-csv <SHEET_1>

# Optional dual-reviewer workflow: inter-annotator agreement (Cohen's Kappa) and blinded reconciliation:
uv run python -m auditra.vision.mahindra_intake --agreement-report --output-dir <PRIVATE_OUT_DIR> --annotator1-csv <SHEET_1> --annotator2-csv <SHEET_2>
uv run python -m auditra.vision.mahindra_intake --reconcile --output-dir <PRIVATE_OUT_DIR> --annotator1-csv <SHEET_1> --annotator2-csv <SHEET_2>
```

### Python Invocation Example

```python
from auditra.vision.contracts import AnalysisRequest
from auditra.vision.gemini import GeminiVisionAnalyzer

analyzer = GeminiVisionAnalyzer()
finding = analyzer.analyze(
    AnalysisRequest(
        audit_id="aud_2026_12_voltra_s17",
        rule_id="rule_counter_unobstructed",
        rule_criterion=(
            "The entire checkout and service counter surface and its direct "
            "customer approach path must remain clear of boxes, promotional "
            "standees, loose cables, and temporary clutter."
        ),
        required_view="Full checkout counter and unobstructed customer approach captured in one frame.",
        evidence_id="ev_20261211_s17_counter_01",
        image_bytes=image_bytes,
        media_type="image/jpeg",
    )
)
```

### Example `completed` Response

```json
{
  "finding_id": "fnd_4a7f2b91c0d84e31",
  "audit_id": "aud_2026_12_voltra_s17",
  "rule_id": "rule_counter_unobstructed",
  "evidence_id": "ev_20261211_s17_counter_01",
  "processing_status": "completed",
  "proposed_outcome": "insufficient_evidence",
  "observation": "The checkout counter surface is visible and clear, but the photo is cropped above floor level and omits the customer approach path.",
  "advisory_only": true
}
```

### Example `provider_unavailable` Response

```json
{
  "finding_id": "fnd_9c12e8b0a3414f02",
  "audit_id": "aud_2026_12_voltra_s17",
  "rule_id": "rule_counter_unobstructed",
  "evidence_id": "ev_20261211_s17_counter_01",
  "processing_status": "provider_unavailable",
  "proposed_outcome": null,
  "observation": "Gemini API credentials are not configured; set AUDITRA_GEMINI_API_KEY to run vision analysis.",
  "advisory_only": true
}
```
