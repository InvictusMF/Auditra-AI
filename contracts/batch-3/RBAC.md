# Batch 3 Role-Based Authorization (RBAC) & Access Control Matrix

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

Exactly three roles exist: `ADMIN`, `AUDITOR`, `DEALER`. Every authenticated request re-verifies active account status (`status == 'active'`), session validity (`auditra_session` + idle/absolute TTL), CSRF HMAC + `Origin` on mutations, and live PostgreSQL company/outlet/assignment ownership.

---

## 1. Action-by-Action Authorization Matrix

| Action / Resource | `ADMIN` | `AUDITOR` | `DEALER` | Enforced Boundaries & Redaction |
|---|---|---|---|---|
| **Checklist import (`preview` / `import` / `diff` / `reference-approvals` / `publish` / `clone`)** | **Allow** | `403` | `403` | Company/platform admin active session only |
| **Audit assignment, reassignment, deadline revision, `supersede` verified `T=0` unscorable audit** | **Allow** | `403` | `403` | Assigned auditor MUST be active `AUDITOR` and `!= outlet.assigned_dealer_user_id`; `supersede` restricted strictly to `T = 0` Unscorable (`409 AUDIT_NOT_UNSCORABLE` otherwise) |
| **Read `GET /audits/{id}` & `GET /audits/{id}/history`** | **Allow (all)** | **Allow (assigned audits only)** | **Allow (own assigned outlet audits only)** | `DEALER`: redacts unapproved draft AI findings, internal auditor notes, model/prompt traces, and private reuse notes |
| **Read `GET /audits/{id}/review`, `GET /jobs`, `POST /jobs/{id}/retry`** | **Allow (read-only `/review` & `/jobs`; safe job retry permitted)** | **Allow (assigned audits only)** | **`403`** | Dealers never inspect draft AI findings or internal job queues |
| **Capture plan, `POST /consent`, `upload-batches`, `upload-intents`, `/evidence`, `/draft`, `/submissions`** | `403` | `403` | **Allow (own assigned outlet audits only)** | Rechecked under `SELECT ... FOR UPDATE` on `audits` |
| **Reuse candidate review (`POST /reuse-candidates/{id}/disposition`)** | `403` | **Allow (assigned audits only)** | **`403`** | Dealers receive only generic fresh-photo guidance; never expose other outlets' photos or IDs |
| **Rule human decisions, suppress boxes, `/approval-preview`, `complete-review`** | `/approval-preview`: **Read**; mutations: **`403`** | **Allow (assigned audits only)** | **`403`** | Only active assigned auditor (distinct from outlet dealer) approves baselines & decisions |
| **Corrective task list & detail (`GET /tasks`, `GET /tasks/{id}`)** | **Allow (all)** | **Allow (assigned audit's tasks only)** | **Allow (own outlet's tasks only)** | Redacts internal AI/auditor-only debug notes for `DEALER` |
| **Start task, upload proof evidence, submit proof (`POST /tasks/{id}/start`, `/proof-evidence`, `/proof`)** | `403` | `403` | **Allow (own outlet's open/in-progress tasks only)** | Verifies `task.outlet_id` belongs to active dealer at lock time |
| **Accept or reject correction proof (`POST /tasks/{id}/decision`)** | `403` | **Allow (assigned audit's pending proof only)** | **`403`** | Verifies current auditor assignment under lock |
| **Read-only simulator (`POST /audits/{id}/simulate-score`)** | **Allow (post-baseline)** | **Allow (assigned audit post-baseline)** | **Allow (own outlet audit post-baseline only)** | Pre-baseline returns `409`; zero DB writes |
| **Analytics endpoints (`/analytics/*`)** | **Allow (company/platform cohort)** | **Allow (assigned audits cohort only)** | **Allow (own published outlet audits only)** | Dealers never view cross-outlet benchmarks or competitor rankings |
| **Notifications (`/notifications`, `/unread-count`, `/notifications/{id}/read`)** | **Own inbox only** | **Own inbox only** | **Own inbox only** | Deep links recheck target audit/task/report authorization on navigation |
| **PDF Snapshots (`POST/GET /audits/{id}/reports`, `GET /reports/{id}/download`, `/retry`)** | **Allow (all; internal_auditor or dealer audience)** | **Allow (assigned audits; internal_auditor audience)** | **Allow (own outlet post-baseline; strictly `dealer` audience)** | `DEALER` blocked (`403`) from `internal_auditor` PDF snapshots (`Cache-Control: private, no-store`) |
| **Private media (`/evidence/{id}/file`, `/reference-images/{id}/file`)** | **Allow** | **Allow (assigned audits & checklist refs)** | **Allow (own outlet evidence & checklist refs)** | Cross-outlet media ID returns `403`; always `Cache-Control: private, no-store` |
| **Optional training dataset export** | **Restricted (disabled by default; CLI/admin gated)** | `403` | `403` | Never exposed via public web endpoints; honors consent, withdrawal & exclusion flags |

---

## 2. Immediate Revocation & Cross-Session Rules

1. **Account Disable (`disabled`):** Immediately revokes all `auth_sessions` for that user; every subsequent API call, file stream, PDF download, or notification click fails closed (`401`/`403`).
2. **Auditor Reassignment (`reassign-auditor`):** On the very next request, the replaced auditor loses access (`403 FORBIDDEN`) to `/review`, `/approval-preview`, `/complete-review`, `/tasks/{id}`, `/reports/{id}/download`, `/evidence/{id}/file`, `/jobs`, and previously clicked `/notifications` deep links — **including idempotency replay attempts**.
3. **Outlet Dealer Reassignment (`PATCH /admin/outlets/{id}`):** Immediately revokes the prior dealer's draft uploads, task starts, proof uploads, analytics, and downloads on that outlet (`403 FORBIDDEN`).
4. **Cookie, CSRF & Origin Continuity:** Preserves `auditra_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure`), HMAC-bound `X-CSRF-Token`, trusted `Origin` validation, `X-Auditra-User-Id` disabled outside local test opt-in, and zero browser token persistence (`localStorage`/`sessionStorage` clean).
