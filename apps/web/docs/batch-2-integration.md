# Batch 2 Frontend Integration & Contract Handoff (Issue #9)

- **Branch:** `feat/b2-auth-role-dashboards-ui` (branched cleanly from `main` at `47b996ead94dfdd99549c9b5b8e4f155973688b3`)
- **Primary Owner Scope:** Faaiz Ansari (`@InvictusMF`) — `apps/web/**` only
- **Related Issues:** `#9` (Frontend Auth & Role Workspaces), `#10` (Backend Auth, RBAC, Admin & Audit Lifecycle — Uchit Bhirud), `#11` (Vision AI Quality Warnings & Bounding Regions — Veer Bora)
- **Contract Status as of Verification:** `contracts/batch-2/` does not yet exist on `main`, and `#10` / `#11` have not merged to `main`. All Batch 2 frontend wire parsing and endpoint paths live behind a typed adapter layer (`src/lib/contracts-b2.ts`, `src/lib/api.ts`) so confirmed contract updates require editing only that layer.

---

## 1. Confirmed vs. Provisional Contract Matrix

### Confirmed from Batch 1 Baseline (`contracts/batch-1/`, `backend/src/auditra/`)

| Area | Confirmed Detail | Frontend Location |
|---|---|---|
| Health endpoints | `GET /health/live` & `GET /health/ready` public; `ApiStatusPanel` handles Render cold starts with bounded retry | `src/app/api/proxy/[...path]/route.ts`, `src/components/ApiStatusPanel.tsx` |
| Private media proxy | `/api/v1/evidence/{evidence_id}/file` & `/api/v1/reference-images/{id}/file` streamed binary with `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff` | `src/lib/proxy.ts`, `src/lib/evidence-validation.ts`, `src/components/shared/PrivateImage.tsx` |
| Legacy WebP viewing | Batch 1 WebP evidence remains viewable on review screens (`isSupportedDisplayMediaType`), while new Batch 2 uploads accept only `image/jpeg` and `image/png` | `src/lib/evidence-validation.ts` |
| Advisory finding contract | `advisory_only: true`, terminal states (`pending`, `processing`, `completed`, `provider_unavailable`, `failed`), outcomes (`pass`, `fail`, `insufficient_evidence`, `needs_review`), zero auto-fail behavior | `src/lib/contracts-b2.ts`, `src/lib/review-state-b2.ts` |

### Provisional / Reconciled Mappings (Requires Coordination Before Merging `#10` / `#11`)

| Topic | Frontend Provisional Behavior (`src/lib/api.ts`, `src/lib/contracts-b2.ts`) | Owner | Exact Confirmation Needed | Affected Requests & Tests to Rerun |
|---|---|---|---|---|
| **Auth cookies & CSRF error shape** | Sends `X-CSRF-Token` on non-GET `/api/v1/*` requests (excluding public `/auth/login` & `/auth/activate`). Treats `403` with `code: "CSRF_INVALID"` / CSRF detail as CSRF failure, refreshes `/auth/me` once, preserves form inputs for deliberate retry. | Uchit (`#10`) | Confirm exact cookie names (`auditra_session`, `auditra_csrf`), exact CSRF `error.code` string, and whether password rotation revokes all active browser sessions on other devices. | `POST /auth/logout`, `POST /auth/change-password`, `POST/PUT/PATCH/DELETE` mutations. Rerun `tests/api-client.test.ts` & `e2e/auth-and-admin.spec.ts`. |
| **Password policy** | UI displays server validation error inline on `/activate` and `/settings/security` without inventing conflicting hard regex rules beyond non-empty + confirmation match. | Uchit (`#10`) | Provide canonical min length / character class policy & structured `error.details` schema so helper text matches FastAPI/Pydantic exactly. | `POST /api/v1/auth/activate`, `POST /api/v1/auth/change-password`. Rerun `e2e/auth-and-admin.spec.ts`. |
| **Outlet dealer field reconciliation** | `parseOutletDto` accepts both `assigned_dealer_user_id` and `dealer_user_id` (`assigned_dealer_user_id ?? dealer_user_id ?? null`), plus optional joined `assigned_dealer_name` / `assigned_dealer_email`. Admin create/patch sends `assigned_dealer_user_id`. | Uchit (`#10`) | Confirm exact response key and PATCH payload key (`assigned_dealer_user_id` vs `dealer_user_id`). | `GET/POST /api/v1/admin/outlets`, `PATCH /api/v1/admin/outlets/{outlet_id}`. Rerun `tests/contracts-b2.test.ts` & `e2e/auth-and-admin.spec.ts`. |
| **Checklist subroutes & multipart reference upload** | Uses `/api/v1/admin/checklists`, `/api/v1/admin/checklists/{id}/versions/{ver}/rules`, `/rules/reorder`, `/publish`, `/clone`, and multipart `file` to `POST .../rules/{rule_id}/reference-image`. Accepts `PATCH .../versions/{ver}` for metadata. | Uchit (`#10`) | Confirm exact checklist version/rule subroute paths, whether rule ordering takes `{ rule_ids: string[] }`, whether `publish` needs `{}` JSON vs bodyless POST, and whether `clone` returns `{ version, ... }` or updated checklist envelope. | All routes under `/admin/checklists/**`. Rerun `e2e/auth-and-admin.spec.ts`. |
| **Audit query filters & admin mutations** | Sends `?status=&outlet_id=&auditor_id=&overdue_only=&due_from=&due_to=&page=&page_size=` on `GET /api/v1/audits`; uses `PATCH /api/v1/audits/{id}/deadline` and `POST /api/v1/audits/{id}/reassign-auditor`. | Uchit (`#10`) | Confirm query param names (`due_from`/`due_to` vs `deadline_from`/`deadline_to`), pagination defaults, and whether `overdue_only` is boolean `"true"`/`"false"`. | `/admin/audits`, `/admin/audits/[auditId]`, `/auditor`. Rerun `e2e/auth-and-admin.spec.ts`. |
| **Dealer draft, evidence replacement & N/A shapes** | Evidence uploads `multipart/form-data` (`file` + `rule_id`) to `POST /audits/{id}/evidence`. Replacement uploads new `evidence_id` then removes old `evidence_id` from `rule_evidence_map` on `PUT /audits/{id}/draft` (enforces 20-image cap via `canAddOrReplaceImage`). Supports `na_requests: [{ rule_id, reason, status? }]`. | Uchit (`#10`) | Confirm whether replacing the 20th image via `POST /audits/{id}/evidence` accepts an optional `replace_evidence_id` or relies on draft cleanup post-upload, and confirm exact `na_requests` server status values (`pending`, `accepted`, `rejected`). | `/dealer/audits/[auditId]`. Rerun `tests/submission-draft.test.ts`, `e2e/dealer-submission.spec.ts`, and `e2e/auditor-review-retakes-authz.spec.ts`. |
| **Review nesting & retake carry-forward** | `GET /audits/{id}/review` returns nested `audit`, `submissions`, `rules[]` (each with `current_submission_id`, `current_submission_version`, `current_evidence[]`, `historical_evidence[]`, `na_request`, `analysis_job`, `finding`, `current_decision`, `decision_history[]`, `retakes[]`), `can_complete_review`, `incomplete_reasons[]`. Also queries `GET /audits/{id}/history` for chronological events. | Uchit (`#10`) | Confirm exact nested shape of `/review`, whether `/history` merges into `/review`, and exact `submission_version` carried forward per untouched rule during partial retakes. | `/auditor/audits/[auditId]`, `/admin/audits/[auditId]`. Rerun `tests/review-state-b2.test.ts` & `e2e/auditor-review-retakes-authz.spec.ts`. |
| **Rejection of N/A & per-rule retake behavior** | Sends `POST /audits/{id}/rules/{rule_id}/decision` (`decision_type`, `final_outcome`, `reason`, `linked_evidence_ids`, `retake_due_at?`). Rejecting N/A sets `final_outcome: null` (non-terminal) and keeps `Request Retake` enabled unless backend moves audit directly to `retake_requested`. Multi-rule retake calls per-rule endpoint sequentially and surfaces partial failures clearly. | Uchit (`#10`) | Confirm whether `reject_na` automatically opens a retake or keeps audit `in_review` awaiting explicit `request_retake` / `manual_decision`. | `/auditor/audits/[auditId]`. Rerun `tests/review-state-b2.test.ts` & `e2e/auditor-review-retakes-authz.spec.ts`. |
| **Quality warnings & normalized bounding regions** | Expects warnings `low_resolution \| blurry \| too_dark \| too_bright \| framing_warning \| ambiguous_view` with `severity: "warning"` and `guidance`. Parses normalized `[0..1]` regions `{ evidence_id, label, x_min, y_min, x_max, y_max }`, dropping invalid/mismatched boxes individually without discarding the finding. | Veer (`#11`) | Confirm exact warning `code` enum values, whether `quality_warnings` returns identically on `POST /evidence` and `ProposedFinding`, and exact field names (`bounding_regions` vs `regions`) and confidence/metadata fields. | `AnnotatedEvidenceCanvas.tsx`, `src/lib/contracts-b2.ts`, `src/lib/bounding-overlay.ts`. Rerun `tests/contracts-b2.test.ts`, `tests/bounding-overlay.test.ts`, `e2e/auditor-review-retakes-authz.spec.ts`. |

---

## 2. Verification Summary & Artifacts

### Commands Executed (from `apps/web/`, against built `.next` & `tests/stub-upstream.mjs`)

- **Unit & Contract Tests (`npm.cmd test`):** Passed (41/41 tests across 11 suites; see exact terminal output in verification run).
- **ESLint (`npm.cmd run lint`):** Passed (`0` errors, `0` warnings).
- **TypeScript Strict Check (`npm.cmd run typecheck`):** Passed (`0` errors).
- **Production Build (`npm.cmd run build`):** Passed (`20` routes compiled cleanly).
- **Playwright Isolated E2E (`npm.cmd run test:e2e`):** Passed (`9/9` tests across Chromium Desktop, covering Scenarios 1–8 + Non-IST timezone (`America/New_York`) + `axe-core` WCAG 2.1 AA checks across `360`, `375`, `768`, `1366`, and `1920` px viewports with zero serious/critical violations and zero horizontal overflow).

### Sanitized Evidence Screenshots (Gitignored under `.playwright-artifacts/screenshots/`)

- `apps/web/.playwright-artifacts/screenshots/01-login-1366.png` — Branded two-column login at `1366px`
- `apps/web/.playwright-artifacts/screenshots/02-admin-checklist-1366.png` — Admin read-only published checklist (`chk_test_v2 v1.0.0`) with Clone/Preview controls at `1366px`
- `apps/web/.playwright-artifacts/screenshots/03-dealer-quality-warning-375.png` — Mobile dealer view at `375px` displaying non-blocking `[TOO_DARK]` quality warning and 1/20 image budget
- `apps/web/.playwright-artifacts/screenshots/04-auditor-review-1366.png` — Auditor split review workspace at `1366px` with toggleable `"Obstructing boxes"` bounding overlay, advisory card, human decision controls, and retake panel
- `apps/web/.playwright-artifacts/screenshots/04-auditor-review-1920.png` — Wide-screen auditor split workspace at `1920px`

---

## 3. Blocked & Deferred Verification Items

1. **Live Batch 2 Backend (`#10`) & Vision AI (`#11`) End-to-End Verification (Blocked — PRs unmerged):**
   - Local PostgreSQL durability across backend/worker restart, real Gemini bounding regions/quality warnings, live database migrations, and real FastAPI RBAC enforcement could not be tested live in this workspace because Batch 2 backend & vision implementations (`#10`, `#11`) are not on `main`.
2. **Hosted Vercel + Render Integration & 10 MiB Multipart Boundary (Blocked / Needs Staging Verification):**
   - Public probe before verification: `https://auditra-ai-tawny.vercel.app/status` responded HTTP `200`, whereas `https://auditra-ai-api.onrender.com/health/live` timed out after 10s (asleep or Batch 2 backend not deployed there).
   - No live accounts or destructive tests were executed against production.
   - **Important Deployment Risk:** Vercel serverless function payloads typically enforce a ~4.5 MiB body ceiling. Valid Batch 2 images between 4.5 MiB and 10 MiB (`10,485,760` bytes) routed through `/api/proxy/api/v1/audits/{id}/evidence` may be rejected by Vercel edge/runtime with `413 Payload Too Large` before hitting the Next route handler. Verify with a 9.5 MiB test JPEG/PNG once staging Render + Vercel (`BACKEND_API_BASE_URL` & `AUDITRA_TRUSTED_ORIGINS`) are wired; if rejected at the edge, coordinate a private backend-signed upload URL or direct trusted streaming endpoint without lowering the 10 MiB limit or exposing unauthenticated public storage.

---

## 4. Reproducible Steps to Complete Live Integration

1. Merge/pull backend (`#10`), vision (`#11`), and canonical `contracts/batch-2/` once teammates finalize PRs.
2. Reconcile any schema diffs in Section 1 strictly inside `apps/web/src/lib/contracts-b2.ts` and `apps/web/src/lib/api.ts`.
3. In backend `.env`, add `http://localhost:3000` and `https://auditra-ai-tawny.vercel.app` to `AUDITRA_TRUSTED_ORIGINS`.
4. Start PostgreSQL + FastAPI (`uvicorn auditra.main:app --reload`) + background worker locally (`http://localhost:8000`).
5. Set `BACKEND_API_BASE_URL=http://localhost:8000` in `apps/web/.env.local`, then run `npm.cmd run build; npm.cmd run start` in `apps/web/`.
6. Verify live Scenarios 1–9 (including PostgreSQL/worker restart durability and 10 MiB upload/download streaming) against approved local non-production test accounts, then verify the deployed Vercel + Render staging pair separately before closing `#9`.
