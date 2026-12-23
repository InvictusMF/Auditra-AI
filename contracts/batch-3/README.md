# Batch 3 Canonical Integration Contract

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`
>
> **Canonical Author:** Uchit Bhirud (`@uchitbhirud2007-boop`, Issue `#20`)
> **Coordinating Issues:** `#19` Frontend & Release (`@InvictusMF`), `#21` Dealership Vision Adapter (`@veerbora019-star`)
> **Verified Repository Baseline:** `main` @ `82b2337b691277e2fccbdec3cc490c72c50da9c2` (Alembic head `20261215_0003`)
> **Budget Constraint:** INR `0` (zero paid APIs, cloud add-ons, GPUs, or automatic paid fallback)

> **Non-Approval & Non-Implementation Notice:** All schemas, endpoints, state transitions, and DTO examples in `contracts/batch-3/` are **proposed draft specifications**. Nothing here claims teammate sign-off or existing backend/frontend/vision implementation. Existing [`contracts/batch-1/`](../batch-1/) and [`contracts/batch-2/`](../batch-2/) contracts remain preserved without breaking changes.

---

## 1. Document Index

| File | Single Authoritative Concern |
|---|---|
| [`OPENAPI-DIFF.md`](OPENAPI-DIFF.md) | Versioning strategy (`v2` vs `v3`), complete endpoint inventory (Sections A–I), headers, errors, concurrency, side effects |
| [`TRANSITIONS.md`](TRANSITIONS.md) | Complete state-transition tables & invariants for all 11 Batch 3 entity lifecycles |
| [`SCORING.md`](SCORING.md) | Exact rational scoring math, rounding (`ROUND_HALF_UP`), policy-labeled grade bands, 16 test vectors, 10-step locking & idempotency |
| [`DATA-MODEL.md`](DATA-MODEL.md) | Additive PostgreSQL 18 schema extending `20261215_0003`, constraints, indexes, rollback & legacy preservation |
| [`RBAC.md`](RBAC.md) | Role authorization matrix (`ADMIN`, `AUDITOR`, `DEALER`), revocation rechecks, dealer redaction, media/PDF access |
| [`ERRORS.md`](ERRORS.md) | Structured dual error envelope, HTTP status mapping, complete Batch 3 business error code catalog |
| [`COMPATIBILITY.md`](COMPATIBILITY.md) | Legacy Batch 1–2 compatibility, WebP preservation, `complete-review` v3 guard, proxy & DTO alignment |
| [`CHECKLIST-IMPORT.md`](CHECKLIST-IMPORT.md) | Private 54-question template normalizer spec (preserving string IDs), local matrix, and synthetic 54-Q fixture contract |
| [`UPLOADS.md`](UPLOADS.md) | Multi-batch (`>20`-image) staged uploads, `10 MiB` validation, hosted signed private upload intents & all 11 boundary cases |
| [`PRIVACY.md`](PRIVACY.md) | Runtime privacy/redaction gate before any AI call, immutable originals, consent/withdrawal, SHA-256 + `dHash <= 6` reuse |
| [`VISION.md`](VISION.md) | SDK-free `auditra.vision.contracts` optional v3 extensions (`b3-v1.0`), correction-comparison rules & `manual_only` short-circuits |
| [`ANALYTICS.md`](ANALYTICS.md) | Cohort analytics formulas, `null` denominator rules, UTC/IST `Asia/Kolkata` half-open filters, repeat-fingerprint streaks & simulator |
| [`REPORTS.md`](REPORTS.md) | Server-generated baseline/interim/final PDF snapshot cache keys, audience separation, checksums & cross-surface reconciliation |
| [`ACCEPTANCE.md`](ACCEPTANCE.md) | Issue `#20` requirement-to-contract-to-test traceability & mapping of Issue `#19` `F01–F16` / `T01–T10` |
| [`HANDOFF.md`](HANDOFF.md) | Separate actionable handoffs and open confirmation questions for Faaiz (`#19`) and Veer (`#21`) |
| [`schemas/`](schemas/) | Machine-readable JSON Schema (Draft 2020-12) definitions |
| [`examples/`](examples/) | Cross-consistent canonical synthetic JSON payloads (fictional IDs only) |

---

## 2. Canonical Architectural Boundaries

1. **Deterministic Backend Authority:** Python/FastAPI and PostgreSQL own authentication, RBAC, checklist snapshotting, rational scoring, grade classification, corrective task issuance, proof verification, audit closure, history events, notifications, analytics, and PDF snapshots. Next.js (`apps/web`) never computes authoritative scores or PDFs.
2. **Advisory-Only Vision AI (`auditra.vision`):** Gemini remains strictly advisory (`advisory_only: true`) behind the standalone PostgreSQL worker (`python -m auditra.worker`). Vision never emits `N/A`, scores, grades, tasks, or approvals, and never blocks manual auditor review when credentials, quota, or external consent are absent.
3. **Budget & Scope Exclusions (INR `0`):** Zero paid cloud services, automatic paid fallback, Qwen, model downloads, fine-tuning, YOLO training, GPU provisioning, Streamlit, native mobile apps, or GPS enforcement.
4. **Immediate Authorization Recheck:** Every nested resource read/write, private image/reference/derivative download, PDF download, notification deep link, and scoped `Idempotency-Key` replay re-validates the caller's active session, role, and current outlet/audit assignment on PostgreSQL.

---

## 3. Shared Canonical Conventions & Fictional Identifiers

### Standard Fictional Example Identifiers
All documentation and [`examples/`](examples/) consistently cross-reference:
- **Company / Outlet:** `comp_demo` / `outlet_demo_01` (code `DEMO-01`, region `North`)
- **Accounts:** `usr_admin_01` (`ADMIN`), `usr_auditor_01` (`AUDITOR`), `usr_dealer_01` (`DEALER`)
- **Checklist:** `chk_demo_v3` (`version: "1.0.0"`)
- **Audit:** `aud_demo_01` (starts at `revision: 7` prior to approval, advances to `revision: 8` on baseline approval)
- **Rule IDs & Weights (`[20, 20, 15, 15, 15, 15]`, sum `100`):**
  - `r_sign` (`20`) — confirmed fail at baseline approval
  - `r_labels` (`15`) — confirmed fail at baseline approval
  - `r_demo_a` (`20`) — confirmed pass
  - `r_demo_b` (`15`) — confirmed pass
  - `r_demo_c` (`15`) — confirmed pass
  - `r_demo_d` (`15`) — confirmed pass
- **Corrective Tasks, Proof & Evidence:** `task_sign` (linked to `r_sign`, weight `20`), `task_labels` (linked to `r_labels`, weight `15`), `proof_1` (`task_sign` correction attempt), `ev_new_1` (new after-fix proof evidence)

### Standard Envelopes & Timestamps
- **Structured Error Envelope:** Preserves dual-compatible `{ "error": { "code", "message", "details", "request_id" }, "detail" }` defined in [`ERRORS.md`](ERRORS.md).
- **Pagination Envelope:** Preserves `{ "items": [], "total": int, "page": int, "page_size": int, "total_pages": int }`.
- **Timestamps & Dates:** Persist and exchange all timestamps in UTC ISO-8601 ending in `Z` (e.g., `2026-12-23T06:00:00Z`). Date filters (`date_from`, `date_to`) are interpreted as half-open intervals `[start_ist, end_ist_exclusive)` in `Asia/Kolkata` converted to UTC (see [`ANALYTICS.md`](ANALYTICS.md)).

### Project Policy Labels Pending Company Approval
The following operational constants remain **explicit project assumptions pending client/company sign-off**:
- Rule weights, severities, and `na_eligible` flags imported onto the 54-question template.
- Grade bands (`Excellent >= 90`, `Good >= 75`, `Needs improvement >= 60`, `Poor < 60`).
- Default initial, retake, and corrective-task SLA durations.
- Repeat failure rule (`2` consecutive approved audits on unchanged rule fingerprint).
