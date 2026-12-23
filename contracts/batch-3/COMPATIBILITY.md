# Batch 1–3 Backward Compatibility Matrix

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

---

## 1. Preserved Legacy Behavior

| Component | Batch 1 / Batch 2 Behavior (`main` @ `82b2337b`) | Batch 3 Guarantee (`v3` Additive) |
|---|---|---|
| **Routes & Envelopes** | `/health/{live,ready}`, `/api/v1/{auth,admin,audits,evidence,reference-images}`, error `{error, detail}`, pagination `{items, total, page, page_size, total_pages}` | Unchanged; new endpoints added strictly under `/api/v1/*` |
| **Alembic Data (`20261215_0003`)** | Existing `companies`, `outlets`, `accounts`, `audits`, `evidence`, `analysis_findings` rows | Existing `audits` default to `lifecycle_version = "v2"`; **zero** silent synthetic scoring, tasks, or `review_completed -> closed` rewrites |
| **Legacy `image/webp`** | Batch 1 seeded/historical `image/webp` evidence retrieved safely on `GET /api/v1/evidence/{id}/file` | Preserved intact; `ck_evidence_media_type` keeps `'image/webp'` readable while new B2/B3 uploads require `'image/jpeg'` or `'image/png'` |
| **Legacy `20`-image cap** | `AUDITRA_MAX_IMAGES_PER_SUBMISSION=20` enforced across entire `v2` submission | Enforced identically for `lifecycle_version == "v2"`; `v3` uses bounded batches (`<=20` per batch, `>20` per audit) |
| **Legacy `complete-review`** | Returns `{ "status": "review_completed" }` for `v2` audits (`apps/web/src/lib/contracts-b2.ts`) | Preserved for `v2`; **`v3` requires `If-Match`, `Idempotency-Key`, and `tasks[]`**, rejecting legacy empty/incompatible `complete-review` payloads with `422 APPROVAL_REQUIRES_V3_CONTRACT` / `MISSING_MANDATORY_HEADER` (reserving `412` for failed revision preconditions) |
| **Outlet Archive Guard** | `admin_outlets.py:314` blocks archive if `Audit.status != 'review_completed'` | Updated in Phase 2–6 to treat `('review_completed', 'closed', 'superseded')` as inactive terminal states |
| **Vision Contracts (`b2-v1.0`)** | SDK-free `contracts.py`, `AnalysisJobInput`, `AnalysisJobResult`, `ProposedFindingV2`, `b2-v1.0` prompt | Preserved identically; new v3 DTO fields are strictly optional with v2-safe defaults |

---

## 2. Frontend Proxy Alignment (`apps/web/src/lib/proxy.ts`)

Verified against `apps/web/src/lib/proxy.ts` lines 5–11 and 291–415:
1. **`ALLOWED_V1_PREFIXES` extension required (`#19`):** Add `"tasks"`, `"analytics"`, `"notifications"`, `"reports"`, `"jobs"` alongside existing `["auth", "admin", "audits", "evidence", "reference-images"]`.
2. **Inbound request header forwarding required (`#19`):** Forward `If-Match` (strong quoted revision string only) and `Idempotency-Key` (alongside existing `Accept`, `Content-Type`, `Content-Length`, `Origin`, `X-CSRF-Token`, `Cookie`).
3. **Outbound response header forwarding required (`#19`):** Forward `ETag` (strong `"<revision>"`), optional `X-Idempotent-Replay`, and `Content-Disposition` (keeping sanitized attachment filenames safe), and extend `isBinaryMedia` to include `/api/v1/reports/<id>/download` (preserving `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`).
4. **Proxy Upload Body Ceiling (`~4.5 MiB`):** Resolved cleanly via `POST /api/v1/audits/{id}/upload-intents` -> signed private staging PUT -> `finalize`, while keeping multipart `/evidence` intact for local & `<=4.5 MiB` flows.
