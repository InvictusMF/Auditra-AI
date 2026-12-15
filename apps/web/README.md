# Auditra AI Web App (`apps/web`)

Next.js 15 App Router + React 19 + TypeScript (strict) + Tailwind CSS v4 frontend for **Auditra AI** (Batch 2: Authentication, RBAC Workspaces, Checklists, Multi-View Dealer Submissions, Advisory AI Overlays, Retakes & Human Decisions).

## Routes Overview

| Route | Access | Purpose |
|---|---|---|
| `/` | Public / Redirect | Redirects authenticated users to `/admin`, `/dealer`, or `/auditor`; unauthenticated visitors go to `/login`. |
| `/status` | Public | Live `GET /health/live` & `GET /health/ready` diagnostics via same-origin proxy (works even when auth is offline). |
| `/login` | Public | Cookie-session sign-in (`POST /api/v1/auth/login`). Supports `?reason=expired`, `?activated=1`, `?next=...`, role highlights, and accessible inline validation. |
| `/activate` | Public | Token validation (`GET /api/v1/auth/activate/validate?token=...`) and account activation (`POST /api/v1/auth/activate`). |
| `/unauthorized` | Public | Safe landing page when an authenticated account attempts to access a forbidden role route. |
| `/settings/security` | Authenticated | Password change (`POST /api/v1/auth/change-password`) consuming rotated account & CSRF state. |
| `/admin` | `ADMIN` | Overview KPIs (`GET /api/v1/admin/overview`) and drilldowns. |
| `/admin/accounts` | `ADMIN` | Provision accounts, search/filter/paginate, inspect drawer, disable/enable, and one-time activation URL display/reissue. |
| `/admin/outlets` & `/admin/outlets/[outletId]` | `ADMIN` | Outlet management, dealer assignment, uppercase code normalization, archive confirmation, and outlet audit history. |
| `/admin/checklists` & `/admin/checklists/[checklistId]/versions/[version]` | `ADMIN` | Version management, rule builder (slug, criterion, view, weight, severity, N/A eligibility, private reference image upload/preview, ordering), publish confirmation, read-only immutable view, dealer preview, and cloning. |
| `/admin/audits` & `/admin/audits/[auditId]` | `ADMIN` | Filter/paginate audits, assign new audits (active outlet + published checklist + active auditor + future IST deadline), deadline extension, auditor reassignment, chronological history, and **read-only** oversight of submitted evidence & findings. |
| `/dealer` | `DEALER` | Mobile-first audit list (open retakes first, active assignments with IST deadlines and overdue flags, completion history). |
| `/dealer/audits/[auditId]` | `DEALER` | Evidence upload (camera capture & file picker, JPEG/PNG, 10,485,760 bytes max/image, 20 images max/submission), non-blocking quality warnings, N/A requests, explicit draft save/restore, idempotent submission (`202 Accepted`), retake targeting, and post-completion approved outcomes only (`review_completed`). |
| `/auditor` | `AUDITOR` | Assigned review queue (`submitted`, `in_review`, `resubmitted`, `retake_requested`, `review_completed`) with search, filter, and sort. |
| `/auditor/audits/[auditId]` | `AUDITOR` | Split review workspace: rule navigator, private evidence & reference comparison, toggleable normalized bounding-region overlays, strict stale-response isolation, Advisory AI proposal card, independent human decision controls (`confirm_ai`, `override_ai`, `manual_decision`, `accept_na`, `reject_na`, `request_retake`), retake timeline, and `complete-review`. |

## Same-Origin Proxy, Session Cookies & CSRF Flow

1. **Server-Only Proxy (`src/app/api/proxy/[...path]/route.ts` & `src/lib/proxy.ts`):**
   - Browser requests target same-origin `/api/proxy/...` (`credentials: "include"`, `cache: "no-store"`), eliminating direct browser-to-Render CORS cookies and stripping legacy `X-Auditra-User-Id` headers.
   - Allowed upstream routes: `/health/live`, `/health/ready`, and `/api/v1/{auth,admin,audits,evidence,reference-images}/...`. Path traversal (`..`), embedded hosts, non-allowlisted paths, and upstream `3xx` redirects (`502`) are rejected.
   - Only `auditra_session` and `auditra_csrf` cookies, real `Origin`, `X-CSRF-Token`, `Accept`, `Content-Type` (preserving multipart boundaries), and request cancellation `AbortSignal` are forwarded upstream.
   - Each `Set-Cookie` header from upstream is preserved separately; upstream `Domain=` is stripped so cookies stay host-only on the Next origin, and `Secure` is stripped only on plain local HTTP so `http://localhost:3000` / `http://127.0.0.1:3100` cookie round-trips succeed while HTTPS preserves `Secure`.
   - Binary private media (`/api/v1/evidence/{id}/file`, `/api/v1/reference-images/{id}/file`) streams with `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.
2. **In-Memory Auth (`src/lib/auth-context.tsx`):**
   - Session account metadata and `csrf_token` are kept strictly in React memory (never persisted in `localStorage`, `sessionStorage`, or `IndexedDB`).
   - Protected mutations (`POST`, `PUT`, `PATCH`, `DELETE` excluding public login/activate) send `X-CSRF-Token`. On a confirmed CSRF error, `api.ts` performs one single-flight `GET /api/v1/auth/me` refresh so the user can retry deliberately without blind mutation retries.
   - Protected `401` responses clear sensitive memory state and redirect to `/login?reason=expired&next=...`; role denials redirect to `/unauthorized`; explicit `Sign out` redirects to `/login`.

## Local Environment Setup (Windows PowerShell)

Working directory: `apps/web/`

1. Create `apps/web/.env.local` if missing (do not commit secrets or `.env.local`):
   ```powershell
   if (-not (Test-Path .env.local)) { Copy-Item ..\..\.env.example .env.local }
   ```
2. Configure server-only upstream target in `.env.local` (never exposed as `NEXT_PUBLIC_*`):
   - **Local backend API:** `BACKEND_API_BASE_URL=http://localhost:8000`
   - **Vercel hosted preview/production:** set server-only environment variable `BACKEND_API_BASE_URL=https://auditra-ai-api.onrender.com` in Vercel Project Settings.
3. **Backend coordination (`AUDITRA_TRUSTED_ORIGINS`):**
   - Coordinate with Uchit Bhirud (`backend/`) so `AUDITRA_TRUSTED_ORIGINS` on the backend allows:
     - Local Next origin (e.g., `http://localhost:3000` and `http://127.0.0.1:3000`)
     - Deployed Vercel origin (`https://auditra-ai-tawny.vercel.app`)
   - Note on **10 MiB multipart hosting boundary:** Batch 2 dealer uploads permit up to `10,485,760` bytes (`10 MiB`) per JPEG/PNG image. Serverless request body limits on hosted Next runtimes (for example, Vercel serverless payload limits around 4.5 MiB on standard Node functions) can reject valid 4.5–10 MiB multipart uploads before reaching the route handler. Verify the hosted target in a permitted staging/live environment; if Vercel rejects >4.5 MiB requests at the edge, move large binary uploads/downloads to short-lived backend-signed/presigned private endpoints or a custom streaming proxy without lowering the 10 MiB product limit or exposing public URLs.

## Verification & Test Commands (from `apps/web/`)

Use `npm.cmd` in Windows PowerShell when script execution policy blocks `npm.ps1`. Run production builds separately from any running `next dev` / `next start` process that shares `.next`.

| Task | Command | Purpose |
|---|---|---|
| Install dependencies | `npm.cmd install` | Installs packages from `package-lock.json` |
| Start dev server (`http://localhost:3000`) | `npm.cmd run dev` | Local development server |
| Run unit & contract tests | `npm.cmd test` | Compiles `tests/*.ts` via `tsconfig.test.json` and runs Node tests |
| Run ESLint | `npm.cmd run lint` | Strict Next.js + TypeScript ESLint checks |
| Run TypeScript check | `npm.cmd run typecheck` | `tsc --noEmit` strict type check |
| Build production bundle | `npm.cmd run build` | Verifies Next.js App Router SSR/client build |
| Run isolated Playwright E2E | `npm.cmd run test:e2e` | Starts local test stub (`tests/stub-upstream.mjs`) + `next start` (`127.0.0.1:3100`) and runs Chromium + axe-core scenarios |

## Isolated Browser Testing vs Live Integration

- **Isolated E2E Suite (`npm.cmd run test:e2e`):** `playwright.config.ts` launches both a synthetic stateful upstream HTTP stub (`tests/stub-upstream.mjs` on `127.0.0.1:8199`) and the built Next server (`next start` on `127.0.0.1:3100` with `BACKEND_API_BASE_URL=http://127.0.0.1:8199`). The browser exercises the real Next proxy route, `Set-Cookie`, CSRF validation, binary private streaming, and `axe-core` WCAG 2.1 AA checks across `360`, `375`, `768`, `1366`, and `1920` px viewports. No mock mode or stub code is ever bundled into production `src/`.
- **Live Integration Testing:** Once backend PR (`#10`) and Vision PR (`#11`) are running locally (`http://localhost:8000` with PostgreSQL migrated/seeded and `AUDITRA_TRUSTED_ORIGINS` configured), start Next (`npm.cmd run dev` or `npm.cmd run build; npm.cmd run start`) with `BACKEND_API_BASE_URL=http://localhost:8000`. Use `/status` to confirm FastAPI liveness/readiness before signing in with local test accounts.

## Troubleshooting

- **`401 SESSION_EXPIRED` after login on localhost:** Confirm the browser origin (`localhost` vs `127.0.0.1`) matches `Origin` allowed in backend `AUDITRA_TRUSTED_ORIGINS`, and verify the proxy strips `Domain=` and non-HTTPS `Secure` flags on local HTTP responses.
- **Playwright `EADDRINUSE` or stale `.next`:** Stop any stray `next start` / `next dev` process and run `npm.cmd run build` before `npm.cmd run test:e2e`.
- **Upgrading Batch 1 Evidence Viewing:** Existing Batch 1 `image/webp` evidence records remain readable (`isSupportedDisplayMediaType`), while new Batch 2 dealer uploads enforce `image/jpeg` / `image/png` only.

## Additional Documentation

- Provisional & confirmed Batch 2 contract matrix, open teammate questions, and verification report: [`docs/batch-2-integration.md`](docs/batch-2-integration.md).
- Historical Batch 1 baseline report: [`docs/batch-1-ui-verification.md`](docs/batch-1-ui-verification.md).
