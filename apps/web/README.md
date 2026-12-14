# Auditra AI Web App

Next.js App Router + TypeScript frontend for Auditra AI.

## Current Milestone: Batch 1 — First photo-to-finding audit

The web application provides the Batch 1 dealer submission, auditor review, and runtime system status views:

- **Status & Entry (`/` and `/status`):** [`src/app/page.tsx`](src/app/page.tsx) and [`src/app/status/page.tsx`](src/app/status/page.tsx) render navigation cards and [`src/components/ApiStatusPanel.tsx`](src/components/ApiStatusPanel.tsx) for live `GET /health/live` and `GET /health/ready` checks (including a single bounded wake-up retry for cold-starting remote deployments).
- **Dealer Submission (`/dealer`):** [`src/app/dealer/page.tsx`](src/app/dealer/page.tsx) and [`src/components/DealerSubmissionClient.tsx`](src/components/DealerSubmissionClient.tsx) load `aud_2026_12_voltra_s17`, validate and preview JPEG/PNG/WebP photographs, submit `multipart/form-data` (`file`) to `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence`, prevent double submission, and preserve selected files on failure for manual retry.
- **Auditor Review (`/auditor`):** [`src/app/auditor/page.tsx`](src/app/auditor/page.tsx) and [`src/components/AuditorReviewClient.tsx`](src/components/AuditorReviewClient.tsx) initialize independently from backend `latest_evidence_id`, fetch private evidence blobs via `GET /api/v1/evidence/{evidence_id}/file`, render all five `ProcessingStatus` and four `ProposedOutcome` states as advisory AI results (`advisory_only: true`), and prevent stale out-of-order responses from overwriting newer evidence.
- **API client:** [`src/lib/api.ts`](src/lib/api.ts) attaches the development identity header (`X-Auditra-User-Id: usr_dealer_s17` for dealer calls; `usr_auditor_01` for auditor calls) required by the local development backend (`AUDITRA_ENVIRONMENT=development`). Production builds (`npm.cmd run build`) succeed with the API offline because checks run client-side.

## Configuration

Create `apps/web/.env.local` safely without overwriting an existing file (working directory `apps/web/`):

```powershell
if (-not (Test-Path .env.local)) { Copy-Item ..\..\.env.example .env.local }
```

The web app reads `NEXT_PUBLIC_API_BASE_URL` (defaults to `http://localhost:8000`).

## Commands (from `apps/web/`)

In Windows PowerShell, use `npm.cmd` if execution policy blocks `npm.ps1`.

| Task | Command |
|---|---|
| Install dependencies | `npm.cmd install` |
| Start dev server (`http://localhost:3000`) | `npm.cmd run dev` |
| Run unit & race-condition tests | `npm.cmd test` |
| Run ESLint | `npm.cmd run lint` |
| Run TypeScript check | `npm.cmd run typecheck` |
| Build production bundle | `npm.cmd run build` |
| Serve production build | `npm.cmd run start` |

## Contract and Documentation References

- Batch 1 API contract: [`../../contracts/batch-1/README.md`](../../contracts/batch-1/README.md) (fixtures in `contracts/batch-1/examples/` are for tests only, never live production paths).
- UI verification guide: [`docs/batch-1-ui-verification.md`](docs/batch-1-ui-verification.md).
