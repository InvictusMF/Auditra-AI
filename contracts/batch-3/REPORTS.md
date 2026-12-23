# Batch 3 Server-Side PDF Snapshot Reporting Contract

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

---

## 1. Snapshot Types, Immutability & Audience Separation

The backend (`pdf_reports.py`) generates all PDFs server-side — Next.js NEVER constructs authoritative compliance PDFs in the browser. Three snapshot types exist per `v3` audit:
1. **`baseline`**: Generated after `audit_baselines` commit (`correction_open` or `closed`). Captures original approved baseline snapshot (`original_score`, tasks issued, baseline thumbnails). **Remains permanently immutable and downloadable even after subsequent corrective tasks resolve.**
2. **`interim`**: Generated while `status == "correction_open"`, showing original scores alongside current progress, open tasks, and rejection/acceptance attempts so far. Explicitly watermarked/labeled **`INTERIM REPORT — CORRECTIONS PENDING`**.
3. **`final`**: Allowed once `status == "closed"`, capturing both original baseline (`original_score`) and final verified resolution (`current_score`), full before/after proof comparisons (including rejected attempts), and chronological closure history. Explicitly labeled **`FINAL CLOSED REPORT`**.

### Strict Audience Separation (`audience`)
- **`internal_auditor`** (`ADMIN`, active assigned `AUDITOR`): Includes full approved observations, audit reasons, internal override justifications, and AI-vs-human override notes (still never raw secrets).
- **`dealer`** (`DEALER` assigned to outlet post-baseline, or `ADMIN` explicitly requesting dealer copy): **Strips all raw AI model outputs, internal auditor private notes, cross-outlet similarity IDs, and internal stack/trace IDs.** Shows only authorized decisions, corrective instructions, proof attempts, scores, and approved outcomes.

---

## 2. Deterministic Cache Key, Failure Handling & Security Headers

- **Immutable Cache Key (`UNIQUE` constraint):** `(audit_id, report_type, snapshot_ref, audience, renderer_version)`
  - For `baseline`: `snapshot_ref = baseline_id`
  - For `interim`: `snapshot_ref = f"rev_{audit.revision}"`
  - For `final`: `snapshot_ref = f"closed_{audit.revision}"`
- **Repeat Requests:** `POST /api/v1/audits/{id}/reports` hits cache immediately when `status == "ready"`, returning `200 OK` with existing `report_id`, `byte_size`, `sha256_hex`.
- **Retries:** If generation times out or fails (`status == "failed"`), `error_code` is safely recorded and `POST /api/v1/reports/{id}/retry` transitions `failed -> queued` cleanly.
- **Required Download Security Headers (`GET /api/v1/reports/{id}/download`):**
  - `Content-Type: application/pdf`
  - `Content-Disposition: attachment; filename="audit_<audit_id>_<report_type>.pdf"` (strictly sanitized ASCII filename)
  - `Cache-Control: private, no-store`
  - `X-Content-Type-Options: nosniff`
- **Reconciliation Requirement:** Displayed `T`, `P`, `F`, `V`, `original_score`, `current_score`, `grade`, `unresolved_critical_count`, task counts, and outcome counts in every generated PDF MUST reconcile identically against `GET /api/v1/audits/{id}` and `GET /api/v1/analytics/*`.
- **Rendering Resilience Requirements (Phase 2–6 Tests):** Support long Unicode text (e.g. Indian/UTF-8 city/outlet/reason strings), multi-page repeated table headers, clean page breaks, missing/corrupt thumbnail fallback placeholder without crashing PDF generation, and p95 `< 10s` on a local 6-photo report target.
