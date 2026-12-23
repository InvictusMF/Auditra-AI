# Batch 3 Multi-Batch Upload & Hosted Private Staging Contract

> **Status:** `DRAFT — PENDING FRONTEND AND VISION INTEGRATION REVIEW`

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
  1. `POST /upload-intents` authenticates the dealer, verifies batch slot availability (`< 20`), validates declared `media_type`, `byte_size <= 10485760`, `sha256_hex`, and issues a **15-minute** (`900s`) private staging PUT target (server-scoped key under `auditra/staging/...` — zero public ACL, zero public read URL).
  2. Client PUTs bytes directly to the signed private staging target.
  3. `POST /upload-intents/{intent_id}/finalize` authenticates caller + CSRF, reads object from private staging, enforces exact SHA-256 + magic bytes + Pillow full decode + 25 MP + dHash checks, moves/copies bytes to immutable durable private evidence key (`ev_<hex>.<ext>`), updates `draft` & `upload_batch`, deletes staging object.
- **Local Development Mode (`local` storage):** `POST /upload-intents` may return `upload_mode: "local_multipart"` or stage directly via `LocalEvidenceStorage` (`temp file -> fsync -> os.replace`) with **zero hosted S3/cloud dependencies**.

---

## 3. Explicit Upload Boundary Matrix (`11` Scenarios)

| Boundary Scenario | Deterministic Server Behavior |
|---|---|
| **1. 20th image in a batch** | **Accepted (`201`)**; `batch.uploaded_count == 20`. |
| **2. 21st image in the same batch** | **Rejected (`409 BATCH_IMAGE_LIMIT_EXCEEDED`)** without mutating existing 20 images. |
| **3. 21st image in a new batch (`POST /upload-batches`)** | **Accepted (`201`)**; total audit images becomes `21+` within one logical `v3` audit draft. |
| **4. `10,485,760` bytes valid JPEG/PNG** | **Accepted (`201`)**. |
| **5. `10,485,761` bytes** | **Rejected (`413 PAYLOAD_TOO_LARGE`)** before storing durable evidence. |
| **6. Interrupted upload before `finalize`** | Draft & prior batches remain intact; unfinalized `issued` intent expires cleanly after 15 min without blocking new intents (though blocks `POST /submissions` until finalized/cancelled or expired cleanup runs). |
| **7. Stale upload intent (`> 15 min` old)** | `POST /finalize` returns **`410 UPLOAD_INTENT_EXPIRED`**, deletes orphaned staging object if any, leaves draft intact. |
| **8. Repeated `POST /finalize` with same `Idempotency-Key`** | Returns cached `201 UploadedEvidenceV3Dto` after reauthorizing caller; new key on already-finalized intent returns `409 INTENT_ALREADY_FINALIZED`. |
| **9. Cross-outlet evidence ID attached to draft/link** | **Rejected (`403 FORBIDDEN` / `409 CROSS_OUTLET_EVIDENCE`)**. |
| **10. Final submit with missing required angle/view slot** | **Rejected (`422 MISSING_REQUIRED_VIEW`)** listing exact missing `(rule_id, view_slot_id)` items without creating `submissions` or `analysis_jobs`. |
| **11. Concurrent final submission calls** | Serialized under `SELECT ... FOR UPDATE` on `audits`; identical key replays original `202` receipt; second key sees `submitted` status -> **`409 INVALID_STATE_TRANSITION`**, zero duplicate `analysis_jobs`. |
