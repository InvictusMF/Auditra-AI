# Batch 2 Frontend & Cross-Service Integration Notes (`#9`, `#10`, `#11`)

- **Integrated Branch:** `fix/b2-final-evaluation-and-closure` (reconciles `#9`, `#10`, and `#11`)
- **Frontend Scope:** `apps/web/**` (Next.js App Router + same-origin proxy `/api/proxy/[...path]`)
- **Backend / Vision Contracts:** `contracts/batch-2/README.md`, `contracts/batch-2/VISION.md`, `contracts/batch-2/COMPATIBILITY.md`

---

## 1. Confirmed Live Cross-Service Contract Integration

All Batch 2 endpoints are now wired end-to-end across **Chromium -> Next.js (`/api/proxy`) -> FastAPI -> PostgreSQL 18 -> Standalone `auditra.worker` (`VisionAnalysisService`)**:

| Integration Area | Verified Behavior | Key Files |
|---|---|---|
| **Session Auth, Cookies & CSRF** | Login (`200`), `HttpOnly`/`SameSite=Lax` `auditra_session` + paired `auditra_csrf`, session-bound `X-CSRF-Token`, trusted `Origin` enforcement, 204 `POST /auth/logout` bodyless forwarding, single-use `/activate`, and `401`/`403` enforcement with zero secrets in `localStorage`/`sessionStorage`. | `apps/web/src/lib/proxy.ts`, `apps/web/src/lib/api.ts`, `backend/src/auditra/api/auth.py` |
| **Admin Outlets, Checklists & Audits** | Outlet creation with dealer assignment, multi-rule checklist draft/publish/clone (`v1.0.0` -> `v1.1.0`), private reference PNG upload & retrieval, immutable audit snapshot assignment with `IST (Asia/Kolkata)` deadlines, and read-only Admin audit oversight. | `apps/web/src/app/admin/**`, `backend/src/auditra/api/admin_*.py` |
| **Dealer Evidence, Quality Warnings & Replace** | Client + server JPEG/PNG validation up to `10 MiB` (`10,485,760` bytes), real `assess_image_quality` non-blocking warnings (`too_dark`, `blurry`, `low_resolution`, `too_bright`), 20-image cap enforcement, atomic replacement at 20/20 capacity via `replace_evidence_id`, draft save & reload restoration, and atomic `202` submission / retake resubmission. | `apps/web/src/app/dealer/audits/[auditId]/page.tsx`, `apps/web/src/lib/submission-draft.ts`, `backend/src/auditra/api/audits.py` |
| **Worker Analysis & Auditor Polling** | Real `auditra.worker` executes `VisionAnalysisService` (strictly advisory, `advisory_only: true`), emits normalized EXIF-oriented `bounding_regions`, suppresses fabricated absent-object boxes, and Auditor workspace polls continuously across `pending`/`processing` (`pollTick`) with silent workspace sync upon terminal arrival. | `apps/web/src/app/auditor/audits/[auditId]/page.tsx`, `apps/web/src/lib/review-state-b2.ts`, `backend/src/auditra/worker.py`, `backend/src/auditra/vision/service.py` |
| **Human Decisions, Retakes & RBAC** | `override_ai`, `confirm_ai`, `manual_decision`, N/A accept/reject, per-rule retake with future IST deadline preserving v1 history during v2 retake, completion gate requiring terminal decisions and zero open retakes, and dealer-visible outcomes only after `review_completed`. | `apps/web/src/components/auditor/AnnotatedEvidenceCanvas.tsx`, `backend/src/auditra/api/reviews.py` |

---

## 2. Final Integration Defects Identified & Resolved

1. **Corrupt PNG IDAT CRC in E2E Fixture (`apps/web/e2e/helpers/fixtures.ts`, `auth-and-admin.spec.ts`):**
   - Stub-only E2E used a static PNG base64 literal whose IDAT CRC failed Pillow `Image.verify()` (`400 INVALID_IMAGE`) on real FastAPI. Replaced with a Pillow-verified CRC-valid `2x2` PNG byte fixture across E2E helpers.
2. **20/20 Evidence Replacement Form Field (`apps/web/src/lib/api.ts`, `apps/web/src/app/dealer/audits/[auditId]/page.tsx`):**
   - `uploadDealerEvidenceB2` omitted the optional `replace_evidence_id` multipart field expected by FastAPI (`POST /api/v1/audits/{audit_id}/evidence`), which caused replacement at 20/20 capacity to hit `409 SUBMISSION_IMAGE_LIMIT_EXCEEDED`. Added `replaceEvidenceId` -> `replace_evidence_id` FormData forwarding with unit regression coverage (`tests/api-client.test.ts`) and live 20/20 replacement verification (`201 Created`).
3. **Auditor Finding Polling Early Stop (`apps/web/src/app/auditor/audits/[auditId]/page.tsx`, `apps/web/src/lib/review-state-b2.ts`):**
   - Polling previously relied on `pollCountRef` without a state dependency trigger, stopping after a single tick when `GET .../finding` remained `404` or `processing`. Replaced with state-tracked `pollTick` bounded by `MAX_POLL_CYCLES`, silent workspace refresh on terminal transitions, and `shouldContinueFindingPoll` unit tests (`tests/review-state-b2.test.ts`).

---

## 3. Hosting Readiness & Infrastructure Constraints

### Local Cross-Service & Read-Only Public Probes

- **Local Cross-Service Proxy (`http://127.0.0.1:3102` -> `http://127.0.0.1:8012`):** Verified full Chromium browser flow cleanly against PostgreSQL `18.6`, FastAPI `--no-dev`/production env, Next.js `next start`, and standalone `auditra.worker --once`, including an exact **`10,485,760`-byte (`10 MiB`)** PNG upload (`201`) + private download (`200`), `10,485,761`-byte boundary rejection (`413`), immediate `401` session revocation on account disable, FastAPI restart state persistence, `360`/`375`/`768`/`1366`/`1920` px responsiveness, and `204` logout.
- **Safe Read-Only Public Probes (Zero mutations):**
  - `GET https://auditra-ai-tawny.vercel.app/status` -> `200 OK` (frontend status page served cleanly).
  - `GET https://auditra-ai-api.onrender.com/health/live` & `/health/ready` -> Timed out (`45s` ceiling) at re-verification; `GET https://auditra-ai-tawny.vercel.app/api/proxy/health/live` -> `HTTP 504 Gateway Timeout`. Hosted API & worker changes await deployment from `main` after manual merge and environment setup.
- **Backend Configuration & Concurrency Hardening (`fix/b2-final-evaluation-and-closure`):**
  - Annotated `Settings.cors_origins` and `Settings.trusted_origins` with `NoDecode` (`backend/src/auditra/config.py`) so comma-separated environment strings in Render/worker deployments parse without pre-validator JSON decoding failures.
  - Added `.execution_options(populate_existing=True)` on `.with_for_update()` lock queries (`audits.py`, `reviews.py`, `admin_outlets.py`) to eliminate SQLAlchemy session identity-map staleness under concurrent submissions.

### Unresolved Hosting Limits & Affordable Production Options

1. **Vercel Serverless Payload Ceiling (~4.5 MiB vs. 10 MiB Spec):**
   - Vercel Next.js serverless routes enforce a ~4.5 MiB request body ceiling at the edge. Valid Batch 2 photographs between `4.5 MiB` and `10 MiB` routed through `/api/proxy/.../evidence` can be rejected with HTTP `413` on Vercel before reaching Next or Render, even though local Node (`next start`) + FastAPI accepts up to `10,485,760` bytes.
   - **Affordable Mitigation Options (No public storage & no lowering the 10 MiB limit):**
     - **Option A (Recommended for S3 deployments):** Add a Batch 3 authenticated short-lived presigned upload URL endpoint (`POST /api/v1/audits/{id}/evidence/upload-intent`) writing directly to private S3/R2/B2, followed by server-side validation/commit — keeping zero public read access.
     - **Option B (Low-cost container host):** Host the Next.js server (`next start`) on a small Render Web Service / Railway / Fly container alongside FastAPI so large multipart streams bypass Vercel's 4.5 MiB serverless function limit.
2. **Required Environment Variables & Independent Worker Process:**
   - **Vercel (`apps/web`):** `BACKEND_API_BASE_URL` (server-only, no `NEXT_PUBLIC_*` fallback for protected calls).
   - **Render / API (`backend/`):** `AUDITRA_DATABASE_URL`, `AUDITRA_SESSION_SECRET`, `AUDITRA_TRUSTED_ORIGINS` (exact Next origin, e.g. `https://auditra-ai-tawny.vercel.app`), `AUDITRA_COOKIE_SECURE=true`, `AUDITRA_ALLOW_DEV_HEADER_AUTH=false`, private S3 config (`AUDITRA_STORAGE_BACKEND=s3`, `AUDITRA_S3_*`), `AUDITRA_GEMINI_API_KEY`.
   - **Render Background Worker (`backend/`):** Separate always-on worker service (`python -m auditra.worker`) sharing the same PostgreSQL, S3 private storage, and Gemini env configuration (`AUDITRA_ANALYSIS_AUTO_DISPATCH=false` recommended when running a dedicated worker process), preceded by `uv run alembic upgrade head`.
