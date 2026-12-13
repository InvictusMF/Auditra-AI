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

## Vision Analysis (Gemini Adapter)

`auditra.vision.gemini.GeminiVisionAnalyzer` implements `auditra.vision.contracts.VisionAnalyzer` synchronously using the `google-genai` Interactions API while keeping [`src/auditra/vision/contracts.py`](src/auditra/vision/contracts.py) free of model SDK imports.

### Configuration

Set your local Gemini credentials in `backend/.env` (ignored by Git; copy from [`backend/.env.example`](.env.example) or [`../.env.example`](../.env.example) and never commit real keys):

```ini
AUDITRA_GEMINI_API_KEY=<your-local-api-key>
AUDITRA_GEMINI_MODEL=gemini-4-hydrogen
AUDITRA_GEMINI_TIMEOUT_SECONDS=30
```

### Standalone Local CLI Runner

Analyze a local counter image without starting PostgreSQL, FastAPI, or the web frontend:

```powershell
uv run python -m auditra.vision.cli path\to\counter.jpg
```

### Four-Photo Batch Evaluation

1. Place four permitted, non-sensitive counter photographs inside `backend/evaluation/counter_photos/` matching [`evaluation/counter_photos/manifest.json`](evaluation/counter_photos/manifest.json):
   - `clear_counter.jpg` (expected: `pass`)
   - `obstructed_counter.jpg` (expected: `fail`)
   - `cropped_approach.jpg` (expected: `insufficient_evidence`)
   - `corrected_counter.jpg` (expected: `pass`)
   - Supported formats: JPEG (`.jpg` / `.jpeg`), PNG (`.png`), or WebP (`.webp`). If using PNG or WebP filenames, update the corresponding `image` entry in `manifest.json`.
2. Ensure `AUDITRA_GEMINI_API_KEY` is set in `backend/.env`.
3. Run the evaluation from `backend/`:

```powershell
uv run python -m auditra.vision.evaluate
```

4. Inspect the generated reports in `backend/evaluation/reports/`:
   - `evaluation_report.json` — summary metrics (`completed_cases`, `correct_predictions`, `incorrect_predictions`, `provider_errors`, `processing_errors`, `input_errors`, `accuracy_on_completed`) and per-case details.
   - `evaluation_report.csv` — tabular expected vs. actual outcomes, processing statuses, result categories, and observations.
   - Accuracy is computed strictly over `completed` cases (`correct_predictions / completed_cases`); `provider_unavailable`, `failed`, and missing-image cases are tracked separately as errors and never counted as predictions.

### Python Invocation Example

```python
from auditra.vision.contracts import AnalysisRequest
from auditra.vision.gemini import GeminiVisionAnalyzer

analyzer = GeminiVisionAnalyzer()
finding = analyzer.analyze(
    AnalysisRequest(
        audit_id="aud_2026_12_voltra_s17",
        rule_id="rule_counter_unobstructed",
        rule_criterion=(
            "The entire checkout and service counter surface and its direct "
            "customer approach path must remain clear of boxes, promotional "
            "standees, loose cables, and temporary clutter."
        ),
        required_view="Full checkout counter and unobstructed customer approach captured in one frame.",
        evidence_id="ev_20261211_s17_counter_01",
        image_bytes=image_bytes,
        media_type="image/jpeg",
    )
)
```

### Example `completed` Response

```json
{
  "finding_id": "fnd_4a7f2b91c0d84e31",
  "audit_id": "aud_2026_12_voltra_s17",
  "rule_id": "rule_counter_unobstructed",
  "evidence_id": "ev_20261211_s17_counter_01",
  "processing_status": "completed",
  "proposed_outcome": "insufficient_evidence",
  "observation": "The checkout counter surface is visible and clear, but the photo is cropped above floor level and omits the customer approach path.",
  "advisory_only": true
}
```

### Example `provider_unavailable` Response

```json
{
  "finding_id": "fnd_9c12e8b0a3414f02",
  "audit_id": "aud_2026_12_voltra_s17",
  "rule_id": "rule_counter_unobstructed",
  "evidence_id": "ev_20261211_s17_counter_01",
  "processing_status": "provider_unavailable",
  "proposed_outcome": null,
  "observation": "Gemini API credentials are not configured; set AUDITRA_GEMINI_API_KEY to run vision analysis.",
  "advisory_only": true
}
```
