<div align="center">
  <img src="apps/web/src/app/icon.svg" alt="Auditra AI mark" width="44" height="44" />
  <h1>Auditra AI</h1>
  <p><strong>Photo-based compliance reviews for dealership teams.</strong></p>
  <p>Dealers submit photos against a checklist. Gemini suggests findings. Auditors inspect the evidence, request retakes, and make the final call.</p>
  <p>
    <a href="#product-tour">Product tour</a> ·
    <a href="#run-locally">Run locally</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="#ai-evaluation-and-limitations">AI evaluation</a> ·
    <a href="#development-privacy-and-team">Development</a>
  </p>
</div>

<p align="center">
  <img
    src="docs/assets/readme/auditor-review-workspace.png"
    alt="Auditra AI auditor review workspace showing a submitted checkout counter photo with a bounding box over stacked boxes, an approved reference photo below it, an advisory Gemini fail proposal, and human decision and retake controls."
    width="100%"
  />
</p>
<p align="center"><em>Demo fixture view showing private counter evidence, bounding overlay, advisory AI proposal, and auditor controls.</em></p>

---

## Product tour

**Illustrative example:** A dealer photographs a counter for `rule_counter_unobstructed` but crops out the approach path. Local upload checks warn only on blur, darkness, or resolution. Gemini reviews the frame beside any approved reference and proposes `insufficient_evidence` (`advisory_only: true`) instead of guessing. Comparing the photo against the reference, the auditor separates missing context from a failed rule, requests a retake, and decides once the replacement arrives.

| Role | Responsibilities | Permissions & visibility |
|---|---|---|
| **Admin** | Manages outlets and accounts, publishes immutable checklists/references, assigns audits, and monitors progress. | Management access plus **read-only** audit oversight; cannot upload evidence or decide reviews. |
| **Dealer** | Uploads JPEG/PNG photos (`10 MiB` max each, `20` max per submission), checks warnings, saves drafts, requests `N/A`, and submits retakes. | Assigned outlet only. Sees open retake reasons/deadlines and completed approved outcomes—never draft AI findings or internal notes. |
| **Auditor** | Compares private evidence with references and toggleable overlays, confirms/overrides AI findings, records manual decisions, or requests retakes. | Assigned audits only. Holds sole authority; audits complete (`review_completed`) when all applicable rules have terminal decisions and no open retakes. |

<details>
<summary>Demo capture: Mobile dealer upload screen (synthetic fixture)</summary>
<p align="center">
  <img
    src="docs/assets/readme/dealer-mobile-view.png"
    alt="Mobile dealer audit view showing rule requirements, approved reference counter image, and attached counter photo preview."
    width="340"
  />
</p>
<p align="center"><em>390 px mobile demo capture using synthetic fixtures and test accounts.</em></p>
</details>

---

## Run locally

All commands target **Windows PowerShell 5.1+** from the stated directory (`python -m uv` if `uv` is not on `PATH`). **Prerequisites:** Python `3.12+` with [uv](https://docs.astral.sh/uv/), Node.js `20+`, and PostgreSQL `16+` (Docker Desktop for [`compose.yaml`](compose.yaml) or native PostgreSQL).

### 1. Clone, database, and env files

**Repository root (`Auditra-AI`):**

```powershell
git clone https://github.com/InvictusMF/Auditra-AI.git
Set-Location Auditra-AI
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d
```

For native Windows PostgreSQL, create `auditra`, `auditra_dev`, and `auditra_test` via [`docs/development.md`](docs/development.md#option-b-existing-native-postgresql-on-windows). Then create local env files from repository root:

```powershell
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
if (-not (Test-Path apps\web\.env.local)) {
  Set-Content -Path apps\web\.env.local -Value "BACKEND_API_BASE_URL=http://localhost:8000"
}
```

- `backend/.env` stores `AUDITRA_DATABASE_URL`, `AUDITRA_SESSION_SECRET`, and optional `AUDITRA_GEMINI_API_KEY` (server-only).
- `apps/web/.env.local` sets the server-only proxy target `BACKEND_API_BASE_URL`. Leave `AUDITRA_GEMINI_API_KEY` blank to run offline (`provider_unavailable` persists and auditors decide manually). Never target hosted databases.

### 2. Install, migrate, seed, and bootstrap

**Directory `backend/`:**

```powershell
Set-Location backend
uv sync --dev
uv run alembic upgrade head
uv run python -m auditra.seed
uv run python -m auditra.bootstrap_admin --email admin@voltra.example --full-name "Admin User"
```

`auditra.seed` creates sample outlets (`VOL-S17`, `VOL-S22`), checklists, an assignment, and `pending_activation` placeholders (no default passwords). `bootstrap_admin` prompts interactively for a password (12+ chars, letters and digits).

**Directory `apps/web/`:**

```powershell
Set-Location ..\apps\web
npm.cmd install
```

### 3. Run services and verify

Start three terminals (and add `--once` on the worker to drain pending jobs and exit cleanly):

**Terminals 1 & 2 (`backend/`):**

```powershell
uv run uvicorn auditra.main:app --reload --host 127.0.0.1 --port 8000
```

```powershell
uv run python -m auditra.worker
```

**Terminal 3 (`apps/web/`):**

```powershell
npm.cmd run dev
```

- **Checks (`http://localhost:8000`):** `/health/live` (`200`, process up) and `/health/ready` (`200` when PostgreSQL responds, `503` otherwise).
- **Web UI (`http://localhost:3000`):** Check `/status`, sign in at `/login` as Admin, issue activation links under `/admin/accounts` for `dealer.s17@voltra.example` and `auditor.01@voltra.example`, activate at `/activate`, then test `/dealer` and `/auditor`.

<details>
<summary>Optional Gemini setup & Windows troubleshooting</summary>

1. Add `AUDITRA_GEMINI_API_KEY` and `AUDITRA_GEMINI_MODEL` in `backend/.env`, then restart FastAPI and `auditra.worker`.
2. **Port `5432` busy:** Update `POSTGRES_PORT` in `.env` and `AUDITRA_DATABASE_URL` in `backend/.env`.
3. **Post-login `401`:** Browse `http://localhost:3000` matching `AUDITRA_TRUSTED_ORIGINS`. Guides: [`backend/README.md`](backend/README.md), [`apps/web/README.md`](apps/web/README.md), [`docs/development.md`](docs/development.md).

</details>

---

## Architecture

Browser requests hit Next.js `/api/proxy/*`, which forwards allowlisted routes, `HttpOnly` session cookies (`SameSite=Lax`), `Origin`, and `X-CSRF-Token` to FastAPI. PostgreSQL stores domain state and acts as the `FOR UPDATE SKIP LOCKED` job queue, while the worker reads private evidence and reference bytes from storage before invoking Gemini.

```mermaid
flowchart TD
  B["Browser UI<br/>(Admin / Dealer / Auditor)"] -->|"Session cookies + X-CSRF-Token"| N["Next.js Proxy<br/>(/api/proxy/*)"]
  N -->|"Allowlisted REST + image streams"| A["FastAPI API<br/>(Auth, Validation, Quality Warnings)"]
  A -->|"Transactions, jobs & findings"| P["PostgreSQL<br/>(Row locks & SKIP LOCKED queue)"]
  A -->|"Private opaque keys (SHA-256)"| S["Private Storage<br/>(Local disk or S3-compatible)"]
  W["Standalone Worker<br/>(python -m auditra.worker)"] -->|"Claim pending / expired jobs"| P
  W -->|"Read private evidence & references"| S
  W -->|"Advisory analysis"| G["Gemini Interactions API<br/>(google-genai)"]
  G -->|"ProposedFinding + regions"| W
  W -->|"Fenced finding update"| P
```

- **Web (`apps/web/`):** Next.js 15 App Router, React 19, TypeScript, Tailwind CSS v4 (verified Vercel target; standard `~4.5 MiB` serverless payload limits sit below the backend's `10 MiB` cap unless container-hosted or backed by signed uploads).
- **Backend & Worker (`backend/`):** Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, Argon2id, Pillow (`verify()`/`load()`, quality warnings), and `LocalEvidenceStorage` / `boto3` S3 storage (Render container target; multi-process hosting requires shared PostgreSQL and S3 storage).
- **Vision (`auditra.vision`):** Runtime default `gemini-4-hydrogen` (`b2-v1.0` prompt, `30s` timeout); `contracts.py` imports without FastAPI, SQLAlchemy, storage, or SDK dependencies.

---

## AI evaluation and limitations

Gemini findings are strictly advisory (`advisory_only: true`), keeping `insufficient_evidence` and `needs_review` separate from `pass`/`fail` while human auditors decide outcomes.

An authorized **December 16, 2026** free-tier run tested `gemini-3.5-flash-lite` (prompt `b2-v1.0`, offline face-blurred/EXIF-stripped photos, no human labels in prompts—separate from runtime default `gemini-4-hydrogen`) against single-reviewer labels (`reviewer_uchit`) across `111` photos and `125` cases covering five rules (`rule_reference_display_match` remained untested with zero reference baselines):

| Split | Scope | Exact match | `insufficient_evidence` | Binary `fail` breakdown |
|---|---|---|---|---|
| **Development (`dev`)** | `64` cases (`5` rules) | `31.25%` (`20/64`) | `59.38%` (`38/64`) | `26` pass/fail pairs (`3` TP, `17` TN, `3` FP, `3` FN) |
| **Held-out (`held_out`, frozen)** | `61` cases (`5` rules, `4` failures) | `29.51%` (`18/61`) | `52.46%` (`32/61`) | `29` pass/fail pairs (`0` TP, `18` TN, `10` FP, `1` FN) |

`100%` schema compliance checks JSON format and geometry filtering, not judgement accuracy or production readiness, and passing software tests does not measure model accuracy. Retail-counter criteria paired with automotive showroom photography drove high `insufficient_evidence` abstentions on counter/display rules (`0%`–`21.4%` exact match), while domain-neutral `rule_inspection_area_clean` scored `70.0%` (`dev`) and `68.75%` (`11/16`, `held_out`). Sparse failures (`4/61`) and single-reviewer bias limit generalizability. See [`docs/reports/batch-2-verification.md`](docs/reports/batch-2-verification.md).

---

## Development, privacy, and team

Run backend tests only against disposable `_test` databases (`AUDITRA_TEST_DATABASE_URL`):

- **Backend (`backend/`):** `uv run pytest -v` · `uv run python -c "import auditra.vision.contracts as c; print(c.AnalysisJobInput.__name__)"`
- **Frontend (`apps/web/`):** `npm.cmd test; npm.cmd run lint; npm.cmd run typecheck; npm.cmd run build` · `npm.cmd run test:e2e` *(Playwright + `axe-core` against `tests/stub-upstream.mjs`)*

**Privacy boundaries:** Private evidence streams only via authenticated `private, no-store` routes without public URLs. In Batch 3 `v3` audits, `privacy_pipeline` enforces zero raw-image dispatch fallback: before any image leaves for Gemini, active consent, EXIF/GPS/XMP stripping, opaque local region masking or explicit local clearance, and SHA-256 verification are required (otherwise the worker completes with `needs_review`, zero Gemini calls, and `error_code = null`). Legacy `v2` compatibility and offline evaluation remain separate.

**Docs:** [`backend/README.md`](backend/README.md) · [`apps/web/README.md`](apps/web/README.md) · [`docs/development.md`](docs/development.md) · [`docs/ai-vision-architecture.md`](docs/ai-vision-architecture.md) · [`contracts/batch-2/README.md`](contracts/batch-2/README.md) · [`contracts/batch-3/README.md`](contracts/batch-3/README.md) · [`docs/reports/batch-3-verification.md`](docs/reports/batch-3-verification.md)

### Batch 3 dealership lifecycle & rollback

New Batch 3 routes in `apps/web` (preserving Batch 1–2 `v2` compatibility and read-only legacy `review_completed`):

- **Admin:** `/admin/checklists/import` (private `.xlsx` dry-run preview & draft commit), version diff & reference privacy clearance panel on `/admin/checklists/[checklistId]/versions/[version]`, `v3` assignment selector on `/admin/audits`, and `T=0` unscorable `supersede` replacement + read-only reports/jobs on `/admin/audits/[auditId]`.
- **Dealer:** Mobile-first `CaptureWizardV3` on `/dealer/audits/[auditId]` (explicit consent grant/withdraw, bounded 20-image multi-batch `upload-intents` / `finalize`, shared-view links, manual-only guidance, single deliberate final submit).
- **Auditor:** Priority-sorted queue on `/auditor`; `PrivacyClearancePanel` (local opaque redaction masks, explicit no-mask clearance, or manual withhold), reuse candidate disposition, box suppression, approval preview (pending-as-pass guard + scoped `eligible_owners`), mandatory per-failure `task_specs[]`, and single atomic `complete-review` (`If-Match` + `Idempotency-Key`, preserving unsent edits on `412`) on `/auditor/audits/[auditId]`.
- **Cross-role:** `/tasks` & `/tasks/[taskId]` (dealer-only corrective task ownership with `ADMIN` audited `reassign-owner` recovery for stale assignments; dealer proof upload/resubmit; auditor side-by-side accept/reject; Admin strictly read-only on proof decisions), `/analytics` (IST date filters, **immutable baseline original-score tie rankings** hidden from dealers, read-only what-if simulator), `/notifications` (tenant-isolated overdue alerts swept automatically by `auditra.worker`), and `/reports` (immutable Baseline/Interim/Final private PDF snapshots).

**Zero-cost local demo & rollback:** Run with `AUDITRA_GEMINI_API_KEY=` (empty) and `AUDITRA_ANALYSIS_AUTO_DISPATCH=false` alongside `uv run python -m auditra.worker` (which executes bounded periodic overdue notification sweeps governed by `AUDITRA_WORKER_OVERDUE_SWEEP_INTERVAL_SECONDS`, or once with `--once`). For the automated isolated live stack walkthrough (unique owned `_test` database, zero Gemini key), run `python -m uv run python scripts/run_live_b3_demo.py` from `backend/`. Forward Alembic migration `20261224_0005` adds nullable `accounts.company_id`, `audits.deadline_revision`, `corrective_tasks.deadline_revision`, and `evidence_derivations` clearance provenance columns (reversible via `alembic downgrade 20261220_0004`). Hosted Vercel `~4.5 MiB` serverless payload ceilings require `upload_mode: "direct_put"` with S3-compatible storage for `10 MiB` hosted uploads. **Runtime status:** see [`docs/reports/batch-3-verification.md`](docs/reports/batch-3-verification.md) for local verification evidence alongside pending hosted staging and private evaluation prerequisites.

**Team:** Muhammad Faaiz Ansari ([@InvictusMF](https://github.com/InvictusMF), frontend) · Uchit Bhirud ([@uchitbhirud2007-boop](https://github.com/uchitbhirud2007-boop), backend & annotations) · Veer Bora ([@veerbora019-star](https://github.com/veerbora019-star), vision & evaluation). No `LICENSE` file is committed in this repository; ask maintainers via [GitHub issues](https://github.com/InvictusMF/Auditra-AI/issues) or [pull requests](https://github.com/InvictusMF/Auditra-AI/pulls) before assuming redistribution terms.
