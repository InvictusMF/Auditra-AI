# Batch 3 Multi-Batch Upload & Hosted Private Staging Contract

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

---

## 1. Solving `>20`-Image Audits Safely

Batch 2 limits one submission to `20` unique images (`AUDITRA_MAX_IMAGES_PER_SUBMISSION=20`), which blocks a full `54`-question multi-view dealership audit. Batch 3 resolves this while leaving `v2` routes untouched:
- **Logical Submission vs. Upload Batches:** A `v3` `Submission` spans **one or more `upload_batches`**, each enforcing **`max_images = 20`** unique JPEG/PNG photographs and **one image per HTTP request** (`POST /upload-intents` -> PUT -> `finalize`, or multipart `POST /evidence`).
- **Capture Plan & Slot Association:** `GET /api/v1/audits/{id}/capture-plan` returns ordered `required_view_slots` (`rule_id`, `view_slot_id`, `required_count`, `reuse_group`). Dealers associate uploaded photos to explicit `(rule_id, view_slot_id)` links.
- **Controlled Compatible Evidence Reuse:** One uploaded `evidence_id` may be linked (`POST /evidence/{id}/link-views`) across multiple rules/slots **only** inside the **same audit** when their `reuse_group` matches (or rule compatibility explicitly permits shared context). Accidental cross-rule or cross-outlet substitution fails with `409 INCOMPATIBLE_VIEW_LINK` / `409 CROSS_OUTLET_EVIDENCE`.
- **Deliberate Single Final Submission:** `POST /api/v1/audits/{id}/submissions` locks the audit, validates all open intents are finalized/cancelled, verifies every required non-N/A `view_slot_id` is satisfied across all open `upload_batches` of the submission, seals the batches, creates one immutable `Submission` manifest, and enqueues zero duplicate `analysis_jobs`.

---

## 2. File Validation & Storage Modes

Every new evidence, reference, and correction-proof upload enforces:
- **Allowed Media Types:** `image/jpeg` and `image/png` ONLY (`415` on WebP/GIF/other or MIME/magic mismatch; existing legacy Batch 1 `image/webp` files stay readable via `GET /api/v1/evidence/{id}/file`).
- **Exact Byte Ceiling:** `1` to **`10,485,760` bytes** (`10 MiB`); `10,485,761` bytes returns `413 PAYLOAD_TOO_LARGE`.
- **Full Pixel Decode & Safety:** Magic-byte check -> Pillow `verify()` + full `load()` decode -> static single-frame check (`415` if animated) -> EXIF transpose orientation awareness -> **`width * height <= 25,000,000`** (`25 MP`, else `413`).
- **Hosted Private Signed Staging (`S3` mode):** Clears Vercel's `~4.5 MiB` serverless proxy body limit cleanly:
  1. `POST /upload-intents` authenticates the dealer, requires parent `If-Match: "<batch.revision>"` + `Idempotency-Key`, verifies batch slot availability (`< 20`), validates `declared_media_type`, `declared_byte_size <= 10485760`, `declared_sha256_hex`, increments `batch.revision`, and returns an `UploadIntentDto` with **`batch_revision`** (`int >= 1`), **`upload_mode: "direct_put"`**, **`upload_url`** (15-minute `900s` presigned private staging PUT URL, zero public read URL), **`required_headers`** (e.g. `{"Content-Type": "image/jpeg"}`), and **`expires_at`** (plus `ETag: "<batch_revision>"`).
  2. Client PUTs bytes directly to `upload_url` with `required_headers`.
  3. `POST /upload-intents/{intent_id}/finalize` authenticates caller + CSRF, checks `If-Match` / `Idempotency-Key`, reads object from private staging, enforces exact `declared_sha256_hex` + magic bytes + Pillow full decode + 25 MP + dHash checks, moves/copies bytes to immutable durable private evidence key (`ev_<hex>.<ext>`), binds `finalized_evidence_id` uniquely on `upload_intents`, updates `draft` & `upload_batch`, and deletes the staging object.
- **Local Development Mode (`local` storage):** `POST /upload-intents` returns **`batch_revision`**, **`upload_mode: "local_multipart"`**, **`upload_url: null`**, **`required_headers: {}`**, and **`expires_at`** (no remote S3 URL is issued or required; bytes upload directly via `POST /audits/{id}/evidence`). Batch revision state can be inspected anytime via `GET /api/v1/audits/{audit_id}/upload-batches/{batch_id}` (`ETag: "<batch.revision>"`).
- **Safe Expired Upload Grant Renewal Without Duplicate Evidence Creation:**
  - When an `issued` intent passes `expires_at` (`410 UPLOAD_INTENT_EXPIRED` on `/finalize`), the expired row is never re-issued or overwritten in place with a second URL.
  - Instead, the client calls `POST /upload-intents` with **`supersedes_intent_id`** referencing the expired intent, a fresh `Idempotency-Key`, and `If-Match: "<batch.revision>"`.
  - Under `SELECT ... FOR UPDATE` on `upload_batches` and `upload_intents`: (a) if the referenced intent is already `finalized`, fail immediately with `409 INTENT_ALREADY_FINALIZED` (guaranteeing zero duplicate `evidence` rows!); (b) if another active un-expired replacement already references `supersedes_intent_id` (`ux_upload_intents_supersedes`), return `409 CONFLICT`; (c) otherwise transition the expired row to `status = "expired"`, queue async cleanup of any partial staging object, and insert one fresh `issued` intent at `batch.revision + 1`!

---

## 3. Explicit Upload Boundary Matrix (`11` Scenarios)

| Boundary Scenario | Deterministic Server Behavior |
|---|---|
| **1. 20th image in a batch** | **Accepted (`201`)**; `batch.uploaded_count == 20`. |
| **2. 21st image in the same batch** | **Rejected (`409 BATCH_IMAGE_LIMIT_EXCEEDED`)** without mutating existing 20 images. |
| **3. 21st image in a new batch (`POST /upload-batches`)** | **Accepted (`201`)**; total audit images becomes `21+` within one logical `v3` audit draft. |
| **4. `10,485,760` bytes valid JPEG/PNG** | **Accepted (`201`)**. |
| **5. `10,485,761` bytes** | **Rejected (`413 PAYLOAD_TOO_LARGE`)** before storing durable evidence. |
| **6. Interrupted upload before `finalize`** | Draft & prior batches remain intact; unfinalized `issued` intent expires cleanly after 15 min without blocking renewal (`supersedes_intent_id`), while blocking `POST /submissions` until finalized/cancelled or expired. |
| **7. Stale upload intent (`> 15 min` old)** | `POST /finalize` returns **`410 UPLOAD_INTENT_EXPIRED`** and triggers orphan staging cleanup; dealer renews safely via `supersedes_intent_id` without creating duplicate evidence. |
| **8. Repeated `POST /finalize` with same `Idempotency-Key`** | Reauthorizes caller first (Section 4 precedence), then replays cached `201 UploadedEvidenceV3Dto`; new key on already-finalized intent returns `409 INTENT_ALREADY_FINALIZED`. |
| **9. Cross-outlet evidence ID attached to draft/link** | **Rejected (`403 FORBIDDEN` / `409 CROSS_OUTLET_EVIDENCE`)**. |
| **10. Final submit with missing required angle/view slot** | **Rejected (`422 MISSING_REQUIRED_VIEW`)** listing exact missing `(rule_id, view_slot_id)` items without creating `submissions` or `analysis_jobs`. |
| **11. Concurrent final submission calls** | Serialized under `SELECT ... FOR UPDATE` on `audits`; identical key replays original `202` receipt; second key sees `submitted` status -> **`409 INVALID_STATE_TRANSITION`** (or `412 PRECONDITION_FAILED` if stale `If-Match`), zero duplicate `analysis_jobs`. |
