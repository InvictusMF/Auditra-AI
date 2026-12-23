# Batch 3 Runtime Privacy, Redaction & Reuse Specification

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

---

## 1. Mandatory Runtime Privacy & Redaction Gate (Zero Exceptions Before AI)

**Original uploaded photographs, approved references, and corrective proof images MUST remain immutable and strictly private.** Prior to transmitting ANY image to Gemini:
1. **External-Processing Consent Verification:** Confirm active `privacy_consents.external_processing_consented == true` AND `withdrawn_at IS NULL` (plus audit/company opt-in).
2. **EXIF Orientation Normalization & Metadata Removal:** Apply `ImageOps.exif_transpose()` cleanly and **strip all EXIF/GPS/XMP/IPTC/ICC-identifying metadata** so zero device serials, GPS coordinates, or timestamps leave the server.
3. **Minimized Image Derivatives:** Downscale oversized images cleanly (preserving sufficient inspection detail) and encode sanitized derivative bytes stored strictly privately (`evidence_derivations`).
4. **Local Sensitive Region Masking:** Mask sensitive PII regions (faces, license plates, personal documents/IDs where detected/flagged) locally before external transmission, recording `masked_regions[]` in `evidence_derivations`.
5. **Audit Provenance Record:** Persist `evidence_derivations` (`derivation_id`, `sha256_hex`, `exif_stripped=true`, `normalized_orientation`, `masked_regions`, `privacy_disposition`, `consent_id`).
6. **Worker-Level Privacy Disposition & Manual Fallback (`Zero` False Provider Outage):** Privacy blocks are enforced **at the worker (`privacy_pipeline`) BEFORE constructing `AnalysisJobInput` or invoking `VisionAnalysisService`**, preserving Veer's vision adapter error taxonomy untouched (NEVER emit `missing_credentials` or `provider_unavailable` for privacy clearance!). Distinct worker `privacy_disposition` values:
   - `blocked_consent_absent` — No active opt-in consent row exists for external processing.
   - `blocked_consent_withdrawn` — Prior consent has `withdrawn_at IS NOT NULL` or explicit opt-out.
   - `blocked_uncertain_masking` — PII masking confidence is uncertain or would strip evidence needed for `rule_criterion`.
   - `blocked_insufficient_clearance` — Account/company/audit privacy clearance prerequisites are incomplete.
   - `cleared` — All privacy, EXIF-strip, and masking gates passed (`provider` invocation permitted).
   Whenever `privacy_disposition != "cleared"`, the worker makes **0 Gemini calls (`gemini_calls_made = 0`)**, sets `manual_fallback_triggered = true`, persists `processing_status = "completed"`, `proposed_outcome = "needs_review"`, `error_code = null`, `retryable = false`, keeps manual auditor review immediately available, and **blocks `POST /jobs/{id}/retry` (`409 PRIVACY_CONSENT_REQUIRED`) until the corresponding privacy prerequisite changes**.
7. **Uniform Coverage & Hygiene:** Applies identically to **original evidence, reference images, and correction proof images**. Zero raw prompts, base64 payloads, image bytes, original local paths, or PII appear in logs or public errors; temporary local processing files are scrubbed in `finally` blocks immediately after derivation.
8. **Retention, Withdrawal & Training Governance:** Honors account/company withdrawal (`withdrawn_at`) and explicit `training_excluded` flags; future training export remains disabled by default (`training_export_permitted=false`).

---

## 2. Duplicate & Reuse Detection Contract

- **Dual Check:** Every finalized evidence or correction-proof image runs:
  1. **Exact SHA-256 comparison** across eligible recent/active audit uploads in the company.
  2. **64-bit Perceptual Hash (`dHash`) comparison** starting at **Hamming distance `<= 6`** (configurable & flagged for empirical calibration on resized positives vs similar negatives during later evaluation).
- **Safe Non-False-Positive Ignores:** Ignore same-request retries (`replace_evidence_id` / idempotency replay) and explicitly linked compatible view slots sharing the same `evidence_id` in the same audit.
- **Role-Separated Disclosure (Never Accuse Users):**
  - **`AUDITOR` / `ADMIN` (`GET /review`, `GET /tasks/{id}`):** Receives persisted `reuse_candidates[]` (`method`, `hamming_distance`, `same_outlet`, `disposition`), and explicitly sets disposition (`valid_shared_view` | `valid_coincidental_similarity` | `flag_reused_invalid`) — **`dHash <= 6` alone NEVER declares fraud or blocks submission automatically**.
  - **`DEALER`:** Receives only neutral fresh-photo guidance (e.g., `"Please ensure a fresh, clear photograph covering the required angle."`) and **NEVER** sees other outlets' identifiers, matched evidence IDs, or similarity scores.
