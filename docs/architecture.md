# Auditra AI Architecture

## Current Scope (Foundation)

The foundation establishes clean boundaries across three layers so Batch 1 work can proceed in parallel without coupling:

```text
+-----------------------+       HTTP (JSON)        +------------------------+
|  apps/web             |  GET /health/live        |  backend/              |
|  Next.js App Router   | -----------------------> |  FastAPI (auditra)     |
|  Runtime status UI    |  GET /health/ready       |  Liveness & Readiness  |
+-----------------------+                          +-----------+------------+
                                                               |
                                                               | SQLAlchemy 2 + psycopg
                                                               v
                                                   +------------------------+
                                                   |  PostgreSQL            |
                                                   |  (Docker Compose or    |
                                                   |   native local service)|
                                                   +------------------------+

Isolated module (no runtime FastAPI, DB, or AI SDK imports in foundation):
  backend/src/auditra/vision/contracts.py  <-- validated against -->  contracts/batch-1/examples/
```

### Component Boundaries

1. **Web App (`apps/web/`)**
   - Next.js App Router + TypeScript + Tailwind CSS v4.
   - `src/app/page.tsx` renders static foundation context as a Server Component so `next build` succeeds when the backend is offline.
   - `src/components/ApiStatusPanel.tsx` runs client-side bounded checks (`AbortController`, 4000 ms timeout) against `GET /health/live` and `GET /health/ready` via `src/lib/api.ts`.

2. **Backend API & Migrations (`backend/`)**
   - Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2, Alembic, and `psycopg[binary]`.
   - `auditra.config.Settings` loads deterministic environment configuration from `backend/.env` and process environment variables.
   - `auditra.api.health` exposes:
     - `GET /health/live`: process liveness check independent of PostgreSQL.
     - `GET /health/ready`: bounded `SELECT 1` connectivity check returning HTTP 200 when connected or HTTP 503 with a sanitized error payload when unavailable.
   - `migrations/env.py` shares `get_settings().database_url` and `auditra.db.Base.metadata` with the API.

3. **Vision Contract (`backend/src/auditra/vision/contracts.py`)**
   - Defines `AnalysisRequest`, `ProposedFinding`, `ProcessingStatus`, `ProposedOutcome`, and the `VisionAnalyzer` protocol using only Python standard library typing/enums and Pydantic.
   - Deliberately imports no FastAPI, SQLAlchemy, storage, or Gemini SDK modules.

## Planned Components (Batch 1 Onward)

The following components are **planned**, not implemented in the foundation:

- **Batch 1 (`rule_counter_unobstructed`):**
  - SQLAlchemy models and Alembic migrations for companies, outlets, audits, checklist rules, evidence metadata, and findings.
  - Private evidence image upload/retrieval endpoints (`POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence`, `GET /api/v1/evidence/{evidence_id}/file`).
  - Gemini vision adapter implementing `VisionAnalyzer` inside `backend/src/auditra/vision/`.
  - Dealer upload and auditor review views in `apps/web/`.
- **Later Batches (Planned):**
  - Full six-rule pilot checklist (storefront signage, campaign poster, TV display presence, price labels, unobstructed counter, fixture condition).
  - Deterministic Python scoring engine, retake/corrective task workflows, and dashboard/PDF audit history preservation.
