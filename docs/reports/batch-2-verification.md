# Auditra AI — Batch 2 Final Verification, Evaluation Audit & Closeout Matrix

- **Verification Branch:** `fix/b2-final-evaluation-and-closure`
- **Base (`origin/main`):** `3d2547c2369205ba625314d3c3c15aedcf76ece6` (PR `#17` merged; follows PR `#16` at `7900610`)
- **Prior PR State:** `#12`, `#13`, `#14` merged earlier (`#9` & `#10` closed); `#15` closed unmerged; `#16` & `#17` merged on `main`; `#11` remains open.
- **Contributors Credited:**
  - **Uchit Bhirud (`@uchitbhirud2007-boop`):** Backend Issue `#10` (`backend/` persistence, security, RBAC, storage, worker).
  - **Veer Bora (`@veerbora019-star`):** Vision AI Issue `#11` (`backend/src/auditra/vision/`).
  - **Faaiz Ansari (`@InvictusMF`):** Frontend Issue `#9` (`apps/web/`), cross-service integration, intake/worker/concurrency fixes, and final closeout verification (`fix/b2-final-evaluation-and-closure`).

---

## 1. Status Classification Across Verification Dimensions

| Dimension | Verdict | Exact Observed Scope |
|---|---|---|
| **Code & Automated Test Coverage** | **PASS** | `280/280` backend pytest tests, `43/43` web unit/contract tests, ESLint, TypeScript, Next.js production build (`20` routes), `9/9` Playwright fixture E2E tests, `uv lock --check`, `vision/contracts.py` isolated import check, synthetic `batch2_pilot --validate-intake` (`6` dev synthetic assets; `75` slots tracked honestly as `needed`). |
| **Local Cross-Service Integrated Behavior** | **PASS** | Live `Chromium` -> `Next.js next start` (`/api/proxy`) -> `FastAPI` (`--no-dev`/production env flags) -> `PostgreSQL 18.6` -> standalone `auditra.worker --once` (external `google.genai.Client` transport mocked). Includes exact `10,485,760`-byte PNG upload/download (`201`/`200`), `10,485,761`-byte rejection (`413`), non-blocking quality warnings, retake v2 + `complete-review`, account-disable immediate `401`, FastAPI restart persistence, `204` logout, responsive `360`–`1920` px viewports, two-DB Batch 1 (`20261214_0002`, legacy `image/webp`) -> `head` (`20261215_0003`) migration, and isolated `venv_nodev` boot. |
| **Hosted Infrastructure Diagnostics (Read-Only)** | **PARTIAL / NOT DEPLOYED** | Public GET probes (`zero mutations`): `https://auditra-ai-tawny.vercel.app/status` returned `HTTP 200`, while `https://auditra-ai-api.onrender.com/health/live` & `/health/ready` timed out (`45s` ceiling) and `https://auditra-ai-tawny.vercel.app/api/proxy/health/live` returned `HTTP 504 Gateway Timeout`. Hosted API & worker changes await deployment from `main` after manual merge. |
| **Private Human Evaluation Intake & Reconciliation** | **BLOCKED (Awaiting Human Inputs)** | Provisional evaluation archive verified outside Git (`165` readable unique JPEGs; `111` selected: `56 dev`, `55 held_out` with `0` split overlap; `125` cases: `64 dev` provisional `annotated_single` [`52 pass`, `12 fail`], `61 held_out` `pending`/`null`). Genuine blinded Reviewer 2 sheets, Uchit supplemental batch attribution (`41` raw blank `annotator_id`s), `4` near-duplicate justifications, `3` photo clarifications, and `rule_reference_display_match` baseline scope remain pending. |
| **Live Model Performance (`dev` / `held_out`)** | **NOT RUN** | Live client cloud inference requires explicit client cloud-transmission authorization, active Gemini quota, independent human reconciliation, and scope resolution for `rule_reference_display_match` (`0/0` approved references). |

---

## 2. Final Engineering Fixes Implemented on This Branch

1. **Row-Lock Concurrency Consistency (`backend/src/auditra/api/{audits,reviews,admin_outlets}.py`):**
   - **Defect:** Pre-loading entities in authorization helpers populated the SQLAlchemy session identity map before `.with_for_update()` lock acquisition, causing stale pre-lock snapshots to return `422` instead of `409` on overlapping submissions (`test_atomic_submission_image_cap_idempotency_and_concurrent_submit_safety`).
   - **Fix:** Added `.execution_options(populate_existing=True)` on `.with_for_update()` and revalidated auth `Account` lock queries across `audits.py`, `reviews.py`, and `admin_outlets.py`.
2. **Production Origin Environment Parsing (`backend/src/auditra/config.py`, `tests/test_alembic_config.py`):**
   - **Defect:** Setting `AUDITRA_CORS_ORIGINS` or `AUDITRA_TRUSTED_ORIGINS` to comma-separated origin lists in `--no-dev` / worker environments raised a `pydantic-settings` JSON decode error before `_parse_origin_list` executed.
   - **Fix:** Annotated `cors_origins` and `trusted_origins` with `pydantic_settings.NoDecode` so both JSON arrays and comma-separated origin strings parse cleanly; added unit coverage in `tests/test_alembic_config.py`.
3. **Blinded Intake, Canonical Reviewer Identity & Dual-Batch Tooling (`backend/src/auditra/vision/{mahindra_intake,intake,evaluate}.py`, `tests/test_mahindra_intake.py`):**
   - **Fixes:**
     - Standardized canonical reviewer/adjudicator ID normalization (`strip().casefold()`) across `mahindra_intake.py`, `intake.py`, and `evaluate.py` while preserving display names in metadata.
     - Enforced strict rejection of blank `annotator_id` values on annotated rows, case/whitespace same-person impersonation between Reviewer 1 and Reviewer 2, third-reviewer identity collisions, duplicate/blank/unknown `case_id`s, and rule/split mismatches.
     - Added atomic JSON/CSV writes, timestamped private backups before mutations, automatic archiving of stale reconciled outputs on later provisional imports, preservation of existing `dev` provisional `annotated_single` outcomes during partial reconciliation runs, and `--combine-batches` (`combine_annotator_csv_batches`) to merge 84-initial + 41-supplemental sheets safely by `case_id`.

---

## 3. Verification Matrix & Commands Executed

### Backend (`backend/` with isolated Python 3.12 + PostgreSQL `18.6` on `127.0.0.1:5441`, `AUDITRA_GEMINI_API_KEY=''`)

| Check | Command | Exit | Observed Result |
|---|---|---|---|
| Lockfile integrity | `python -m uv lock --check` | `0` | Clean, zero drift (`64` packages) |
| Production dependency smoke import | `python -m uv run --locked --no-sync python -c "import boto3, argon2, PIL, pydantic, pytest; print('Backend dependencies OK')"` | `0` | `Backend dependencies OK` |
| Vision contract isolation | `python -m uv run --locked --no-sync python -c "import sys; import auditra.vision.contracts as c; assert not any(m in sys.modules for m in ('fastapi','sqlalchemy','google.genai','auditra.services.storage')); print(c.AnalysisJobInput.__name__, c.AnalysisJobResult.__name__)"` | `0` | `AnalysisJobInput AnalysisJobResult` |
| Synthetic intake validator | `python -m uv run --locked --no-sync python -m auditra.vision.evaluate --dataset-dir evaluation/batch2_pilot --validate-intake --output-dir <temp>` | `0` | `Dataset: b2-pilot-v0.1 (incomplete)`, `6` synthetic seed assets valid (`dev`), `75` planned images tracked honestly as `needed` |
| Full backend test suite | `python -m uv run --locked --no-sync pytest -v` (against isolated `_test` DB) | `0` | **280 passed, 0 failed, 0 skipped** (`7` deprecation/`zipfile` duplicate-entry test warnings) in `89.14s` |
| Two-DB migrations (`base -> head` & `Batch 1 -> head`) | Separate disposable PG DBs: `alembic heads`, `alembic upgrade head`, `python -m auditra.seed` x2; and `20261214_0002` + linked Batch 1 WebP -> `alembic upgrade head` | `0` | `20261215_0003 (head)`, idempotent seed (`14 -> 0`), `1/1` linked row counts + legacy `image/webp` bytes & SHA-256 preserved (`200 image/webp`) |
| Isolated `--no-dev` server & worker boot | `uv sync --locked --no-dev --python 3.12` -> live `uvicorn auditra.main:app` + `python -m auditra.worker --once` | `0` | `/health/live` -> `200`, `/health/ready` -> `200`, `X-Auditra-User-Id` in production -> `401`, `worker --once` -> `exit 0` |

### Frontend (`apps/web/`)

| Check | Command | Exit | Observed Result |
|---|---|---|---|
| Unit & contract tests | `npm.cmd test` | `0` | **43 passed, 0 failed, 0 skipped** across `11` suites |
| Linter | `npm.cmd run lint` | `0` | `0` ESLint errors |
| TypeScript | `npm.cmd run typecheck` | `0` | `0` TS errors |
| Production Next.js build | `npm.cmd run build` | `0` | `20` routes compiled cleanly |
| Playwright fixture E2E | `npm.cmd run test:e2e` | `0` | **9 passed** (`39.1s`) across `360`/`375`/`768`/`1366`/`1920` px, `axe-core`, and `America/New_York` TZ |

### Live Integrated Cross-Service E2E (`Chrome` -> `Next.js :3102` -> `FastAPI :8012` -> `PG 18 :5441` -> `auditra.worker`)

- Executed headless Chrome against running `next start`, `--no-dev`/production-mode `uvicorn`, isolated PG `18.6`, and real `auditra.worker --once` (only `google.genai.Client` transport mocked):
  - `/status` `Live` + `Ready` (`PASS`).
  - Admin provisioning, `/activate` UI activation, password rotation on `/settings/security`, `localStorage == "{}"`, `sessionStorage == "{}"` (`PASS`).
  - Checklist publish + reference PNG upload (`201`) + audit assignment (`201`) + v1.1.0 clone (`201`) (`PASS`).
  - Dealer exact **`10,485,760`-byte (`10 MiB`)** PNG upload (`201`) + authenticated download (`200`, exact `10,485,760` bytes), boundary rejection at `10,485,761` bytes (`413`), non-blocking `too_dark` + `low_resolution` warnings, draft reload preservation, and `202` submit (`PASS`).
  - Standalone `auditra.worker --once` processed `4` jobs (including intentional `provider_unavailable` simulation for Rule 2) and retake job (`processed=1`), Auditor UI displayed AI observation and normalized bounding box, Admin mutation denied (`403`), Dealer `/review` & `/finding` denied (`403`), Auditor override + accept N/A + retake + `complete-review`, Dealer post-completion approved results visible with internal AI observations hidden (`PASS`).
  - Responsive layout check across `360`, `375`, `768`, `1366`, `1920` px (`0` horizontal overflow), keyboard `Tab` focus check, admin account disable immediate `401` session revocation, `204` logout + post-logout `401`, and **FastAPI process restart recovery** verifying `review_completed`, `submission_version=2`, `8` history events, and `200 image/png` retrieval across process restart (`PASS`).

---

## 4. Sanitized Representative JSON Payloads (`<redacted>`)

1. **`POST /api/v1/auth/login` (`ADMIN` session metadata, secrets/CSRF redacted):**
   ```json
   {
     "account": {
       "user_id": "usr_admin_a8bd003fe879",
       "email": "<redacted-email>",
       "full_name": "E2E Admin",
       "role": "ADMIN",
       "status": "active"
     },
     "csrf_token": "<redacted>"
   }
   ```
2. **`GET /api/v1/audits/{audit_id}` (Completed post-retake audit state):**
   ```json
   {
     "audit_id": "aud_85c1adad14fb",
     "checklist_version": "1.0.0",
     "status": "review_completed",
     "is_overdue": false,
     "total_rules": 3,
     "ready_rules": 2,
     "has_open_retake": false,
     "latest_submission_version": 2,
     "approved_outcomes_count": 3
   }
   ```
3. **`GET /api/v1/audits/{audit_id}/review` (Historical evidence, retake, and human decision excerpt):**
   ```json
   {
     "decision_override": {
       "decision_id": "dec_e22a567bf62348",
       "rule_id": "rule_counter_unobstructed",
       "submission_version": 1,
       "finding_id": "fnd_17293677ed2d4991",
       "decision_type": "override_ai",
       "final_outcome": "pass",
       "is_current": true
     },
     "decision_confirm_after_retake": {
       "decision_id": "dec_060ea02ec12b4d",
       "rule_id": "rule_reference_display_match",
       "submission_version": 2,
       "finding_id": "fnd_fc4fbbeb3c4545c0",
       "decision_type": "confirm_ai",
       "final_outcome": "pass",
       "linked_evidence_ids": ["ev_6fff76f2caeb4c27"],
       "is_current": true
     }
   }
   ```
4. **`GET /api/v1/audits/{audit_id}/history` (Lifecycle events redacted excerpt):**
   ```json
   {
     "event_types": [
       "audit_assigned",
       "submission_created",
       "human_decision_recorded",
       "na_decision_recorded",
       "retake_requested",
       "retake_submitted",
       "human_decision_recorded",
       "review_completed"
     ]
   }
   ```

---

## 5. Hosted Constraints & Issue Closing Discipline

- **Vercel Payload Ceiling vs. Backend Limit:** Local `next start` + FastAPI verified full `10,485,760`-byte uploads via `/api/proxy`; Vercel serverless function routes impose an edge request-body ceiling around `4.5 MiB`. Deployments requiring `4.5–10 MiB` browser uploads without dropping the `10 MiB` limit must either host Next.js on a container runtime or implement Batch 3 private presigned S3 upload intents (out of scope for Batch 2).
- **Issue Status Policy:**
  - Issues **`#9`** and **`#10`** are already **CLOSED** on `main` (do not emit `Closes #9` or `Closes #10`).
  - Issue **`#11`** remains **OPEN** (`Related to #11`, draft PR) until independent Reviewer 2 labels (`blinded_annotator_2.csv` + `blinded_supplemental_2.csv`), Uchit authorship confirmation for the 41 supplemental rows, third-reviewer dispute/near-duplicate/clarification resolutions, reference baseline scope decision, and consented live Gemini evaluation reports are supplied.
