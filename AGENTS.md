# Auditra AI — Contributor and Agent Instructions

Auditra AI is a visual compliance auditing platform for dealership and retail outlets.

## Current Milestone

- **Batch 1 — First photo-to-finding audit (stabilization & verification).** Batch 2 and Batch 3 features must not be added during Batch 1 stabilization.
- Live backend routes: `GET /health/live`, `GET /health/ready`, `GET /api/v1/audits/{audit_id}`, `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence`, `GET /api/v1/evidence/{evidence_id}/file`, and `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding`.
- Live frontend routes in `apps/web`: `/`, `/status`, `/dealer`, and `/auditor`.

## Architecture and Authority Boundaries

- **Deterministic scoring & persistence (Python / PostgreSQL):** Python owns score calculations, audit state transitions, and corrective task generation.
- **Advisory AI analysis (`auditra.vision`):** Vision AI only proposes findings (`ProposedFinding` with `advisory_only: true`). Keep `backend/src/auditra/vision/contracts.py` importable without FastAPI, SQLAlchemy, storage paths, or model SDKs.
- **Human auditor authority:** Auditors review evidence, request retakes, and own all final approval, rejection, and correction decisions.
- **Private evidence:** Uploaded photos must never be exposed via unauthenticated public static URLs in Batch 1+.

## Team Ownership and Batch Workflow

Each batch has **three parallel issues**. The next batch opens only after all three current issues are completed, merged, and verified together:

- **Faaiz:** Dealer and auditor web screens and frontend integration (`apps/web/`).
- **Uchit:** Seeded audit, database persistence, private evidence API, and backend integration (`backend/`).
- **Veer:** Image analysis, Gemini adapter, and evaluation examples (`backend/src/auditra/vision/`).

Any change to shared routes, IDs, or payloads in `contracts/` must be coordinated with the teammate consuming them before merging.

## Setup and Verification Commands (Windows PowerShell)

All commands assume the stated working directory (use `python -m uv` if `uv` is not directly on `PATH`):

- **Backend tests** (from `backend/`):
  `uv sync --dev; uv run pytest -v`
- **Backend API server** (from `backend/`):
  `uv run uvicorn auditra.main:app --reload`
- **Alembic migrations & canonical seed** (from `backend/` with PostgreSQL running):
  `uv run alembic upgrade head; uv run python -m auditra.seed`
- **Frontend checks** (from `apps/web/` — use `npm.cmd` in PowerShell if script execution policy blocks `npm.ps1`):
  `npm.cmd install; npm.cmd test; npm.cmd run lint; npm.cmd run typecheck; npm.cmd run build`

## Shared Contract Location

- Batch 1 integration contract and canonical JSON fixtures: `contracts/batch-1/README.md` and `contracts/batch-1/examples/`.
- Keep fixture files out of the live UI and production request paths.
