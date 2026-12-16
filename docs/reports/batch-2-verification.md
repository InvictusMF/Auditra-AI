# Auditra AI — Batch 2 Final Verification, Evaluation Audit & Closeout Matrix

- **Verification Branch:** `fix/b2-final-evaluation-and-closure`
- **Base (`origin/main`):** `3d2547c2369205ba625314d3c3c15aedcf76ece6` (PR `#17` merged; follows PR `#16` at `7900610`)
- **Active PR:** `#18` (Targeting `main`, `Closes #11`; issues `#9` and `#10` remain closed from `#12`, `#13`, `#14`, `#16`, `#17`)
- **Approved Evaluation Methodology:** **Batch 2 Single Human Reviewer** (designated reviewer: Uchit Bhirud across `84` original + confirmed `41` supplemental = `125` cases on `111` selected photos; optional dual-reviewer support preserved cleanly)
- **Contributors Credited:**
  - **Uchit Bhirud (`@uchitbhirud2007-boop`):** Backend Issue `#10` and designated human evaluator across all `125` Batch 2 dataset cases (`84` original + `41` confirmed supplemental).
  - **Veer Bora (`@veerbora019-star`):** Vision AI Issue `#11` (`backend/src/auditra/vision/`).
  - **Faaiz Ansari (`@InvictusMF`):** Frontend Issue `#9` (`apps/web/`), concurrency/config/single-reviewer/intake implementation fixes, cross-service integration, and closeout audit.

---

## 1. Status Classification Across Verification Dimensions

| Dimension | Verdict | Exact Observed Scope |
|---|---|---|
| **Code & Automated Test Coverage** | **PASS** | `283/283` backend pytest tests, `43/43` web unit/contract tests, ESLint, TypeScript, Next.js production build (`20` routes), `9/9` Playwright fixture E2E tests, `uv lock --check`, `vision/contracts.py` isolated import check, synthetic `batch2_pilot --validate-intake`. |
| **Local Cross-Service Integrated Behavior** | **PASS** | Live `Chromium` -> `Next.js next start` (`/api/proxy`) -> `FastAPI` (`--no-dev`/production env flags) -> `PostgreSQL 18.6` -> standalone `auditra.worker --once` (external `google.genai.Client` transport mocked). Includes exact `10,485,760`-byte PNG upload/download (`201`/`200`), `10,485,761`-byte rejection (`413`), non-blocking quality warnings, retake v2 + `complete-review`, account-disable immediate `401`, FastAPI restart persistence, `204` logout, responsive `360`–`1920` px viewports, two-DB Batch 1 (`20261214_0002`, legacy `image/webp`) -> `head` (`20261215_0003`) migration, and isolated `venv_nodev` boot. |
| **Hosted Infrastructure Diagnostics (Read-Only)** | **PARTIAL / NOT DEPLOYED** | Public GET probes (`zero mutations`): `https://auditra-ai-tawny.vercel.app/status` returned `HTTP 200`, while `https://auditra-ai-api.onrender.com/health/live` & `/health/ready` timed out (`45s` ceiling) and `https://auditra-ai-tawny.vercel.app/api/proxy/health/live` returned `HTTP 504 Gateway Timeout`. Hosted API & worker changes await deployment from `main` after manual merge. |
| **Private Dataset & Single-Reviewer Ground Truth** | **PASS (Represented 5 Rules); Rule 6 Untested** | Outside Git: `165` valid unique JPEGs; `111` selected (`56 dev`, `55 held_out`, `0` split leakage); `125/125` cases validated (`64 dev` [`52 pass`, `12 fail`], `61 held_out` [`57 pass`, `4 fail`]); local PII scan blurred `4` faces across `111` EXIF-stripped copies (`criteria_preserved=true`); Uchit supplemental authorship (`41` rows, raw SHA-256 `733518ae...`) recorded separately without modifying raw CSVs; `evaluate --validate-intake` passed (`evaluation_ready=125/125`, `reconciled=0` without fake R2/agreement); `rule_reference_display_match` remains untested (`0/0` approved references). |
| **Live Gemini Evaluation (`dev` / `held_out`)** | **PASS (Represented 5 Rules, Free Tier `₹0`)** | Authorized Free-Tier run on **`gemini-3.5-flash-lite`** (`prompt_version=b2-v1.0`, `billing=disabled`, `budget_spent_inr=0`, human labels excluded from prompts): completed **`64/64` `dev`** (`31.25%` exact-match, `insufficient_evidence=59.38%`, `P/R/F1=0.50/0.50/0.50`, `126,556` tokens), froze configuration (`685ca581...`), then completed **`61/61` `held_out`** (`29.51%` exact-match, `insufficient_evidence=52.46%`, `P/R/F1=0.0/0.0/0.0` with `TP=0`/`FP=10`/`FN=1`/`TN=18`, `120,647` tokens); `100%` schema compliance and `0` terminal provider failures after checkpoint resumption. |

---

## 2. Final Engineering Fixes Implemented on This Branch

1. **Row-Lock Concurrency Consistency (`backend/src/auditra/api/{audits,reviews,admin_outlets}.py`):**
   - Added `.execution_options(populate_existing=True)` on `.with_for_update()` and revalidated auth `Account` lock queries so pre-loaded SQLAlchemy identity-map objects cannot return stale snapshots during concurrent submissions.
2. **Production Origin Environment Parsing (`backend/src/auditra/config.py`, `tests/test_alembic_config.py`, `backend/.env.example`):**
   - Annotated `cors_origins` and `trusted_origins` with `pydantic_settings.NoDecode` so comma-separated origins parse cleanly in `--no-dev` / Render / worker deployments.
3. **Single-Reviewer Batch 2 Support & Dual-Reviewer Safeguards (`backend/src/auditra/vision/{evaluate,intake,mahindra_intake}.py`, `tests/test_mahindra_intake.py`):**
   - Added explicit `review_methodology: Literal["dual_reviewer", "single_reviewer"] = "dual_reviewer"` across `Batch2Manifest`, `validate_batch2_dataset`, `run_batch2_evaluation`, `validate_batch2_intake`, and CLI flags (`--review-methodology`, `--single-reviewer-methodology`, `--cloud-processing-authorized`, `--permission-reference`).
   - Preserved dual-reviewer strictness as the default while enabling verified `annotated_single` evaluation on both `dev` and `held_out` when `single_reviewer` is explicitly authorized—strictly forbidding fabrication of `annotator_2`, `"agree"`, or reconciliation metadata.
   - Standardized canonical `strip().casefold()` reviewer/adjudicator ID validation across `mahindra_intake.py`, `intake.py`, and `evaluate.py`, added atomic JSON/CSV writes + private backups + stale-reconciliation archiving, preserved `dev` provisional labels on partial runs, and added `--combine-batches` (`--primary-csv`, `--supplemental-csv`, `--combined-csv`).
4. **Free-Tier Throttling, Checkpointing, Freeze, Unpaid-Service Gate & Redaction Verification (`evaluate.py`, `mahindra_intake.py`, `tests/test_{gemini_evaluation,mahindra_intake}.py`):**
   - Added `--rpm-limit`, `--min-interval-seconds`, atomic `--checkpoint-path` / `--resume` skipping completed cases without duplicate calls, immediate clean stop on `quota_exhausted`/`auth_error`/`--max-requests`, `--freeze-config-path` verification across `dev` -> `held_out`, and `--unpaid-tier` fail-closed preflight (`unpaid_service_permitted`).
   - Added `prepare_redacted_evaluation_copies()` verifying EXIF/ICC stripping (`111/111` clean stripped private copies verified locally outside Git), normalized pixel redaction masks, and preserved image quality/criteria.

---

## 3. Single-Reviewer Methodology, Rule Coverage & Limitations

- **Five Represented Rules (Verified Ground Truth Ready):**
  1. `rule_counter_unobstructed` (`11 dev`, `14 held_out` = `25`)
  2. `rule_promo_signage_visible` (`16 dev`, `16 held_out` = `32`)
  3. `rule_product_display_organized` (`10 dev`, `8 held_out` = `18`)
  4. `rule_promotional_material_present` (`7 dev`, `7 held_out` = `14`)
  5. `rule_inspection_area_clean` (`20 dev`, `16 held_out` = `36`)
- **Sixth Rule (`rule_reference_display_match`) — Untested (`0/0`):**
  - Requires `reference_image_required=True` client-approved baseline photographs per display fixture/campaign zone per split, paired with matching dealer submission views and release permission. No baselines were supplied or fabricated; the rule remains explicitly marked untested.
- **Methodology & Statistical Limitations:**
  - Single human reviewer (`reviewer_uchit`) with zero second reviewer, agreement score, Cohen's kappa, or adjudication; confirmation/borderline subjectivity bias is unmeasured.
  - All `125` raw reviewer CSV rows omitted optional extended metadata columns (`known_visual_limitations`, `quality_observations`, `reviewer_attestation`, `brief_or_minimal_supporting_evidence`), recorded honestly in ground-truth reports without altering original raw files.
  - `held_out` exhibits high class imbalance (`57 pass` vs. `4 fail`), giving wide variance on `fail`-class precision, recall, and F1.

---

## 4. Verification Matrix & Commands Executed

### Backend (`backend/` with isolated Python 3.12 + PostgreSQL `18.6` on `127.0.0.1:5441`, `AUDITRA_GEMINI_API_KEY=''`)

| Check | Command | Exit | Observed Result |
|---|---|---|---|
| Lockfile integrity | `python -m uv lock --check` | `0` | Clean (`64` packages) |
| Production dependency smoke import | `python -m uv run --locked --no-sync python -c "import boto3, argon2, PIL, pydantic, pytest; print('Backend dependencies OK')"` | `0` | `Backend dependencies OK` |
| Vision contract isolation | `python -m uv run --locked --no-sync python -c "import sys; import auditra.vision.contracts as c; assert not any(m in sys.modules for m in ('fastapi','sqlalchemy','google.genai','auditra.services.storage')); print(c.AnalysisJobInput.__name__, c.AnalysisJobResult.__name__)"` | `0` | `AnalysisJobInput AnalysisJobResult` |
| Synthetic intake validator | `python -m uv run --locked --no-sync python -m auditra.vision.evaluate --dataset-dir evaluation/batch2_pilot --validate-intake --output-dir <temp>` | `0` | `Dataset: b2-pilot-v0.1 (incomplete)`, `6` synthetic seed assets valid (`dev`), `75` planned slots tracked honestly as `needed` |
| Full backend test suite | `python -m uv run --locked --no-sync pytest -v` (isolated `_test` DB) | `0` | **283 passed, 0 failed, 0 skipped** (`7` warnings) in `109.24s` |
| Two-DB migrations (`base -> head` & `Batch 1 -> head`) | Separate disposable PG DBs: `alembic upgrade head`, `python -m auditra.seed` x2; and `20261214_0002` + Batch 1 WebP -> `20261215_0003` | `0` | `20261215_0003 (head)`, idempotent seed (`14 -> 0`), `1/1` linked rows + `image/webp` SHA-256 preserved (`200 image/webp`) |
| Isolated `--no-dev` server & worker boot | `uv sync --locked --no-dev --python 3.12` -> live `uvicorn auditra.main:app` + `python -m auditra.worker --once` | `0` | `/health/live` -> `200`, `/health/ready` -> `200`, `X-Auditra-User-Id` -> `401`, `worker --once` -> `exit 0` |

### Frontend (`apps/web/`)

| Check | Command | Exit | Observed Result |
|---|---|---|---|
| Unit & contract tests | `npm.cmd test` | `0` | **43 passed, 0 failed, 0 skipped** (`11` suites) |
| Linter & TypeScript | `npm.cmd run lint` & `npm.cmd run typecheck` | `0` | `0` ESLint errors, `0` TS errors |
| Production Next.js build | `npm.cmd run build` | `0` | `20` routes compiled cleanly |
| Playwright fixture E2E | `npm.cmd run test:e2e` | `0` | **9 passed** (`53.5s`) across `360`–`1920` px, `axe-core`, and `America/New_York` TZ |

### Live Integrated Cross-Service E2E (`Chrome` -> `Next.js :3102` -> `FastAPI :8012` -> `PG 18 :5441` -> `auditra.worker`)

- Executed headless Chrome against running `next start`, `--no-dev`/production-mode `uvicorn`, isolated PG `18.6`, and real `auditra.worker --once` (external `google.genai.Client` transport mocked): verified `/status`, `/activate`, password rotation, zero `localStorage`/`sessionStorage`, checklist publish + reference upload (`201`) + clone, exact `10,485,760`-byte PNG upload (`201`) + download (`200`), `10,485,761`-byte `413` rejection, dark/low-res warnings, worker processing (`processed=4` + retake `processed=1`, `provider_unavailable` fallback), bounding overlay, override/NA/retake/`complete-review`, dealer isolation of internal observations, account disable immediate `401`, FastAPI restart persistence, `360`–`1920` px responsiveness + keyboard `Tab`, and `204` logout (`PASS`).

---

## 5. Live Gemini Free-Tier Evaluation Results & Redaction Audit (`gemini-3.5-flash-lite`, `₹0`)

- **Authorization, PII Redaction & Freeze:** Google AI Studio Free Tier (billing disabled, `₹0`) and Mahindra client dataset authorization confirmed prior to transmission. Offline WinRT `FaceDetector` + `OcrEngine` scanned all `111` selected JPEGs (`0` plates/phones/emails, `4` faces blurred); `mahindra_intake.prepare_redacted_evaluation_copies()` produced `111` EXIF/ICC-stripped copies (`exif_headers_remaining=0`, `criteria_preserved=true`, human labels excluded from prompts). Development ran first (`--rpm-limit 6` + `--checkpoint-path`), froze config (`config_fingerprint: 685ca581f03c5f67e3675f41aefb50be8971b814a3f4af650ebc59d22cf4c073`, `manifest_sha256: bca57a3a2bc864322831e38b864ac81f64dcc45bc9e5e635a645a767950f0255`), and `held_out` executed against the frozen config without prompt or threshold tuning.
- **Aggregate Measured Metrics (`0` duplicate requests; upstream transient `503`/network errors recovered via `--resume` from `13 -> 3 -> 0` on `dev` and `15 -> 2 -> 1 -> 0` on `held_out`):**

| Split | Cases | Exact-Match Accuracy | Binary (`fail` Positive) `TP / TN / FP / FN` | `Precision / Recall / F1` | `insufficient_evidence` / `needs_review` Rate | Schema Success | Latency `Avg / Median` (ms) | Tokens `In / Out / Total` (Cost) |
|---|---|---|---|---|---|---|---|---|
| **`dev`** | `64/64` | `31.25%` (`20/64`) | `3 / 17 / 3 / 3` (`n=26`) | `0.5000 / 0.5000 / 0.5000` | `0.5938` (`38/64`) / `0.0` | `1.0` (`2` invalid boxes dropped safely) | `4238.05 / 3382.5` | `119,602 / 6,954 / 126,556` (`N/A`, `₹0`) |
| **`held_out`** | `61/61` | `29.51%` (`18/61`) | `0 / 18 / 10 / 1` (`n=29`) | `0.0000 / 0.0000 / 0.0000` | `0.5246` (`32/61`) / `0.0` | `1.0` | `5946.10 / 3718.0` | `113,923 / 6,724 / 120,647` (`N/A`, `₹0`) |

- **Per-Rule Accuracy (`dev` / `held_out`):**
  - `rule_inspection_area_clean`: **`70.0%`** (`14/20`; `P/R/F1=0.6667/0.5000/0.5714`, `insuff=0.15`) / **`68.75%`** (`11/16`; `TN=11`, `FP=1`, `FN=1`, `TP=0`, `insuff=0.1875`).
  - `rule_promo_signage_visible`: `25.0%` (`4/16`, `insuff=0.6875`) / `18.75%` (`3/16`, `insuff=0.625`).
  - `rule_promotional_material_present`: `28.57%` (`2/7`, `insuff=0.4286`) / `14.29%` (`1/7`, `TN=1`, `FP=6`, `insuff=0.0`).
  - `rule_counter_unobstructed`: `0.0%` (`0/11`, `insuff=1.0`) / `21.43%` (`3/14`, `insuff=0.7857`).
  - `rule_product_display_organized`: `0.0%` (`0/10`, `insuff=1.0`) / `0.0%` (`0/8`, `insuff=1.0`).
  - `rule_reference_display_match`: **`UNTESTED`** (`0` approved reference baselines).
- **Measured Diagnostic Finding (No Post-Hoc Held-Out Tuning):** High `insufficient_evidence` rates on retail-counter and product-display rules (`78.6%–100%`) occur because the Batch 2 pilot rule criteria describe retail checkout counters / consumer electronics tables, whereas the showroom photographs show automotive dealership interiors, prompting Gemini to abstain appropriately (`insufficient_evidence`) rather than guess—while the domain-neutral rule `rule_inspection_area_clean` achieves `70.0%` (`dev`) and `68.75%` (`held_out`). Together with severe `held_out` fail sparsity (`4/61` expected `fail`, `0` fail on `rule_counter_unobstructed` and `rule_promotional_material_present`), Batch 3 should specialize rule criteria for automotive showroom contexts and collect balanced non-compliant samples plus approved reference images.

---

## 6. Sanitized Representative JSON Payloads (`<redacted>`)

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
2. **`GET /api/v1/audits/{audit_id}` & `/history` (Completed post-retake audit state):**
   ```json
   {
     "audit_id": "aud_85c1adad14fb",
     "checklist_version": "1.0.0",
     "status": "review_completed",
     "total_rules": 3,
     "ready_rules": 2,
     "has_open_retake": false,
     "latest_submission_version": 2,
     "approved_outcomes_count": 3
   }
   ```

---

## 7. Hosted Constraints & Issue Closing Discipline

- **Vercel Payload Ceiling vs. Backend Limit:** Local `next start` + FastAPI verified full `10,485,760`-byte uploads via `/api/proxy`; Vercel serverless routes enforce a `~4.5 MiB` body limit. Preserving `10 MiB` mobile uploads cleanly requires container Next hosting or Batch 3 private presigned S3 upload intents.
- **Issue Status Policy:** Issues `#9` and `#10` remain **CLOSED** on `main` (never emit closing keywords for them). PR `#18` (`Closes #11`) satisfies the revised Batch 2 single-reviewer acceptance criteria and is ready for human peer review and manual merge by `@InvictusMF`.
