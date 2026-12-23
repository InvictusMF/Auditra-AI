# Batch 3 Structured Error Envelope & Error Code Catalog

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

All HTTP errors preserve the canonical Batch 2 dual-compatible envelope (`backend/src/auditra/api/errors.py`):

```json
{
  "error": {
    "code": "PRECONDITION_FAILED",
    "message": "Audit revision mismatch; reload latest state before approving.",
    "details": {
      "current_revision": 8,
      "expected_revision": 7
    },
    "request_id": "req_91a2b3c4d5e6"
  },
  "detail": "Audit revision mismatch; reload latest state before approving."
}
```

---

## 1. HTTP Status to Business Error Code Mapping

| HTTP Status | Business `error.code` | Trigger Scenario |
|---|---|---|
| `400 Bad Request` | `INVALID_IMAGE`, `TOKEN_INVALID`, `BAD_REQUEST` | Corrupt/empty uploaded bytes or invalid query/import file |
| `401 Unauthorized` | `UNAUTHENTICATED`, `INVALID_CREDENTIALS`, `SESSION_EXPIRED` | Missing, revoked, or idle/absolute-expired session |
| `403 Forbidden` | `FORBIDDEN`, `CSRF_INVALID`, `ORIGIN_UNTRUSTED`, `ACCOUNT_DISABLED`, `ACCOUNT_PENDING_ACTIVATION` | Role mismatch, revoked/reassigned auditor/dealer, CSRF/Origin rejection |
| `404 Not Found` | `NOT_FOUND` | Unknown audit, rule, task, proof, batch, upload intent, report, job, or notification |
| `409 Conflict` | `IDEMPOTENCY_CONFLICT` | Same scoped `Idempotency-Key` reused with a different canonical request payload |
| `409 Conflict` | `AUDIT_UNSCORABLE` | Baseline approval attempted when `T = 0` (all rules approved N/A) |
| `409 Conflict` | `AUDIT_NOT_UNSCORABLE` | Admin `supersede` requested when audit is scorable (`T > 0`), incomplete, or in a disallowed status (`assigned`/`in_progress`/`retake_requested`/`closed`/`superseded`) |
| `409 Conflict` | `REVIEW_INCOMPLETE`, `APPROVAL_BLOCKED` | Pending rules, missing evidence/N/A reason, or open retakes block approval |
| `409 Conflict` | `AUDIT_LOCKED`, `INVALID_STATE_TRANSITION` | Mutation attempted after closure/superseded state or disallowed status transition |
| `409 Conflict` | `BATCH_IMAGE_LIMIT_EXCEEDED`, `SUBMISSION_IMAGE_LIMIT_EXCEEDED` | Exceeds `20` unique images in an upload batch (`v3`) or legacy submission (`v2`) |
| `409 Conflict` | `INTENT_ALREADY_FINALIZED`, `OPEN_UPLOAD_INTENTS_PENDING`, `CHECKSUM_MISMATCH` | Staged upload intent state/integrity conflicts |
| `409 Conflict` | `INCOMPATIBLE_VIEW_LINK`, `CROSS_OUTLET_EVIDENCE` | Reuse across incompatible rules or cross-outlet evidence substitution |
| `409 Conflict` | `PROOF_ALREADY_PENDING`, `STALE_PROOF_TARGET`, `TASK_ALREADY_RESOLVED` | Pending proof collision, decision targeting non-pending proof, or double resolution attempt |
| `409 Conflict` | `PRIVACY_CONSENT_REQUIRED` | Manual retry/dispatch blocked because external processing consent is absent/withdrawn |
| `409 Conflict` | `CHECKLIST_IMMUTABLE`, `CHECKLIST_VALIDATION_FAILED`, `MISSING_REQUIRED_REFERENCE`, `UNRESOLVED_ANSWER_TYPE` | Editing published checklist or publishing with invalid weights/references/blank answer types |
| `410 Gone` | `TOKEN_EXPIRED`, `TOKEN_ALREADY_USED`, `UPLOAD_INTENT_EXPIRED` | Expired activation token or expired 15-minute signed upload intent |
| `412 Precondition Failed` | `PRECONDITION_FAILED` | Reserved strictly for stale `If-Match` / `expected_revision` revision mismatches on new state-changing commands |
| `413 Content Too Large` | `PAYLOAD_TOO_LARGE` | Binary exceeds `10,485,760` bytes (`10 MiB`) or decoded pixels exceed `25,000,000` (`25 MP`) |
| `415 Unsupported Media Type` | `UNSUPPORTED_MEDIA_TYPE` | Non-JPEG/PNG Batch 2–3 upload, animated/multi-frame image, or MIME/magic mismatch |
| `422 Unprocessable Entity` | `VALIDATION_ERROR`, `MISSING_MANDATORY_HEADER`, `APPROVAL_REQUIRES_V3_CONTRACT`, `CHECKLIST_IMPORT_INVALID`, `MISSING_REQUIRED_VIEW`, `SUBMISSION_INCOMPLETE`, `FOREIGN_TASK_NOT_ALLOWED`, `DUPLICATE_TASK_SELECTION` | Schema errors, weak/invalid `If-Match` ETag syntax, mismatched `expected_revision` vs header, missing required `If-Match`/`Idempotency-Key` headers, incompatible `v2` payload targeting a `v3` audit, missing required angles, blank rejection reason, or invalid simulator task selection |
| `429 Too Many Requests` | `RATE_LIMITED` | Login attempt rate-limit or bounded request rate-limit exceeded |
| `503 Service Unavailable` | `SERVICE_UNAVAILABLE`, `STORAGE_UNAVAILABLE` | PostgreSQL or storage backend failure |
