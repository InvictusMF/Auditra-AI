# Batch 2 Integration Contract

**Status:** Canonical Batch 2 API, authentication, storage, worker, and cross-team integration specification (`#9` Frontend, `#10` Backend, `#11` Vision AI).

> **Implementation status:** Batch 2 backend endpoints, database migrations (`20261215_0003`), private Local/S3-compatible storage, standalone worker (`python -m auditra.worker`), and the unified `VisionAnalysisService` / `assess_image_quality` integration are implemented in `backend/`. Fixture payloads in [`examples/`](examples/) remain synthetic contract examples and must stay out of production request paths.
>
> **Batch 1 preservation:** [`contracts/batch-1/`](../batch-1/) remains frozen and untouched. Existing Batch 1 routes (`/health/live`, `/health/ready`) and legacy `image/webp` evidence retrieval compatibility remain preserved alongside Batch 2.

---

## 1. Canonical Identifiers, Enums, and Pagination

### Fictional Pilot Identifiers
All Batch 2 examples extend the Batch 1 fictional retailer identifiers consistently:
- **Company:** `comp_voltra` ("Voltra Electronics Retail")
- **Outlet:** `outlet_voltra_s17` (code `VOL-S17`, "Voltra Electronics - Sector 17 Flagship")
- **Checklist:** `chk_electronics_dealer_v2` (version `1.0.0`, published; Batch 1 retains `chk_retail_compliance` `1.0.0`)
- **Audit (Batch 2 multi-rule example):** `aud_2026_12_voltra_s17_b2` (Batch 1 canonical audit remains `aud_2026_12_voltra_s17`)
- **Accounts:** `usr_admin_01` (`ADMIN`), `usr_auditor_01` (`AUDITOR`), `usr_dealer_s17` (`DEALER`)

### Shared Enums
| Enum | Canonical Values | Notes |
|---|---|---|
| `AccountRole` | `"ADMIN"`, `"AUDITOR"`, `"DEALER"` | Strictly one role per account. |
| `AccountStatus` | `"pending_activation"`, `"active"`, `"disabled"` | New admin-provisioned accounts start in `pending_activation`. |
| `OutletStatus` | `"active"`, `"archived"` | Archived outlets cannot receive new audits. |
| `ChecklistStatus` | `"draft"`, `"published"` | Published versions are strictly immutable. |
| `RuleSeverity` | `"critical"`, `"major"`, `"minor"` | Rule `weight` is an integer `>= 1`. |
| `AuditStatus` | `"assigned"`, `"in_progress"`, `"submitted"`, `"in_review"`, `"retake_requested"`, `"resubmitted"`, `"review_completed"` | `is_overdue: boolean` is ALWAYS dynamically derived, never an `AuditStatus`. |
| `ProcessingStatus` | `"pending"`, `"processing"`, `"completed"`, `"provider_unavailable"`, `"failed"` | Separate from visual outcome. |
| `ProposedOutcome` | `"pass"`, `"fail"`, `"insufficient_evidence"`, `"needs_review"` | Non-null **iff** `processing_status == "completed"`; `advisory_only` is always `true`. |
| `DecisionType` | `"confirm_ai"`, `"override_ai"`, `"manual_decision"`, `"accept_na"`, `"reject_na"`, `"request_retake"` | Human auditor actions only. |
| `FinalOutcome` | `"pass"`, `"fail"`, `"not_applicable"`, `null` | `null` for non-terminal actions (`reject_na`, `request_retake`). |
| `RetakeStatus` | `"open"`, `"resubmitted"`, `"resolved"` | Preserves full retake history. |
| `NaRequestStatus` | `"pending"`, `"accepted"`, `"rejected"` | Applicable only when `rule.na_eligible == true`. |
| `QualityWarningCode` | `"low_resolution"`, `"blurry"`, `"too_dark"`, `"too_bright"`, `"framing_warning"`, `"ambiguous_view"` | Non-blocking advisory warnings (`severity: "warning"`). |

### Standard Pagination Envelope
Paginated list endpoints return:
```json
{
  "items": [],
  "total": 0,
  "page": 1,
  "page_size": 20,
  "total_pages": 0
}
```

### Timestamps & Timezone
- All API request and response timestamps use UTC ISO-8601 (`Z`), e.g. `2026-12-14T18:10:00Z`.
- The frontend converts and displays deadlines in `IST (Asia/Kolkata)`.

---

## 2. Authentication & Session Security Contract

Batch 2 uses **server-persisted session cookies** backed by PostgreSQL (`auth_sessions`)—**never JWT**.

### Security Mechanisms
- **Password hashing:** `argon2-cffi` (Argon2id with OWASP-recommended parameters).
- **Session & activation tokens:** Generated with `secrets.token_bytes(32)` (URL-safe encoded when transmitted); only the **SHA-256 hex digest** is persisted in `auth_sessions.token_hash` or `activation_tokens.token_hash`. Raw tokens, passwords, and API keys are never persisted or logged.
- **Cookies:**
  - `auditra_session`: `HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` when served over HTTPS (`AUDITRA_COOKIE_SECURE` / request HTTPS detection).
  - `auditra_csrf`: `SameSite=Lax`, `Path=/`, `Secure` when HTTPS (readable/paired with the session; state-changing requests MUST send `X-CSRF-Token` matching the session-bound HMAC).
- **Session-bound CSRF protection:** `X-CSRF-Token` contains an HMAC-SHA256 value bound to `session_id` and server secret `AUDITRA_SESSION_SECRET`, verified against `auth_sessions.csrf_token_hash` on every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) except public authentication endpoints (`POST /api/v1/auth/login`, `POST /api/v1/auth/activate`).
- **Trusted Origin validation:** State-changing requests verify the `Origin` (or fallback `Referer` origin when `Origin` is absent in same-origin edge cases—see coordination notes) against `AUDITRA_TRUSTED_ORIGINS` (e.g., `["http://localhost:3000","https://auditra-ai-tawny.vercel.app"]`).
- **Session lifetimes & rotation:**
  - Idle expiry: **30 minutes** from `last_active_at`.
  - Absolute expiry: **12 hours** from `created_at` (`absolute_expires_at`).
  - Session rotation: Login and password change rotate/issue a new `session_id` and token pair.
- **Revocation:**
  - `POST /api/v1/auth/logout`: revokes the current session (`revoked_at`) and clears `auditra_session` / `auditra_csrf` cookies.
  - `POST /api/v1/auth/change-password`: revokes all prior active sessions for the user and issues one fresh rotated session for the active caller.
  - Disabling an account (`POST /api/v1/admin/accounts/{user_id}/disable`): immediately revokes **all** active sessions (`revoked_at`) for `user_id` so subsequent requests fail closed with `401`/`403`.
- **Rate limiting:** `POST /api/v1/auth/login` enforces failed-attempt rate limiting returning `429 Too Many Requests` (`RATE_LIMITED`).
- **Account activation:** Admin provisioning creates an account in `pending_activation` and generates a single-use activation token with **48-hour TTL**. Validation is read-only (`validate`); activation atomically sets `used_at`, Argon2id `password_hash`, and `status = "active"`.
- **Development header restriction:** `X-Auditra-User-Id` is completely rejected outside explicit local test/dev opt-in (`AUDITRA_ALLOW_DEV_HEADER_AUTH=false` default; always forbidden in `production`/`staging`).

### Authentication Endpoints

| Method & Path | Auth | Request Shape | Response Shape | Cookies / CSRF / Origin | Status & Errors | Example |
|---|---|---|---|---|---|---|
| `POST /api/v1/auth/login` | Public | `{ "email": str, "password": str }` | `{ "account": AuthAccount, "csrf_token": str }` | Sets `auditra_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`) + `auditra_csrf`; Origin validated; CSRF exempt | `200`, `401` (`INVALID_CREDENTIALS`), `403` (`ACCOUNT_DISABLED` / `ACCOUNT_PENDING_ACTIVATION`), `422`, `429` (`RATE_LIMITED`) | [`examples/auth-login.json`](examples/auth-login.json) |
| `POST /api/v1/auth/logout` | Session | `{}` or empty body | Empty body (`204 No Content`) | Clears `auditra_session` + `auditra_csrf`; **CSRF + Origin required** | `204`, `401`, `403` (`CSRF_INVALID` / `ORIGIN_UNTRUSTED`) | — |
| `GET /api/v1/auth/me` | Session | — | `{ "account": AuthAccount, "csrf_token": str }` | Reads `auditra_session`, updates `last_active_at`; CSRF exempt (`GET`) | `200`, `401` (`SESSION_EXPIRED` / `UNAUTHENTICATED`) | [`examples/auth-me.json`](examples/auth-me.json) |
| `POST /api/v1/auth/change-password` | Session | `{ "current_password": str, "new_password": str }` | `{ "account": AuthAccount, "csrf_token": str }` | Rotates session & updates cookies; **CSRF + Origin required** | `200`, `400`, `401` (`INVALID_CREDENTIALS`), `403`, `422` | [`examples/auth-login.json`](examples/auth-login.json) |
| `GET /api/v1/auth/activate/validate` | Public | Query `?token=<raw_token>` | `{ "valid": true, "email": str, "full_name": str, "expires_at": iso8601, "password_policy": str \| null }` | No session required; does **not** consume token | `200`, `400` (`TOKEN_INVALID`), `410` (`TOKEN_EXPIRED` / `TOKEN_ALREADY_USED`) | — |
| `POST /api/v1/auth/activate` | Public | `{ "token": str, "password": str }` | `{ "activated": true }` | Consumes token atomically; Origin validated; CSRF exempt | `200`, `400`, `410` (`TOKEN_EXPIRED` / `TOKEN_ALREADY_USED`), `422` | — |

> **Coordination note (`#9` ↔ `#10` — Provisional details):**
> - Exact password complexity rules (minimum length / character requirements) and `password_policy` display string remain provisional pending Phase 2 backend validation alignment; `apps/web` accepts server `422` `error.details` dynamically.
> - Confirm exact CSRF error code (`CSRF_INVALID`) and Origin error code (`ORIGIN_UNTRUSTED`); `apps/web` matches `code` containing `CSRF` or `detail` containing `csrf`.

---

## 3. Role-Based Authorization (RBAC) Matrix

Exactly three roles exist: `ADMIN`, `AUDITOR`, `DEALER`.

| Capability | `ADMIN` | `AUDITOR` | `DEALER` |
|---|---|---|---|
| Manage accounts, outlets, checklist versions | **Allow** | `403` | `403` |
| Assign audits, revise deadlines, reassign auditors | **Allow** | `403` | `403` |
| List/read audits & chronological `/history` | **Allow (all)** | **Allow (assigned audits only)** | **Allow (assigned outlet audits only)** |
| Read `/review` workspace (read-only oversight vs action) | **Allow (read-only)** | **Allow (assigned audits only)** | `403` |
| Read private `/evidence/{id}/file` & `/reference-images/{id}/file` | **Allow** | **Allow (assigned audits; ref images if on checklist)** | **Allow (assigned outlet audits & ref images)** |
| Save draft, upload evidence, submit audit / retake | `403` | `403` | **Allow (assigned outlet audits only)** |
| Read `GET .../finding` (unapproved AI finding) | **Allow** | **Allow (assigned audits only)** | `403` (`FORBIDDEN`) |
| See AI findings / restricted auditor notes in `GET /audits/{id}` | Yes (via `/review`) | Yes (via `/review`) | **Hidden**; receives only `approved_outcomes` + `summary_note` once `status == "review_completed"` |
| Record `POST .../decision` or `POST .../complete-review` | `403` | **Allow (assigned audits only)** | `403` |

### Critical Authorization Invariants
1. **Immediate revocation on reassignment:** When an admin executes `POST /api/v1/audits/{audit_id}/reassign-auditor`, the previously assigned auditor's access to `GET /audits/{audit_id}`, `/review`, `/finding`, `/history`, `/decision`, `/complete-review`, and `/evidence/{evidence_id}/file` is **immediately revoked (`403 Forbidden`)** on the very next request.
2. **Batch 1 route hardening:** Legacy `POST /api/v1/audits/{audit_id}/rules/{rule_id}/evidence` and `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding` must enforce the same Batch 2 session authentication and RBAC rules (`DEALER` forbidden from `GET .../finding`, `ADMIN` and `AUDITOR` forbidden from dealer uploads) so no Batch 1 route can serve as an authorization bypass.

---

## 4. Administrative API Contract

All `/api/v1/admin/*` endpoints require an active `ADMIN` session (plus `X-CSRF-Token` and trusted `Origin` on mutations).

### Operational Overview
- `GET /api/v1/admin/overview` -> `200 OK`:
  ```json
  {
    "total_outlets": 4,
    "total_assigned_audits": 12,
    "pending_submissions": 3,
    "awaiting_review": 5,
    "overdue_audits": 2,
    "recent_activity": []
  }
  ```

### Account Management
- `GET /api/v1/admin/accounts?page=1&page_size=20&search=&role=&status=` -> `200 OK` (`PaginatedResponse<AuthAccount>`)
- `POST /api/v1/admin/accounts` -> `201 Created` ([`examples/admin-account.json`](examples/admin-account.json))
  - Request: `{ "email": str, "full_name": str, "role": AccountRole, "outlet_id": str | null }`
  - Rules: Email normalized to lowercase + trimmed; unique email (`409 DUPLICATE_EMAIL`); `outlet_id` permitted only for `DEALER` accounts.
- `GET /api/v1/admin/accounts/{user_id}` -> `200 OK` (`AuthAccount`)
- `PATCH /api/v1/admin/accounts/{user_id}` -> `200 OK` (`AuthAccount`; updates `full_name` and/or dealer `outlet_id`)
- `POST /api/v1/admin/accounts/{user_id}/disable` -> `200 OK` (`AuthAccount`, sets `status="disabled"`, `disabled_at`, revokes all active sessions)
- `POST /api/v1/admin/accounts/{user_id}/enable` -> `200 OK` (`AuthAccount`)
- `POST /api/v1/admin/accounts/{user_id}/reissue-activation` -> `200 OK` (`{ "activation_url": str, "expires_at": iso8601 }`; invalidates prior unused activation tokens and issues a fresh 48h token)

### Outlet Management
- `GET /api/v1/admin/outlets?page=1&page_size=20&search=&status=&region=` -> `200 OK` (`PaginatedResponse<OutletDto>`)
- `POST /api/v1/admin/outlets` -> `201 Created` ([`examples/outlet.json`](examples/outlet.json))
  - Request: `{ "code": str, "name": str, "city": str | null, "region": str | null, "assigned_dealer_user_id": str | null }`
  - Rules: `code` normalized to uppercase + unique (`409 DUPLICATE_OUTLET_CODE`); `assigned_dealer_user_id`, when provided, must reference a `DEALER` account.
- `GET /api/v1/admin/outlets/{outlet_id}` -> `200 OK` (`OutletDto`)
- `PATCH /api/v1/admin/outlets/{outlet_id}` -> `200 OK` (`OutletDto`)
- `POST /api/v1/admin/outlets/{outlet_id}/archive` -> `200 OK` (`OutletDto`, request `{ "reason": str? }`)
  - Rejects archival with `409 OUTLET_HAS_ACTIVE_WORK` if any audit for that outlet has `status != "review_completed"`.

> **Coordination note (`#9` ↔ `#10` — Outlet dealer field):**
> - Canonical key is `assigned_dealer_user_id` (matching existing `outlets.assigned_dealer_user_id` column and `apps/web` create/patch payloads). `apps/web` also tolerates a legacy `dealer_user_id` alias on read.

### Checklist & Reference Image Management
Issue `#10` summarizes checklist management under `/api/v1/admin/checklists...`. Aligned with merged frontend `#9` (`apps/web/src/lib/api.ts`), the concrete subroutes are:
- `GET /api/v1/admin/checklists?page=1&page_size=20&search=` -> `200 OK` (`PaginatedResponse<ChecklistDto>`)
- `POST /api/v1/admin/checklists` -> `201 Created` (`ChecklistVersionDto`, creates a `draft` checklist version)
- `GET /api/v1/admin/checklists/{checklist_id}/versions/{version}` -> `200 OK` ([`examples/checklist-version.json`](examples/checklist-version.json))
- `PATCH /api/v1/admin/checklists/{checklist_id}/versions/{version}` -> `200 OK` (updates draft `title`, `description`; `409 CHECKLIST_IMMUTABLE` if `published`)
- `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/rules` -> `201 Created` (`ChecklistRuleDto`; `weight >= 1`, `severity` in `critical|major|minor`)
- `PATCH /api/v1/admin/checklists/{checklist_id}/versions/{version}/rules/{rule_id}` -> `200 OK` (`ChecklistRuleDto`; `409 CHECKLIST_IMMUTABLE` if `published`)
- `DELETE /api/v1/admin/checklists/{checklist_id}/versions/{version}/rules/{rule_id}` -> `204 No Content` (`409 CHECKLIST_IMMUTABLE` if `published`)
- `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/rules/reorder` *(provisional subroute from `apps/web/docs/batch-2-integration.md`)* -> `200 OK` (`{ "rule_ids": [...] }`)
- `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/rules/{rule_id}/reference-image` -> `200` or `201` (`{ "reference_image_id": str }`; accepts `multipart/form-data` JPEG/PNG `<= 10 MiB`, validates bytes via Pillow, stores privately)
- `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/publish` -> `200 OK` (`ChecklistVersionDto`; validates `>= 1` rule and valid `reference_image_id` whenever `reference_image_required == true`, else `409 CHECKLIST_VALIDATION_FAILED`; freezes version immutably)
- `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/clone` -> `201 Created` (`ChecklistVersionDto`; request `{ "new_version": str }`, clones rules & reference image links into a new `draft` version)

> **Coordination note (`#9` ↔ `#10` — Provisional checklist subroute details):**
> - Exact checklist subroute paths above match merged `apps/web/src/lib/api.ts` and are marked **provisional** pending backend Phase 2 implementation (`POST .../publish` accepts `{}` body; `POST .../clone` returns `201` `ChecklistVersionDto`; `POST .../rules/reorder` remains optional/provisional).

---

## 5. Audit Management & Lifecycle Contract

### Endpoints
- `GET /api/v1/audits` -> `200 OK` (`PaginatedResponse<AuditSummaryDto>`). Query filters: `status`, `outlet_id`, `auditor_id`, `overdue_only` (`true`/`false`), `due_after`, `due_before`, `search`, `page`, `page_size`. Scoped server-side by caller role.
- `POST /api/v1/audits` (`ADMIN` only) -> `201 Created` ([`examples/audit-assignment.json`](examples/audit-assignment.json))
  - Request: `{ "outlet_id": str, "checklist_id": str, "checklist_version": str, "assigned_auditor_user_id": str, "due_at": iso8601 }`
  - Preconditions: Outlet is `active`; checklist version is `published`; auditor account has `role == "AUDITOR"` and `status == "active"`; `assigned_auditor_user_id != outlet.assigned_dealer_user_id` (`409` / `422` separation of duties); `due_at` is in the future.
  - Snapshotting: Copies all checklist rule definitions (`title_snapshot`, `category_snapshot`, `criterion_snapshot`, `required_view_snapshot`, `weight_snapshot`, `severity_snapshot`, `na_eligible_snapshot`, `reference_image_id_snapshot`) into `audit_rules` so later checklist versions never mutate existing audits.
- `GET /api/v1/audits/{audit_id}` -> `200 OK` ([`examples/audit-detail.json`](examples/audit-detail.json)). Redacts unapproved AI findings and internal auditor notes for `DEALER`; exposes `approved_outcomes` and `summary_note` to `DEALER` only when `status == "review_completed"`.
- `PATCH /api/v1/audits/{audit_id}/deadline` (`ADMIN` only) -> `200 OK` (`AuditDetailDto`). Request: `{ "due_at": iso8601, "reason": str }` (non-empty `reason`). Appends immutable `deadline_revised` event preserving previous deadline.
- `POST /api/v1/audits/{audit_id}/reassign-auditor` (`ADMIN` only) -> `200 OK` (`AuditDetailDto`). Request: `{ "assigned_auditor_user_id": str, "reason": str }` (non-empty `reason`). Enforces active `AUDITOR` != outlet dealer, immediately revokes previous auditor access, and appends `auditor_reassigned` event.
- `GET /api/v1/audits/{audit_id}/history` -> `200 OK` ([`examples/audit-history.json`](examples/audit-history.json)). Returns `{ "events": AuditEventDto[] }` in chronological order with actor attribution (`actor_user_id`, `actor_name`, `actor_role`) and immutable payloads.

### Lifecycle State Machine (`AuditStatus`)

| From Status | Permitted Next Status | Triggering Action & Actor |
|---|---|---|
| `assigned` | `in_progress` | Assigned `DEALER` saves draft (`PUT /draft`) or uploads draft evidence |
| `assigned` | `submitted` | Assigned `DEALER` submits initial submission (`POST /submissions`) |
| `in_progress` | `submitted` | Assigned `DEALER` submits initial submission (`POST /submissions`) |
| `submitted` | `in_review` | Assigned `AUDITOR` opens/records first review action |
| `submitted` | `retake_requested` | Assigned `AUDITOR` issues `request_retake` decision |
| `submitted` | `review_completed` | Assigned `AUDITOR` completes review (`POST /complete-review`) with all rules decided and 0 open retakes |
| `in_review` | `retake_requested` | Assigned `AUDITOR` issues `request_retake` decision |
| `in_review` | `review_completed` | Assigned `AUDITOR` completes review (`POST /complete-review`) with all rules decided and 0 open retakes |
| `retake_requested` | `resubmitted` | Assigned `DEALER` submits replacement evidence (`POST /submissions` with `submission_type="retake"`) |
| `resubmitted` | `in_review` | Assigned `AUDITOR` records follow-up decision |
| `resubmitted` | `retake_requested` | Assigned `AUDITOR` issues another `request_retake` |
| `resubmitted` | `review_completed` | Assigned `AUDITOR` completes review (`POST /complete-review`) with all rules decided and 0 open retakes |

### Derived `is_overdue` Rule
`is_overdue` is computed dynamically at read time and is **never** stored as an `AuditStatus`:
```text
is_overdue = (status IN {"assigned", "in_progress", "retake_requested"})
             AND (now_utc > COALESCE(active_retake_due_at, due_at))
```

> **Coordination note (`#9` ↔ `#10` — Query parameter names):**
> - Merged `apps/web/src/lib/api.ts` sends `due_after` and `due_before` (whereas `apps/web/docs/batch-2-integration.md` mentioned `due_from`/`due_to` in prose). Phase 2 backend will support `due_after` / `due_before` (and optionally document/verify `overdue_only` boolean parsing).

---

## 6. Dealer Draft, Multi-View Evidence, and Submission Contract

### Endpoints
- `GET /api/v1/audits/{audit_id}/draft` (Assigned `DEALER`) -> `200 OK` ([`examples/draft-submission.json`](examples/draft-submission.json))
- `PUT /api/v1/audits/{audit_id}/draft` (Assigned `DEALER`) -> `200 OK` ([`examples/draft-submission.json`](examples/draft-submission.json))
  - Request: `{ "rule_evidence_map": { "<rule_id>": ["<evidence_id>", ...] }, "na_requests": [{ "rule_id": str, "reason": str }] }`
  - Enforces max `20` unique `evidence_id`s across the submission, validates rule eligibility for `na_requests` (`rule.na_eligible == true`), and preserves draft state across browser refreshes.
- `POST /api/v1/audits/{audit_id}/evidence` (Assigned `DEALER`) -> `201 Created` ([`examples/uploaded-evidence.json`](examples/uploaded-evidence.json))
  - Request: `multipart/form-data` with fields `file` (binary) and `rule_id` (string).
  - Validation:
    - **Batch 2 allowed upload formats:** `image/jpeg` and `image/png` ONLY (`415 Unsupported Media Type` on WebP/GIF/other formats or MIME mismatch).
    - **Size limit:** Maximum `10,485,760` bytes (**10 MiB**) per image (`413 Payload Too Large`).
    - **Pixel/dimension bounds:** Validated via Pillow (`verify()` + `load()`), positive width/height, `width * height <= 25,000,000` pixels (`413`), single static frame (`415` if animated), non-corrupt (`400` if empty/truncated).
    - **Submission cap:** Maximum `20` unique images per submission (`409 SUBMISSION_IMAGE_LIMIT_EXCEEDED`).
    - **Integrity & quality:** Computes `sha256_hex`, runs local quality assessor (`#11`) to return non-blocking `quality_warnings`, stores via `StorageBackend`.
    - **Replacement semantics:** Uploading a replacement image preserves the previous valid evidence until the replacement upload and draft update succeed; all prior submitted versions remain permanently preserved.
- `POST /api/v1/audits/{audit_id}/submissions` (Assigned `DEALER`) -> `202 Accepted` ([`examples/submitted-audit.json`](examples/submitted-audit.json))
  - Request: `{ "idempotency_key": str, "submission_type": "initial" | "retake" }`
  - Atomic behavior under `SELECT ... FOR UPDATE` on `audits`:
    - Idempotent replay with matching `idempotency_key` returns the existing `SubmissionReceiptDto` without duplicating jobs.
    - Verifies all required rules (or all open retake rules when `submission_type == "retake"`) have valid mapped evidence or a valid eligible N/A request (`422` if incomplete).
    - Freezes `submissions` row (incrementing `submission_version`) + `submission_evidence` manifest.
    - Enqueues durable `analysis_jobs` in the **same database transaction** for applicable rules with mapped evidence.
    - Transitions `audits.status` to `"submitted"` (initial) or `"resubmitted"` (retake), marks resolved retakes, and appends `audit_events`.
- `GET /api/v1/evidence/{evidence_id}/file` (`ADMIN`, assigned `DEALER`, assigned `AUDITOR`) -> `200 OK` binary stream
  - **Legacy Batch 1 compatibility:** Continues serving historical Batch 1 `image/webp` rows safely.
  - **Required security headers:** `Cache-Control: private, no-store`, `Pragma: no-cache`, `X-Content-Type-Options: nosniff`. Public static URLs are strictly forbidden.
- `GET /api/v1/reference-images/{reference_image_id}/file` (`ADMIN`, assigned `DEALER`, assigned `AUDITOR`) -> `200 OK` binary stream with the same `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff` headers.

See [`examples/required-views.json`](examples/required-views.json) for the multi-view rule checklist configuration consumed by dealer clients.

> **Coordination note (`#9` ↔ `#10` — 20th-image replacement & Vercel payload ceiling):**
> - Confirm whether `POST /api/v1/audits/{audit_id}/evidence` should accept an optional `replace_evidence_id` form field so replacing the 20th image in a full draft does not trip the 20-image cap before `PUT /draft` removes the old ID.
> - Flagged by `#9`: Vercel serverless functions enforce a ~4.5 MiB body limit; live staging tests must verify 4.5–10 MiB uploads through `/api/proxy` or coordinate a direct private upload path if Vercel rejects >4.5 MiB at the edge.

---

## 7. Durable Private Storage Contract

Batch 2 introduces a pluggable `StorageBackend` protocol in `backend/src/auditra/services/storage.py`:

- **`LocalEvidenceStorage`:**
  - Development/single-disk default (`AUDITRA_STORAGE_BACKEND=local`).
  - Validates opaque storage keys (`^[A-Za-z0-9_-]+\.(jpg|png|webp)$` or scoped opaque prefixes without `..`/symlinks).
  - Atomic write pattern: write temp file -> `flush()` -> `os.fsync()` -> `os.replace()`.
  - Path-traversal and symlink-escape protection (`resolve_safe_path`).
- **`S3CompatibleEvidenceStorage`:**
  - Production durable object storage (`AUDITRA_STORAGE_BACKEND=s3`) using `boto3` configured via environment variables (`AUDITRA_S3_ENDPOINT_URL`, `AUDITRA_S3_BUCKET`, `AUDITRA_S3_REGION`, `AUDITRA_S3_ACCESS_KEY_ID`, `AUDITRA_S3_SECRET_ACCESS_KEY`).
  - **Private objects only:** Zero public ACLs, zero public bucket URLs, zero presigned public exposure—all media streams through authenticated FastAPI endpoints (`/api/v1/evidence/{id}/file`, `/api/v1/reference-images/{id}/file`).
- **Integrity & cleanup:**
  - Computes and verifies `sha256_hex` and `byte_size` on persistence and worker read.
  - Failed DB commits clean up newly written storage objects without deleting historical versions.
  - Reference images use the same private storage guarantees.

---

## 8. Analysis Jobs & Standalone Worker Contract

Batch 2 decouples Vision AI execution from FastAPI web requests into a standalone Python worker:
- **Worker entrypoint:** `uv run python -m auditra.worker` (continuous polling) or `uv run python -m auditra.worker --once` (drain eligible jobs and exit). Default analyzer wiring routes through `auditra.vision.service.VisionAnalysisService` (`auditra.services.vision_boundary.build_default_vision_service`).
- **No external broker:** Uses PostgreSQL `analysis_jobs`—no Celery, Redis, or RabbitMQ.
- **Transactional creation:** `POST /api/v1/audits/{audit_id}/submissions` creates `analysis_jobs` rows (`status="pending"`, `attempt_count=0`, `max_attempts=3`) in the same DB transaction as `submissions`.
- **Claiming & lease recovery:**
  - Worker polls using PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` for rows where `status = 'pending'` (and `next_retry_at IS NULL OR next_retry_at <= now_utc`) OR expired leases (`status = 'processing' AND lease_expires_at <= now_utc`).
  - Sets unique `claim_token`, `lease_expires_at`, increments `attempt_count`, and releases DB locks before calling the Vision analyzer.
- **Worker fencing & stale-submission protection:**
  - Conditional persistence checks `WHERE job_id = :job_id AND status = 'processing' AND claim_token = :claim_token`.
  - Findings are bound strictly to `(job_id, submission_id, submission_version, audit_id, rule_id)` so an older slow job completing after a newer `submission_version` exists **never** overwrites the newer submission's current finding.
  - Persisted `analysis_findings` rows are immutable once terminal.
- **Single retry owner & exact taxonomy:**
  - The standalone worker (`services/jobs.py`) is the **sole retry owner**. `VisionAnalysisService` / `GeminiVisionAnalyzer` performs **zero** internal retries.
  - **Retry budget:** `max_attempts = 3` (at most **2 retries**) with bounded backoff (`next_retry_at`).

| Classification | `processing_status` | `retryable` | Canonical `error_code` Values | Worker Action |
|---|---|---|---|---|
| Transient provider errors | `provider_unavailable` | `true` | `timeout`, `network_error`, `rate_limited`, `service_unavailable` | Retry with backoff if `attempt_count < max_attempts` (max 2 retries); else persist terminal `provider_unavailable`. |
| Terminal provider errors | `provider_unavailable` | `false` | `quota_exhausted`, `auth_error`, `missing_credentials`, `unsupported_model` | **Halt immediately** (0 further retries); persist terminal `provider_unavailable` (`proposed_outcome=null`). |
| Terminal processing/output errors | `failed` | `false` | `empty_output`, `malformed_json`, `schema_validation_failed`, `invalid_evidence_ref`, `invalid_image`, `missing_reference_image`, `internal_error` | **Halt immediately** (0 further retries); persist terminal `failed` (`proposed_outcome=null`). |

See [`examples/analysis-job.json`](examples/analysis-job.json).

---

## 9. Vision AI Integration Contract (`#11` Coordination)

> **Ownership & integration:** `backend/src/auditra/vision/**` is owned by Veer Bora (`#11`), with worker/API boundary wiring in `backend/src/auditra/services/vision_boundary.py`. Issue `#11` dataset collection and live evaluation remain open; all active Python contract models are unified on `auditra.vision.contracts`.

### Interface Status Matrix

| Symbol / Function | Status | Contract Summary |
|---|---|---|
| `AnalysisRequest`, `ProposedFinding`, `ProcessingStatus`, `ProposedOutcome`, `VisionAnalyzer` | **Implemented (Batch 1)** | Defined in `backend/src/auditra/vision/contracts.py`; zero FastAPI/SQLAlchemy/storage/SDK imports. Preserved for Batch 1 compatibility. |
| `QualityWarningCode`, `QualityWarning` | **Implemented & Unified** | `code` in `{low_resolution, blurry, too_dark, too_bright, framing_warning, ambiguous_view}`, `severity: "warning"`, `guidance: str` (1..240 chars). |
| `assess_image_quality(image_bytes, media_type, max_image_pixels=...)` | **Implemented & Wired** | Defined in `backend/src/auditra/vision/quality.py`; returns `list[QualityWarning]` and raises `UnreadableImageError` on corrupt/spoofed images. Wired as the default upload assessor in `main.py` / `api/audits.py` and in `VisionAnalysisService`. |
| `BoundingRegion` | **Implemented & Unified** | `{ evidence_id, label, x_min, y_min, x_max, y_max }` with normalized `[0.0, 1.0]` coordinates (`0 <= x_min < x_max <= 1`, `0 <= y_min < y_max <= 1`). Invalid or absent-object regions are suppressed without discarding valid observations. |
| `EvidenceInput`, `ReferenceImageInput`, `AnalysisJobInput` | **Implemented & Unified** | `AnalysisJobInput` carries `job_id`, `audit_id`, `submission_id`, `submission_version`, `rule_id`, `rule_version`, `rule_category`, `rule_criterion`, `required_view`, `na_eligible`, `evidence_items: list[EvidenceInput]`, `reference_image: ReferenceImageInput | None`, `reference_image_required: bool`, `prompt_version`, `model_name`. Worker (`services/jobs.py`) enforces nonempty authorized `evidence_items`. |
| `ProposedFindingV2`, `TokenUsage`, `AnalysisJobResult` | **Implemented & Unified** | `AnalysisJobResult` wraps `finding: ProposedFindingV2` (`advisory_only: true`, `bounding_regions`, `quality_warnings`, `model_name`, `prompt_version`, `completed_at`) plus `error_code: str | None`, `retryable: bool`, `latency_ms: int | None`, `token_usage: TokenUsage | None`. |
| `MultiRuleVisionService` / `VisionAnalysisService` | **Implemented & Wired** | Canonical `MultiRuleVisionService` protocol in `vision/contracts.py` implemented by `VisionAnalysisService.analyze_job(job: AnalysisJobInput) -> AnalysisJobResult`; wired as the default analyzer in `worker.py` and `services/jobs.py`. |

### Vision Invariants
1. **Advisory-only:** Every finding enforces `advisory_only == true`; AI never approves, rejects, or closes an audit.
2. **Failure safety:** Provider or processing errors (`provider_unavailable` / `failed`) **never** mark compliance as failed; manual auditor review remains available.
3. **Zero analyzer retries:** Neither `GeminiVisionAnalyzer` nor `VisionAnalysisService` / `MultiRuleVisionAnalyzer` retries Gemini calls internally.
4. **Authorized bytes only:** Worker loads and SHA-256-verifies only the authorized `evidence_items` bound to the `rule_id` in the submission manifest plus optional `reference_image`.

See [`examples/proposed-finding.json`](examples/proposed-finding.json), [`VISION.md`](VISION.md) (Batch 2 Vision AI schemas, error taxonomy, and examples), and [`COMPATIBILITY.md`](COMPATIBILITY.md) (Python-to-frontend DTO audit).

---

## 10. Human Review & Retake Contract

### Endpoints
- `GET /api/v1/audits/{audit_id}/review` (Assigned `AUDITOR`; read-only for `ADMIN`; `403` for `DEALER`) -> `200 OK`
  - Returns `{ "audit": AuditDetailDto, "submissions": AuditorSubmissionVersionDto[], "rules": AuditorReviewRuleDto[], "can_complete_review": bool, "incomplete_reasons": string[] }`.
  - Each `AuditorReviewRuleDto` provides `rule`, `current_submission_id`, `current_submission_version`, `current_evidence[]`, `historical_evidence[]`, `na_request`, `analysis_job`, `finding`, `current_decision`, `decision_history[]`, `retakes[]`.
- `GET /api/v1/audits/{audit_id}/rules/{rule_id}/finding` (Assigned `AUDITOR`, `ADMIN`; `403` for `DEALER`) -> `200 OK` ([`examples/proposed-finding.json`](examples/proposed-finding.json))
- `POST /api/v1/audits/{audit_id}/rules/{rule_id}/decision` (Assigned `AUDITOR` only) -> `200 OK` ([`examples/human-decision.json`](examples/human-decision.json))
  - Request: `{ "decision_type": DecisionType, "final_outcome": FinalOutcome | null, "reason": str, "linked_evidence_ids": string[], "retake_due_at": iso8601 | null }`
  - Rules:
    - `confirm_ai`: requires completed AI `pass` or `fail` finding; sets matching `final_outcome`.
    - `override_ai`: requires non-empty `reason`; sets auditor's `final_outcome` (`pass`/`fail`).
    - `manual_decision`: available **even when AI is `pending`, `processing`, `provider_unavailable`, `failed`, `insufficient_evidence`, or `needs_review`**; sets `pass`/`fail`.
    - `accept_na`: requires `rule.na_eligible == true`, pending N/A request, and non-empty `reason`; sets `final_outcome = "not_applicable"`.
    - `reject_na`: requires non-empty `reason`; sets `final_outcome = null` (non-terminal; rule still requires `manual_decision` or `request_retake`).
    - `request_retake`: requires non-empty `reason` and future `retake_due_at`; creates [`examples/retake-request.json`](examples/retake-request.json) (`status="open"`), updates `audits.status = "retake_requested"` and `active_retake_due_at`.
  - AI findings remain **100% immutable** and never auto-convert into `human_review_decisions`. Prior decisions remain preserved in `decision_history` (`is_current=false`).
- `POST /api/v1/audits/{audit_id}/complete-review` (Assigned `AUDITOR` only) -> `200 OK` (`{ "status": "review_completed" }`)
  - Request: `{ "summary_note": str? }`
  - Preconditions (`409` if violated): Every rule has a terminal current human decision (`final_outcome IN {"pass", "fail", "not_applicable"}`) AND zero open retake requests (`status == "open"`).
  - Out of scope: Weighted compliance score calculation and PDF report generation.

> **Coordination note (`#9` ↔ `#10` — `reject_na` transition & partial retakes):**
> - Confirm with `#9` that `reject_na` keeps `audits.status = "in_review"` (non-terminal `final_outcome: null`) awaiting explicit `request_retake` or `manual_decision` rather than auto-opening a retake.
> - Confirm retake carry-forward semantics on `GET /review`: untouched rules from `submission_version = 1` retain their v1 evidence and decisions while retaken rules advance to `submission_version = 2`.

---

## 11. Canonical Error Contract

All error responses use the dual-compatible envelope combining structured `error` metadata with top-level `detail` (`apps/web` `parseStructuredApiError` compatibility):

```json
{
  "error": {
    "code": "OUTLET_HAS_ACTIVE_WORK",
    "message": "Outlet cannot be archived while audits remain incomplete.",
    "details": null,
    "request_id": "req_7c1d2e3f4a5b"
  },
  "detail": "Outlet cannot be archived while audits remain incomplete."
}
```

See [`examples/api-error.json`](examples/api-error.json).

### Standard HTTP Status Codes & Business Error Codes
| HTTP Status | Canonical `error.code` Examples | Meaning |
|---|---|---|
| `400` | `INVALID_IMAGE`, `TOKEN_INVALID`, `BAD_REQUEST` | Empty/corrupt image or malformed activation token |
| `401` | `UNAUTHENTICATED`, `INVALID_CREDENTIALS`, `SESSION_EXPIRED` | Missing, expired, or invalid credentials/session |
| `403` | `FORBIDDEN`, `CSRF_INVALID`, `ORIGIN_UNTRUSTED`, `ACCOUNT_DISABLED`, `ACCOUNT_PENDING_ACTIVATION` | Role/outlet/reassignment restriction, CSRF/Origin failure, or inactive account |
| `404` | `NOT_FOUND` | Missing audit, rule, outlet, account, evidence, reference image, or finding |
| `409` | `DUPLICATE_EMAIL`, `DUPLICATE_OUTLET_CODE`, `OUTLET_HAS_ACTIVE_WORK`, `CHECKLIST_IMMUTABLE`, `CHECKLIST_VALIDATION_FAILED`, `INVALID_STATE_TRANSITION`, `SUBMISSION_IMAGE_LIMIT_EXCEEDED`, `REVIEW_INCOMPLETE`, `CONFLICT` | Uniqueness or workflow state conflict |
| `410` | `TOKEN_EXPIRED`, `TOKEN_ALREADY_USED` | Expired or already-consumed activation link |
| `413` | `PAYLOAD_TOO_LARGE` | Exceeds 10 MiB (`10,485,760` B) or 25 MP (`25,000,000` px) |
| `415` | `UNSUPPORTED_MEDIA_TYPE` | Non-JPEG/PNG Batch 2 upload, animated image, or MIME mismatch |
| `422` | `VALIDATION_ERROR`, `SUBMISSION_INCOMPLETE` | Schema/input validation error or missing required views/N/A reasons |
| `429` | `RATE_LIMITED` | Login rate-limit exceeded |
| `503` | `SERVICE_UNAVAILABLE`, `STORAGE_UNAVAILABLE` | PostgreSQL or storage backend temporarily unavailable |

---

## 12. Frontend Integration Handoff (`#9` Alignment)

Faaiz Ansari's Batch 2 frontend (`apps/web/`, merged via PR `#12`) integrates through a Next.js same-origin proxy (`/api/proxy/[...path]`, implemented in `apps/web/src/app/api/proxy/[...path]/route.ts` and `apps/web/src/lib/proxy.ts`):
- **Allowed upstream paths:** `/health/live`, `/health/ready`, `/api/v1/auth/*`, `/api/v1/admin/*`, `/api/v1/audits/*`, `/api/v1/evidence/*`, `/api/v1/reference-images/*`.
- **Cookie & CSRF forwarding:** Proxy forwards only `auditra_session` and `auditra_csrf` cookies upstream, strips `Domain=` from upstream `Set-Cookie` headers for host-only same-origin compatibility, propagates separate `Set-Cookie` headers, forwards `X-CSRF-Token` (stored strictly in React memory—never `localStorage`/`sessionStorage`), and refreshes `/api/v1/auth/me` once on CSRF mismatch.
- **Origin & redirect safety:** Proxy forwards `Origin` to FastAPI (`AUDITRA_TRUSTED_ORIGINS` must include `http://localhost:3000` locally and `https://auditra-ai-tawny.vercel.app` in hosted production) and blocks upstream `3xx` redirects (`502 UPSTREAM_REDIRECT_BLOCKED`).
- **Private media streaming:** Proxy preserves `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`; frontend renders private evidence & reference images via authenticated `fetch` -> `Blob` -> `URL.createObjectURL(...)`.
- **Reconciled & locally verified (`#9` ↔ `#10` via live Next.js + FastAPI Playwright integration):**
  - `apps/web/src/lib/api.ts` and backend routes match on `due_after`/`due_before`/`overdue_only` audit filters, `CSRF_INVALID` / `ORIGIN_UNTRUSTED` error codes, `assigned_dealer_user_id` outlet mapping, `ChecklistVersionDto` clone response, sequential multi-rule `request_retake` calls while already in `retake_requested`, `replace_evidence_id` draft replacement, `reject_na` non-terminal behavior (`in_review`), and retake carry-forward across submission versions.
- **Remaining unresolved / staging items:**
  1. Hosted Vercel `~4.5 MiB` serverless payload ceiling against valid `4.5–10 MiB` multipart uploads on `/api/proxy` (verified locally up to `9.16 MiB`; hosted staging still pending).
  2. Hosted `AUDITRA_TRUSTED_ORIGINS` + `BACKEND_API_BASE_URL` wiring between Vercel and Render, plus running the standalone Render `auditra.worker` service alongside the API service.
  3. Issue `#11` real/staged dataset collection (`6` synthetic `dev/` images + `75` planned slots, `0` `held_out/` images), independent dual-annotator reconciliation, quality-threshold calibration, and opt-in live Gemini evaluation.

---

## 13. Canonical JSON Fixtures (`examples/`)

| Fixture | Endpoint / Entity | File |
|---|---|---|
| Login response (`200`) | `POST /api/v1/auth/login` | [`examples/auth-login.json`](examples/auth-login.json) |
| Current session (`200`) | `GET /api/v1/auth/me` | [`examples/auth-me.json`](examples/auth-me.json) |
| Provisioned account (`201`) | `POST /api/v1/admin/accounts` | [`examples/admin-account.json`](examples/admin-account.json) |
| Outlet DTO | `GET`/`POST /api/v1/admin/outlets` | [`examples/outlet.json`](examples/outlet.json) |
| Published checklist version | `GET /api/v1/admin/checklists/{id}/versions/{ver}` | [`examples/checklist-version.json`](examples/checklist-version.json) |
| Audit assignment (`201`) | `POST /api/v1/audits` | [`examples/audit-assignment.json`](examples/audit-assignment.json) |
| Audit detail (`200`) | `GET /api/v1/audits/{audit_id}` | [`examples/audit-detail.json`](examples/audit-detail.json) |
| Multi-view requirements | Dealer rule view requirements | [`examples/required-views.json`](examples/required-views.json) |
| Draft submission (`200`) | `GET`/`PUT /api/v1/audits/{audit_id}/draft` | [`examples/draft-submission.json`](examples/draft-submission.json) |
| Uploaded evidence (`201`) | `POST /api/v1/audits/{audit_id}/evidence` | [`examples/uploaded-evidence.json`](examples/uploaded-evidence.json) |
| Atomic submission (`202`) | `POST /api/v1/audits/{audit_id}/submissions` | [`examples/submitted-audit.json`](examples/submitted-audit.json) |
| Durable analysis job | `analysis_jobs` / `/review` job payload | [`examples/analysis-job.json`](examples/analysis-job.json) |
| Advisory finding v2 | `ProposedFindingV2` / `GET .../finding` | [`examples/proposed-finding.json`](examples/proposed-finding.json) |
| Human auditor decision | `POST /api/v1/audits/{audit_id}/rules/{rule_id}/decision` | [`examples/human-decision.json`](examples/human-decision.json) |
| Retake request | `RetakeRequestDto` | [`examples/retake-request.json`](examples/retake-request.json) |
| Audit event history | `GET /api/v1/audits/{audit_id}/history` | [`examples/audit-history.json`](examples/audit-history.json) |
| Dual-compatible error | Standard error envelope (`409` example) | [`examples/api-error.json`](examples/api-error.json) |
