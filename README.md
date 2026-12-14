# Auditra AI

**Current milestone: Batch 1 — First photo-to-finding audit**

Auditra AI is a visual compliance auditing platform for dealership and retail outlets. Multi-outlet retail chains rely on manual photo checks that miss framing problems and lose correction history; Auditra AI pairs structured photo capture with advisory vision checks and human auditor sign-off.

**Batch 1 pilot flow:** Voltra Electronics Retail assigns an audit for its Sector 17 flagship outlet (`aud_2026_12_voltra_s17`). A dealer uploads a photo for `rule_counter_unobstructed`; Gemini Vision AI analyzes the frame asynchronously (`completed`, `provider_unavailable`, or `failed`), and an auditor retrieves the private photo and advisory finding independently. If the image crops out the customer approach path, the vision layer proposes `insufficient_evidence` so the auditor can request a retake instead of guessing.

## What Runs Today vs. Planned Roadmap

- **Implemented today (Batch 1):**
  - FastAPI backend (`backend/`) serving `GET /health/live`, `GET /health/ready`, and all four Batch 1 endpoints (`GET /api/v1/audits/{audit_id}`, `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence`, `GET /api/v1/evidence/{evidence_id}/file`, `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding`).
  - PostgreSQL SQLAlchemy 2 schema (`companies`, `outlets`, `checklists`, `checklist_rules`, `audits`, `audit_rules`, `evidence`, `analysis_findings`), Alembic migrations (`20261214_0001` and `20261214_0002`), and idempotent canonical seed (`python -m auditra.seed`).
  - Private filesystem evidence storage (`backend/storage/evidence`), Pillow image validation, and development-only `X-Auditra-User-Id` access boundaries (`usr_dealer_s17` / `usr_auditor_01`).
  - Gemini Vision AI adapter (`auditra.vision.gemini.GeminiVisionAnalyzer`) using the `google-genai` Interactions API, background worker dispatcher (`AnalysisDispatcher`), CLI runner (`python -m auditra.vision.cli`), and four-photo batch evaluator (`python -m auditra.vision.evaluate`).
  - Next.js App Router web app (`apps/web/`) with Dealer Submission (`/dealer`), Auditor Review (`/auditor`), and System Status (`/`, `/status`).

### Three-Batch Project Roadmap

- **Batch 1 (Current):** First photo-to-finding audit (`rule_counter_unobstructed` end-to-end flow).
- **Batch 2 (Planned):** Authentication, role permissions, six-rule auditing, audit assignments, review, and baseline scoring.
- **Batch 3 (Planned):** Corrective action automation, re-verification, analytics, reporting, and release verification.

## Windows Quick Start (PowerShell)

Start with this repository open at its root directory. Detailed native PostgreSQL instructions, Gemini configuration, and troubleshooting live in [`docs/development.md`](docs/development.md).

### Prerequisites

- Node.js 20+ (with `npm.cmd`)
- Python 3.12+ and [`uv`](https://docs.astral.sh/uv/) (invoke `python -m uv` if `uv` is not directly on `PATH`)
- Local PostgreSQL 16/18 installation (or Docker Desktop for `compose.yaml`)

### 1. Create Local Environment Files Safely

**Terminal 1 — working directory: repository root**

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
if (-not (Test-Path apps\web\.env.local)) { Copy-Item .env.example apps\web\.env.local }
```

Update `backend\.env` with your PostgreSQL credentials (`AUDITRA_DATABASE_URL`, and optionally `AUDITRA_GEMINI_API_KEY` for live vision inference).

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

### 3. Start PostgreSQL, Run Migrations, and Seed Data

Ensure local PostgreSQL is running (native Windows service or `docker compose up -d` from repository root — see [`docs/development.md`](docs/development.md#option-b-existing-native-postgresql-on-windows)).

**Terminal 1 — working directory: `backend/`**

```powershell
Set-Location backend
uv run alembic upgrade head
uv run python -m auditra.seed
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
| Status Home | `http://localhost:3000/` | Displays **Batch 1 Pilot · rule_counter_unobstructed**, navigation cards, **API connectivity: Reachable**, and **Database readiness: Ready** |
| Dealer Submission | `http://localhost:3000/dealer` | Loads `aud_2026_12_voltra_s17`, validates & previews JPEG/PNG/WebP counter photos, and submits evidence (`201 Created`) |
| Auditor Review | `http://localhost:3000/auditor` | Independently retrieves private evidence image and advisory AI finding (`pending` / `processing` / `completed` / `provider_unavailable` / `failed`) |
| System Status | `http://localhost:3000/status` | Dedicated runtime API connectivity & PostgreSQL readiness view |
| API Liveness | `http://localhost:8000/health/live` | HTTP `200` JSON: `{"status":"live","service":"auditra-api","version":"0.1.0"}` |
| API Readiness | `http://localhost:8000/health/ready` | HTTP `200` JSON when PostgreSQL is reachable (`{"status":"ready","service":"auditra-api","database":"connected","detail":null}`), or HTTP `503` when unreachable |

## Verification Checklist

Run these checks from their stated working directories:

- **Backend unit & PostgreSQL integration tests (`backend/`):**
  ```powershell
  uv run pytest -v
  ```
- **Frontend tests, lint, typecheck, and build (`apps/web/`):**
  ```powershell
  npm.cmd test; npm.cmd run lint; npm.cmd run typecheck; npm.cmd run build
  ```

## Directory Guide

- [`apps/web/`](apps/web/README.md) — Next.js App Router frontend, Dealer Submission, Auditor Review, and runtime status UI.
- [`backend/`](backend/README.md) — FastAPI service, Alembic migrations, seeding, private evidence storage, tests, and `auditra.vision`.
- [`contracts/batch-1/`](contracts/batch-1/README.md) — Batch 1 API contract and canonical JSON fixtures.
- [`docs/architecture.md`](docs/architecture.md) — Component boundaries and Batch 1 photo-to-finding data flow.
- [`docs/development.md`](docs/development.md) — Detailed Windows setup, native PostgreSQL setup, Gemini config, and troubleshooting.
- [`AGENTS.md`](AGENTS.md) — Shared rules for contributors and coding agents.
- [`.github/`](.github/ISSUE_TEMPLATE/implementation.yml) — Reusable implementation issue form and PR template.

## Batch 1 Team Ownership (Three Parallel Issues)

| Teammate | Ownership Area | Starting Location |
|---|---|---|
| **Faaiz** | Dealer and auditor web screens and frontend integration | [`apps/web/`](apps/web/README.md) |
| **Uchit** | Seeded audit, database persistence, private evidence API, and backend integration | [`backend/`](backend/README.md) |
| **Veer** | Image analysis, Gemini adapter, and evaluation examples | [`backend/src/auditra/vision/contracts.py`](backend/src/auditra/vision/contracts.py) |
