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
| `backend/.env` | FastAPI (`auditra.config`) and Alembic (`migrations/env.py`) | `AUDITRA_DATABASE_URL`, `AUDITRA_CORS_ORIGINS`, timeouts |
| `apps/web/.env.local` | Next.js (`apps/web`) | `NEXT_PUBLIC_API_BASE_URL` |

Process environment variables always override `.env` values. Do not commit `.env` or `.env.local`. No Gemini API key is required for the foundation build.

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

1. Create an isolated development role and database using `psql` (replace `<password>` with a local development password):
   ```sql
   CREATE USER auditra WITH PASSWORD 'auditra_dev_password';
   CREATE DATABASE auditra_dev OWNER auditra;
   ```
2. Set `AUDITRA_DATABASE_URL` in `backend/.env` to match your native PostgreSQL credentials, host, and port:
   ```ini
   AUDITRA_DATABASE_URL=postgresql+psycopg://auditra:auditra_dev_password@localhost:5432/auditra_dev
   ```
3. Run migrations from `backend/`:
   ```powershell
   uv run alembic upgrade head
   ```

## Restoring Connectivity & Common Failure Symptoms

| Symptom | Likely Cause | Fix |
|---|---|---|
| Web page shows **API connectivity: Unavailable** | FastAPI server is not running or `NEXT_PUBLIC_API_BASE_URL` points to the wrong port | Start FastAPI from `backend/` (`uv run uvicorn auditra.main:app --reload`) and verify `apps/web/.env.local` has `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` |
| Web page shows **API connectivity: Reachable** and **Database readiness: Unavailable (HTTP 503)** | PostgreSQL is stopped or `AUDITRA_DATABASE_URL` in `backend/.env` does not match the running PostgreSQL instance | Start PostgreSQL (`docker compose start` or Windows Services -> `postgresql-x64-*`), verify `AUDITRA_DATABASE_URL`, and click **Recheck status** |
| `docker compose up -d` fails with port `5432` already allocated | A native PostgreSQL Windows service is already listening on port `5432` | Either use Option B (native PostgreSQL) or set `POSTGRES_PORT=5433` in `.env` and port `5433` in `backend/.env` |
| `npm run ...` fails with `PSSecurityException` in Windows PowerShell | PowerShell execution policy blocks `npm.ps1` | Use `npm.cmd` instead of `npm` (for example `npm.cmd run dev`) |
| `uv run alembic upgrade head` fails with `password authentication failed` | Existing volume or native PostgreSQL has different credentials than `backend/.env` | Align `AUDITRA_DATABASE_URL` in `backend/.env` with the active PostgreSQL user and password |
