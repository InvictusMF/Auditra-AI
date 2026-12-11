# Auditra AI Web App

Next.js App Router + TypeScript frontend for Auditra AI.

## Current Milestone: Foundation

Today the app renders a single status page ([`src/app/page.tsx`](src/app/page.tsx)) that confirms whether the browser can reach the FastAPI backend and whether the backend can reach PostgreSQL:

- **Entry point:** [`src/app/page.tsx`](src/app/page.tsx) (Server Component shell) + [`src/components/ApiStatusPanel.tsx`](src/components/ApiStatusPanel.tsx) (Client Component performing runtime health checks).
- **API client:** [`src/lib/api.ts`](src/lib/api.ts) exports `getApiBaseUrl()`, `fetchApiLiveness()`, and `fetchApiReadiness()`.
- **Runtime behavior:** Requests run in the browser on mount and on **Recheck status** click using `cache: "no-store"` and a bounded `4000 ms` `AbortController` timeout. Production builds (`npm.cmd run build`) succeed with the API offline because no health check runs during static rendering.
- **Status labels and offline state:**
  - **API connectivity** (`GET /health/live`) reports whether FastAPI is reachable. When the API is offline, it shows a readable unavailable state with the target base URL and startup command.
  - **Database readiness** (`GET /health/ready`) reports PostgreSQL readiness (`200` Ready vs. `503` Unavailable).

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
| Run ESLint | `npm.cmd run lint` |
| Run TypeScript check | `npm.cmd run typecheck` |
| Build production bundle | `npm.cmd run build` |
| Serve production build | `npm.cmd run start` |

## Batch 1 Frontend Handoff (Faaiz)

Batch 1 dealer upload and auditor review screens will live under `apps/web/src/app/` and extend `src/lib/api.ts` to call the planned `/api/v1/...` endpoints defined in [`../../contracts/batch-1/README.md`](../../contracts/batch-1/README.md). Use the JSON payloads in [`../../contracts/batch-1/examples/`](../../contracts/batch-1/examples/) as development references only—do not import fixtures into production request paths.
