# Development Guide (Windows & Local PostgreSQL)

This guide covers detailed local setup, native PostgreSQL usage, safe service lifecycle management, and troubleshooting. For the short happy-path start, see [README.md](../README.md).

## Prerequisites

- **Node.js 20+** (verified with Node v24.17.0 and npm 11.13.0)
- **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)** (verified with uv 0.13.14 and CPython 3.12.16)
- **PostgreSQL**: either Docker Desktop (`docker compose`) **or** a native local PostgreSQL installation (e.g., PostgreSQL 16/18 on Windows).

> **PowerShell script policy note:** If Windows PowerShell blocks `npm` with `npm.ps1 cannot be loaded because running scripts is disabled`, invoke `npm.cmd` (for example `npm.cmd install`, `npm.cmd run build`) or run commands from Command Prompt.

## Environment Files and Precedence

Environment files are intentionally separated by runtime process (see [`.env.example`](../.env.example)):

| File | Read by | Required variables |
|---|---|---|
| `.env` (repository root) | Docker Compose (`compose.yaml`) | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` |
| `backend/.env` | FastAPI (`auditra.config`) and Alembic (`migrations/env.py`) | `AUDITRA_DATABASE_URL`, `AUDITRA_CORS_ORIGINS`, `AUDITRA_GEMINI_API_KEY` (optional for offline startup), `AUDITRA_GEMINI_MODEL`, timeouts |
| `apps/web/.env.local` | Next.js (`apps/web`) | `NEXT_PUBLIC_API_BASE_URL` |

Process environment variables always override `.env` values. Do not commit `.env` or `.env.local`. No Gemini API key is required to start the backend, upload evidence, or run offline tests (`provider_unavailable` is persisted cleanly when missing). Integration tests targeting PostgreSQL use `AUDITRA_TEST_DATABASE_URL` (or default to `auditra_test` derived from `AUDITRA_DATABASE_URL`), never `auditra_dev`.

## Option A: PostgreSQL via Docker Compose

`compose.yaml` defines service `postgres` exposed on host port `5432` (overridable via `POSTGRES_PORT`) backed by persistent named volume `auditra_pgdata`.

From the repository root:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d
docker compose ps
```

### Stopping and Restarting Without Deleting Data

- **Stop PostgreSQL while preserving `auditra_pgdata`:**
  ```powershell
  docker compose stop
  ```
- **Start it again later:**
  ```powershell
  docker compose start
  ```
- **Remove containers while keeping the named volume:**
  ```powershell
  docker compose down
  ```
  Never pass `-v` (`docker compose down -v`) unless you explicitly want to wipe local development database storage.

## Option B: Existing Native PostgreSQL on Windows

If PostgreSQL is already installed as a Windows service on port `5432`, do **not** run Docker Compose on the same port (or set `POSTGRES_PORT=5433` in root `.env` and update `backend/.env` to match).

1. Create an isolated development role and databases (`auditra_dev` and `auditra_test`) using `psql` or pgAdmin (replace `<password>` with a strong local development password):
   ```sql
   CREATE ROLE auditra WITH LOGIN CREATEDB PASSWORD '<password>';
   CREATE DATABASE auditra_dev OWNER auditra;
   CREATE DATABASE auditra_test OWNER auditra;
   ```
2. Set `AUDITRA_DATABASE_URL` (and optionally `AUDITRA_TEST_DATABASE_URL`) in `backend/.env` to match your native PostgreSQL credentials, host, and port:
   ```ini
   AUDITRA_DATABASE_URL=postgresql+psycopg://auditra:<password>@localhost:5432/auditra_dev
   AUDITRA_TEST_DATABASE_URL=postgresql+psycopg://auditra:<password>@localhost:5432/auditra_test
   ```
3. Run migrations, seed canonical Batch 1 + Batch 2 demo data, and optionally bootstrap an active `ADMIN` account from `backend/`:
   ```powershell
   uv run alembic upgrade head
   uv run python -m auditra.seed
   uv run python -m auditra.bootstrap_admin --email admin@voltra.example --full-name "Admin User"
   ```
4. Start the Batch 2 API server and standalone PostgreSQL analysis worker (in separate terminals from `backend/`):
   ```powershell
   uv run uvicorn auditra.main:app --reload
   uv run python -m auditra.worker
   ```
   Use `--once` (`uv run python -m auditra.worker --once`) to drain eligible jobs cleanly in automation or CI.

## Batch 2 Configuration Notes (Auth, Storage, Worker)

- **Session Auth & CSRF:** Batch 2 uses PostgreSQL-backed `auditra_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`) and session-bound HMAC-SHA256 `auditra_csrf` cookies (`X-CSRF-Token`) plus strict `AUDITRA_TRUSTED_ORIGINS` validation on state-changing requests.
- **Development Header Auth:** Legacy `X-Auditra-User-Id` fails closed by default (`AUDITRA_ALLOW_DEV_HEADER_AUTH=false`) and is never permitted in `production` or `staging`, nor when combined with an active session cookie.
- **Private Storage Backends:** `AUDITRA_STORAGE_BACKEND=local` (atomic temp-file + `fsync` writes under `AUDITRA_EVIDENCE_STORAGE_DIR`) or `s3` (private `boto3` S3-compatible object storage configured with `AUDITRA_S3_BUCKET`, `AUDITRA_S3_REGION`, optional `AUDITRA_S3_ENDPOINT_URL`, and `SHA-256` verification; never public URLs). Separate hosted API and worker services must share the same PostgreSQL database and private S3-compatible bucket rather than ephemeral local disks.
- **Standalone Worker & Vision Boundary:** `auditra.worker` polls `analysis_jobs` with PostgreSQL `FOR UPDATE SKIP LOCKED`, 3-attempt bounded retries (`timeout`, `network_error`, `rate_limited`, `service_unavailable`), and stale `claim_token` fencing. Until Issue `#11` (`VisionAnalysisService`) is integrated, `worker.py` defaults fail-closed to `UnavailableVisionJobAnalyzer` (`provider_unavailable`), keeping manual auditor review available.
- **Production Packaging & Render Checklist:** Both `backend` API (`uv run --no-sync uvicorn auditra.main:app --host 0.0.0.0 --port "$PORT"`) and worker (`uv run --no-sync python -m auditra.worker`) install identically via `uv sync --locked --no-dev --python 3.12`. See [`backend/README.md`](../backend/README.md) for the complete Render deployment and PostgreSQL backup/rollback checklist.
- **Hosted Upload Size Limitation (Vercel Proxy):** Local integration verified valid multipart PNG uploads up to `9,604,880` bytes (~9.16 MiB) through Next.js `/api/proxy`; hosted Vercel Serverless Functions may enforce a `~4.5 MiB` request body ceiling and must be verified on staging before release.

## Restoring Connectivity & Common Failure Symptoms

| Symptom | Likely Cause | Fix |
|---|---|---|
| Web page shows **API connectivity: Unavailable** | FastAPI server is not running or `NEXT_PUBLIC_API_BASE_URL` points to the wrong port | Start FastAPI from `backend/` (`uv run uvicorn auditra.main:app --reload`) and verify `apps/web/.env.local` has `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` |
| Web page shows **API connectivity: Reachable** and **Database readiness: Unavailable (HTTP 503)** | PostgreSQL is stopped or `AUDITRA_DATABASE_URL` in `backend/.env` does not match the running PostgreSQL instance | Start PostgreSQL (`docker compose start` or Windows Services -> `postgresql-x64-*`), verify `AUDITRA_DATABASE_URL`, and click **Recheck status** |
| `docker compose up -d` fails with port `5432` already allocated | A native PostgreSQL Windows service is already listening on port `5432` | Either use Option B (native PostgreSQL) or set `POSTGRES_PORT=5433` in `.env` and port `5433` in `backend/.env` |
| `npm run ...` fails with `PSSecurityException` in Windows PowerShell | PowerShell execution policy blocks `npm.ps1` | Use `npm.cmd` instead of `npm` (for example `npm.cmd run dev`) |
| `uv run alembic upgrade head` fails with `password authentication failed` | Existing volume or native PostgreSQL has different credentials than `backend/.env` | Align `AUDITRA_DATABASE_URL` in `backend/.env` with the active PostgreSQL user and password |
| Hosted UI shows `API connectivity: Unavailable` after inactivity | Render free-tier service is cold-starting (>4s) or `AUDITRA_CORS_ORIGINS` is missing the Vercel origin | `ApiStatusPanel` performs one bounded wake-up retry for remote URLs; ensure `AUDITRA_CORS_ORIGINS` on Render includes your Vercel origin and click **Recheck status** once booted |
| Gemini analysis persists `provider_unavailable` | `AUDITRA_GEMINI_API_KEY` is unset, or the configured Gemini model (`gemini-4-hydrogen`) hit high-demand `503`/timeout | Configure `AUDITRA_GEMINI_API_KEY` in `backend/.env` or switch `AUDITRA_GEMINI_MODEL` (e.g. `gemini-3.5-flash-lite`) when `gemini-4-hydrogen` is under load |
| Local `/api/v1/*` requests return `401` | `AUDITRA_ENVIRONMENT` is not `development` or `X-Auditra-User-Id` header is missing | Ensure `AUDITRA_ENVIRONMENT=development` locally; the Batch 1 UI sends `usr_dealer_s17` (`/dealer`) and `usr_auditor_01` (`/auditor`) automatically |
| Render startup fails with `ModuleNotFoundError: No module named 'httpx'` | Outdated commit where `httpx` was listed only under `[dependency-groups] dev` | Deploy from `fix/batch-1-stabilization` (or merged `main`) where `httpx`, `httpx2`, and `starlette` are in `[project] dependencies` and `uv.lock` is regenerated, and build with `uv sync --locked --no-dev --python 3.12` |
