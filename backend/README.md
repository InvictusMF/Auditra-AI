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

No Gemini API key is needed to start the backend or run tests in the foundation milestone.

## Starting the API Server

```powershell
uv run uvicorn auditra.main:app --reload --host 127.0.0.1 --port 8000
```

## Implemented Health Endpoints

Only liveness and readiness routes exist in the foundation build. For planned Batch 1 business routes, see [`../contracts/batch-1/README.md`](../contracts/batch-1/README.md).

| Method & Path | Purpose | Status Codes | Example Response |
|---|---|---|---|
| `GET /health/live` | Confirms the API process is running (independent of PostgreSQL) | `200 OK` | `{"status":"live","service":"auditra-api","version":"0.1.0"}` |
| `GET /health/ready` | Runs a bounded `SELECT 1` connectivity check against PostgreSQL | `200 OK` (healthy) / `503 Service Unavailable` (DB unreachable) | `200`: `{"status":"ready","service":"auditra-api","database":"connected","detail":null}`<br>`503`: `{"status":"unavailable","service":"auditra-api","database":"unavailable","detail":"Database connectivity check failed."}` |

## Database Migrations (Alembic)

Alembic ([`alembic.ini`](alembic.ini) and [`migrations/env.py`](migrations/env.py)) uses `get_settings().database_url` and `auditra.db.Base.metadata` so migrations share the exact database configuration as FastAPI.

With PostgreSQL running and `backend/.env` configured:

```powershell
uv run alembic upgrade head
```

Foundation leaves audit tables, evidence storage, and seed data to Batch 1.

## Running Tests and Vision Contract Checks

Run all backend tests (requires no running PostgreSQL or Gemini key):

```powershell
uv run pytest -v
```

The vision contract in [`src/auditra/vision/contracts.py`](src/auditra/vision/contracts.py) can also be imported directly without initializing FastAPI, SQLAlchemy, or any AI SDK:

```powershell
uv run python -c "from auditra.vision.contracts import AnalysisRequest, ProposedFinding, VisionAnalyzer; print(ProposedFinding.__name__)"
```

[`tests/test_vision_contract.py`](tests/test_vision_contract.py) verifies that [`../contracts/batch-1/examples/proposed-finding.json`](../contracts/batch-1/examples/proposed-finding.json) validates against `ProposedFinding` and matches the IDs across all Batch 1 fixture files.
