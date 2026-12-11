# Auditra AI

**Current milestone: Foundation**

Auditra AI is a visual compliance auditing platform for dealership and retail outlets. Today, multi-outlet retail chains rely on manual photo checks that miss framing problems and lose correction history; Auditra AI pairs structured photo capture with advisory vision checks and human auditor sign-off.

**Example (planned pilot target):** Voltra Electronics Retail assigns an audit for its Sector 17 flagship outlet (`aud_2026_12_voltra_s17`). A dealer uploads a photo for `rule_counter_unobstructed`; if the image crops out the customer approach path, the vision layer proposes `insufficient_evidence` so the auditor can request a retake instead of guessing.

## What Runs Today vs. Planned Capabilities

- **Runnable today (Foundation):**
  - FastAPI backend (`backend/`) serving `GET /health/live` (API process liveness) and `GET /health/ready` (bounded PostgreSQL connectivity check).
  - Alembic migration environment sharing FastAPI's effective database configuration.
  - Isolated typed Python vision contract (`backend/src/auditra/vision/contracts.py`) validated against Batch 1 JSON fixtures.
  - Next.js App Router web page (`apps/web/`) displaying live runtime **API connectivity** and **Database readiness**, with readable unavailable states when services are down.
  - Docker Compose (`compose.yaml`) for local PostgreSQL development (plus documented native PostgreSQL setup).
- **Upcoming Batch 1 (not implemented yet):**
  - First complete photo-to-finding flow using only the `rule_counter_unobstructed` rule (dealer upload, private evidence storage/serving, Gemini adapter, and auditor review screen). See [`contracts/batch-1/README.md`](contracts/batch-1/README.md).
- **Planned Pilot Workflow (future batches):**
  - Six pilot rules covering approved storefront signage, current campaign poster, TV display presence, visible price labels, unobstructed counter, and visible fixture condition.
  - Deterministic Python scoring, corrective task creation on confirmed failures, fresh proof resubmission, and dashboard/PDF audit history preservation.

## Windows Quick Start (PowerShell)

Start with this repository open at its root directory. Detailed native PostgreSQL instructions and troubleshooting live in [`docs/development.md`](docs/development.md).

### Prerequisites

- Node.js 20+ (with `npm.cmd`)
- Python 3.12+ and [`uv`](https://docs.astral.sh/uv/)
- Docker Desktop (for `docker compose`) or a local PostgreSQL installation

### 1. Create Local Environment Files Safely

**Terminal 1 — working directory: repository root**

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path backend\.env)) { Copy-Item .env.example backend\.env }
if (-not (Test-Path apps\web\.env.local)) { Copy-Item .env.example apps\web\.env.local }
```

### 2. Install Dependencies

**Terminal 1 — working directory: `backend/`**

```powershell
Set-Location backend
uv sync --dev
```

**Terminal 1 — working directory: `apps/web/`** (use `npm.cmd` in PowerShell if `npm.ps1` execution is disabled)

```powershell
Set-Location ..\apps\web
npm.cmd install
```

### 3. Start PostgreSQL and Run Migrations

**Terminal 1 — working directory: repository root**

```powershell
Set-Location ..\..
docker compose up -d
```

*(Using an existing native Windows PostgreSQL service instead of Docker? Update `backend\.env` per [`docs/development.md`](docs/development.md#option-b-existing-native-postgresql-on-windows) and skip `docker compose up -d`.)*

**Terminal 1 — working directory: `backend/`**

```powershell
Set-Location backend
uv run alembic upgrade head
```

### 4. Start the Backend API and Web App

Keep these running in separate terminals:

**Terminal 1 — Backend API (`backend/`)**

```powershell
uv run uvicorn auditra.main:app --reload --host 127.0.0.1 --port 8000
```

**Terminal 2 — Web App (`apps/web/`)**

```powershell
npm.cmd run dev
```

### 5. Local URLs and Expected Result

| Surface | URL | Expected Visible Result |
|---|---|---|
| Web App | `http://localhost:3000` | Displays **Auditra AI**, **Current milestone: Foundation**, **API connectivity: Reachable**, and **Database readiness: Ready** (or **Unavailable** when PostgreSQL/API is stopped) |
| API Liveness | `http://localhost:8000/health/live` | HTTP `200` JSON: `{"status":"live","service":"auditra-api","version":"0.1.0"}` |
| API Readiness | `http://localhost:8000/health/ready` | HTTP `200` JSON when PostgreSQL is reachable (`{"status":"ready","service":"auditra-api","database":"connected","detail":null}`), or HTTP `503` when unreachable |

## Verification Checklist

Run these checks from their stated working directories:

- **Backend tests & contract validation (`backend/`):**
  ```powershell
  uv run pytest -v
  ```
- **Frontend lint, typecheck, and offline-safe build (`apps/web/`):**
  ```powershell
  npm.cmd run lint; npm.cmd run typecheck; npm.cmd run build
  ```

## Directory Guide

- [`apps/web/`](apps/web/README.md) — Next.js App Router frontend and runtime API status UI.
- [`backend/`](backend/README.md) — FastAPI service, Alembic migrations, tests, and `auditra.vision` contract.
- [`contracts/batch-1/`](contracts/batch-1/README.md) — Planned Batch 1 API contract and canonical JSON examples.
- [`docs/architecture.md`](docs/architecture.md) — Component boundaries and planned Batch 1+ data flow.
- [`docs/development.md`](docs/development.md) — Detailed Windows setup, native PostgreSQL option, and troubleshooting.
- [`AGENTS.md`](AGENTS.md) — Shared rules for contributors and coding agents.
- [`.github/`](.github/ISSUE_TEMPLATE/implementation.yml) — Reusable implementation issue form and PR template.

## Batch 1 Team Ownership (Three Parallel Issues)

| Teammate | Ownership Area | Starting Location |
|---|---|---|
| **Faaiz** | Dealer and auditor web screens and frontend integration | [`apps/web/`](apps/web/README.md) |
| **Uchit** | Seeded audit, database persistence, private evidence API, and backend integration | [`backend/`](backend/README.md) |
| **Veer** | Image analysis, Gemini adapter, and evaluation examples | [`backend/src/auditra/vision/contracts.py`](backend/src/auditra/vision/contracts.py) |
