# Auditra AI Architecture

## Current Scope (Batch 1 — First Photo-to-Finding Audit)

Batch 1 implements the end-to-end photo-to-finding workflow for `rule_counter_unobstructed` while maintaining strict boundaries across the web UI, deterministic Python API/database layer, and isolated Vision AI module:

```text
+-----------------------+       HTTP (JSON + Blob)   +------------------------------+
|  apps/web             |  /health/live, /ready      |  backend/                    |
|  Next.js App Router   | -------------------------> |  FastAPI (auditra)           |
|  /, /status           |  /api/v1/audits/...        |  AuthZ, Validation, Storage  |
|  /dealer, /auditor    |  /api/v1/evidence/...      |  AnalysisDispatcher (workers)|
+-----------------------+                            +--------------+---------------+
                                                                    |
                                    +-------------------------------+-------------------------------+
                                    |                               |                               |
                                    v                               v                               v
                        +-----------------------+      +-------------------------+     +-------------------------+
                        | PostgreSQL (auditra)  |      | Private File Storage    |     | auditra.vision          |
                        | 8 Batch 1 tables      |      | backend/storage/evidence|     | GeminiVisionAnalyzer    |
                        | SKIP LOCKED & leases  |      | (never public static)   |     | google-genai SDK        |
                        +-----------------------+      +-------------------------+     +-------------------------+

Isolated vision contract (zero FastAPI, DB, or AI SDK imports):
  backend/src/auditra/vision/contracts.py  <-- validated against -->  contracts/batch-1/examples/
```

### Component Boundaries

1. **Web App (`apps/web/`)**
   - Next.js App Router + TypeScript + Tailwind CSS v4.
   - `src/app/page.tsx` and `src/app/status/page.tsx` render static page shells and `ApiStatusPanel` for client-side health checks (`4000 ms` local timeout; `6000 ms` initial + single `35000 ms` bounded wake-up retry on remote URLs).
   - `src/app/dealer/page.tsx` (`DealerSubmissionClient`) loads assigned audit `aud_2026_12_voltra_s17`, validates/previews JPEG/PNG/WebP images, uploads binary `file` via `multipart/form-data`, and preserves files on failure.
   - `src/app/auditor/page.tsx` (`AuditorReviewClient` + `useAuditReview`) initializes from backend `latest_evidence_id`, fetches private evidence blobs into lifecycle-managed object URLs, displays all five `ProcessingStatus` states and four `ProposedOutcome` values as advisory AI output, and discards out-of-order stale responses.
   - `src/lib/api.ts` sends `X-Auditra-User-Id` (`usr_dealer_s17` / `usr_auditor_01`) for local development mode.

2. **Backend API, Persistence, and Storage (`backend/`)**
   - Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2, Alembic, Pillow, and `psycopg[binary]`.
   - `auditra.config.Settings` loads from process environment (`AUDITRA_` prefix) and `backend/.env`, normalizing `postgres://` / `postgresql://` URLs to `postgresql+psycopg://` and supporting JSON or comma-separated `AUDITRA_CORS_ORIGINS`.
   - `auditra.api.health`: `GET /health/live` and `GET /health/ready` (bounded `SELECT 1`).
   - `auditra.api.audits` & `auditra.api.evidence`: `GET /api/v1/audits/{audit_id}`, `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence`, `GET /api/v1/evidence/{evidence_id}/file`, and `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding`.
   - `auditra.services.authorization`: Enforces `X-Auditra-User-Id` strictly on local requests when `AUDITRA_ENVIRONMENT=development` (failing closed outside development) and resolves outlet/audit membership in PostgreSQL.
   - `auditra.services.storage` & `image_validation`: Streaming upload body limits (`UploadBodyLimitMiddleware`), Pillow verification (`verify()` + `load()`), SHA-256 hashing, and atomic private disk writes under `backend/storage/evidence`.
   - `auditra.services.analysis`: `AnalysisDispatcher` claims `pending` or expired-lease `processing` rows via PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` with `claim_token` fencing and updates only the specific `analysis_findings` row without mutating `latest_evidence_id`.

3. **Vision Analysis (`backend/src/auditra/vision/`)**
   - `contracts.py`: Defines `AnalysisRequest`, `ProposedFinding`, `ProcessingStatus`, `ProposedOutcome`, and `VisionAnalyzer` with zero FastAPI, SQLAlchemy, storage, or AI SDK imports.
   - `gemini.py`: Implements `GeminiVisionAnalyzer` using `google-genai` Interactions API (`client.interactions.create`), enforces `advisory_only=True` and 500-char observation limits, and classifies `_interactions_errors`, network/timeout, and malformed payloads cleanly into `provider_unavailable` vs `failed`.
   - `cli.py` & `evaluate.py`: Standalone single-image CLI and four-photo batch evaluation runner.

## Planned Roadmap (Batches 2 & 3)

- **Batch 2 (Planned):** Authentication, role permissions, six-rule auditing, audit assignments, human review decisions, and deterministic baseline Python scoring.
- **Batch 3 (Planned):** Corrective action automation, evidence re-verification, analytics, PDF reporting, and release verification.
