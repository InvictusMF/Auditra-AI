# Batch 3 OpenAPI Diff & Endpoint Specification

> **Status:** `DRAFT — PENDING FRONTEND AND VISION INTEGRATION REVIEW`

This specification extends the existing `/api/v1` surface (preserving all Batch 1–2 routes, envelopes, and ID formats) for Batch 3 opted-in (`lifecycle_version = "v3"`) dealership workflows.

---

## 1. Versioning & Approval Bypass Protection

Every `audits` row persists `lifecycle_version IN ('v2', 'v3')`:
- **`v2` (default for historical & Batch 1–2 checklists):** Preserves exact Batch 2 behavior. `POST /api/v1/audits/{audit_id}/complete-review` transitions `submitted | in_review | resubmitted -> review_completed` and returns `{ "status": "review_completed" }`.
- **`v3` (assigned from Batch 3 checklist/template audits or opted-in assignments):**
  - **Recommended Single Baseline Approval Endpoint (`POST /api/v1/audits/{audit_id}/complete-review`):** Extend the existing endpoint using persisted `audits.lifecycle_version` (`"v2"` vs `"v3"`) to perform atomic Batch 3 baseline scoring, task generation, and transition to `correction_open` or `closed` whenever `audit.lifecycle_version == "v3"`. Avoid introducing a redundant `approve-baseline` alias unless frontend/vision integration review establishes a genuine requirement.
  - **Bypass Prevention & Strict Status Semantics:** Calling `complete-review` on a `v3` audit using a legacy empty `{}` payload or missing mandatory `If-Match` / `Idempotency-Key` headers is rejected with **`422 Unprocessable Entity`** (`MISSING_MANDATORY_HEADER` / `APPROVAL_REQUIRES_V3_CONTRACT`) — never allowing a `v3` audit to enter legacy `review_completed`. **HTTP `412 Precondition Failed` is reserved strictly for failed revision preconditions (`If-Match` / `expected_revision` mismatch on new commands).**

### Common Mutation Security Headers
All mutating endpoints (`POST`, `PUT`, `PATCH`, `DELETE` except public login/activate) require:
- Valid session cookie (`auditra_session`) + paired `auditra_csrf` cookie + `X-CSRF-Token` header + trusted `Origin` header (`403 CSRF_INVALID` / `ORIGIN_UNTRUSTED`).
- Batch 3 stateful lifecycle commands additionally require **`Idempotency-Key`** (header preferred; optional body mirror validated equal) and optimistic concurrency **`If-Match: "\"rev_<N>\""`** (weak or strong ETag `"8"` / `"rev_7"`, plus optional `expected_revision` integer validated consistently). All detail `GET` responses return an **`ETag`** header (`"7"`).

---

## 2. Endpoint Inventory by Domain (Sections A–I)

### A. Checklist Management (`ADMIN` only unless noted)

| Method & Route | Status | Auth / Ownership | Headers & Body | Success | Failures & Codes | Side Effects, Tx & Events |
|---|---|---|---|---|---|---|
| `POST /api/v1/admin/checklists/import/preview` | **New** | `ADMIN` (active) | CSRF, Origin; multipart CSV/XLSX or normalized JSON payload | `200` (`ImportPreviewDto`: group/focus/question counts, parsed rows, missing answer-type warnings, row errors) | `400`, `403`, `422` (`CHECKLIST_IMPORT_INVALID`) | **Read-only dry run** (zero DB writes); preserves source dotted string IDs verbatim |
| `POST /api/v1/admin/checklists/import` | **New** | `ADMIN` (active) | CSRF, Origin, `Idempotency-Key`; `{ "checklist_id": str, "version": str, "title": str, "import_token_or_payload": ... }` | `201` (`ChecklistVersionDto`, status `draft`) | `403`, `409` (`IDEMPOTENCY_CONFLICT`, `DUPLICATE_CHECKLIST_VERSION`), `422` | Single DB tx creating checklist version, hierarchy groups, focus areas, view slots, draft rules & import fingerprint; event logged |
| `GET /api/v1/admin/checklists/{checklist_id}/diff?base_version=&target_version=` | **New** | `ADMIN` (active) | — | `200` (`ChecklistDiffDto`: added/removed/changed questions, weights, criteria, views, ref changes) | `403`, `404` | Read-only deterministic structural diff |
| `PATCH /api/v1/admin/checklists/{checklist_id}/versions/{version}` | Existing + Ext | `ADMIN` | CSRF, Origin, `If-Match`; draft metadata & hierarchy group edits | `200` (`ChecklistVersionDto` + `ETag`) | `409` (`CHECKLIST_IMMUTABLE`), `412` | Rejects if `published` |
| `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/rules` / `PATCH .../rules/{rule_id}` / `DELETE .../rules/{rule_id}` | Existing + Ext | `ADMIN` | Add/update weight, severity, `focus_area_id`, `verification_mode`, `required_views[]`, `na_eligible`, `reference_image_required` | `201`/`200`/`204` | `409` (`CHECKLIST_IMMUTABLE`), `422` | Draft only |
| `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/rules/{rule_id}/reference-image` | Existing + Ext | `ADMIN` | Multipart JPEG/PNG `<=10 MiB` + optional `approval_note`, `approve_reference: bool` | `201` (`ReferenceImageDto` with approval attribution & timestamp) | `400`, `409` (`CHECKLIST_IMMUTABLE`), `413`, `415` | Stored via `StorageBackend` with SHA-256 |
| `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/reference-approvals` | **New** | `ADMIN` | CSRF, Origin, `Idempotency-Key`; `{ "rule_id": str, "reference_image_id": str, "approved": bool, "note": str }` | `200` (`ChecklistRuleDto`) | `404`, `409` | Records explicit human reference approval attribution |
| `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/publish` | Existing + Ext | `ADMIN` | CSRF, Origin, `Idempotency-Key`; `{}` | `200` (`ChecklistVersionDto`, status `published`) | `409` (`CHECKLIST_VALIDATION_FAILED`, `MISSING_REQUIRED_REFERENCE`, `UNRESOLVED_ANSWER_TYPE`) | Validates all 54/N rules have positive weight, >=1 view slot, explicit answer type, and approved references where required |
| `POST /api/v1/admin/checklists/{checklist_id}/versions/{version}/clone` | Existing | `ADMIN` | `{ "new_version": str }` | `201` (`ChecklistVersionDto`, status `draft`) | `409` | Clones hierarchy, view slots & reference approvals into new `draft` |

### B. Audit Management (`ADMIN` mutations; role-scoped reads)

| Method & Route | Status | Auth / Ownership | Headers & Body | Success | Failures & Codes | Side Effects, Tx & Events |
|---|---|---|---|---|---|---|
| `POST /api/v1/audits` | Existing + Ext | `ADMIN` | `{ "outlet_id", "checklist_id", "checklist_version", "assigned_auditor_user_id", "due_at", "lifecycle_version": "v2" \| "v3" }` | `201` (`AuditDetailV3Dto` + `ETag`) | `403`, `404`, `409` (`CONFLICT`), `422` | Snapshots rules, focus areas, view slots, reference hashes, `rule_fingerprint`, `revision=1`; emits `audit_assigned` event + notification |
| `POST /api/v1/audits/{audit_id}/reassign-auditor` | Existing | `ADMIN` | `{ "assigned_auditor_user_id", "reason" }` | `200` + `ETag` | `409` (`AUDIT_LOCKED`), `422` | Revokes prior auditor immediately on all nested endpoints/notifications/reports; increments `revision`; creates notification |
| `PATCH /api/v1/audits/{audit_id}/deadline` | Existing | `ADMIN` | `{ "due_at", "reason" }` | `200` + `ETag` | `409`, `422` | Preserves prior deadline in immutable `deadline_revised` event; increments `revision`; updates notification dedupe revision |
| `POST /api/v1/audits/{audit_id}/supersede` | **New** | `ADMIN` | CSRF, Origin, `If-Match`, `Idempotency-Key`; `{ "reason": str, "replacement_checklist_id"?: str, "replacement_checklist_version"?: str, "replacement_due_at"?: iso8601 }` | `200` (`SupersedeAuditResponse`: superseded audit + linked `replacement_audit_id`) | `409` (`AUDIT_NOT_UNSCORABLE`, `INVALID_STATE_TRANSITION`, `IDEMPOTENCY_CONFLICT`), `412` | Only valid when `status` is pre-closed & either `T = 0` (`Unscorable`) or admin supplies replacement scope conflict reason; marks old `status="superseded"`, creates linked replacement audit atomically |
| `GET /api/v1/audits/{audit_id}` | Existing + Ext | `ADMIN` / assigned `AUDITOR` / outlet `DEALER` | — | `200` (`AuditDetailV3Dto` + `ETag`) | `403`, `404` | Returns `revision`, `lifecycle_version`, `coverage`, `original_score`, `current_score`, `grade` (only post-baseline), `unresolved_critical_count`, `superseded_by_audit_id`; redacts internal notes/draft AI for `DEALER` |
| `GET /api/v1/audits/{audit_id}/history` | Existing + Ext | Role-scoped | Query `page`, `page_size` | `200` (`PaginatedResponse<AuditEventDto>` or compat `events[]`) | `403`, `404` | Chronological immutable audit + corrective events; redacts internal traces/auditor notes for `DEALER` |
| `GET /api/v1/audits/{audit_id}/review` | Existing + Ext | Assigned `AUDITOR` / read-only `ADMIN` (`DEALER -> 403`) | — | `200` (`AuditorReviewWorkspaceV3Dto` + `ETag`) | `403`, `404` | Includes rule-by-rule capture slots, reuse candidates, suppressed boxes, `coverage_percent`, `pending_weight`, `approval_blockers[]` |

### C. Evidence Collection (`DEALER` assigned to outlet)

| Method & Route | Status | Auth / Ownership | Headers & Body | Success | Failures & Codes | Side Effects, Tx & Events |
|---|---|---|---|---|---|---|
| `GET /api/v1/audits/{audit_id}/capture-plan` | **New** | Assigned `DEALER` / `AUDITOR` / `ADMIN` | — | `200` (`CapturePlanDto`: ordered sections, focus areas, rules, required view slots, compatible reuse links, upload batch rules `max_images_per_batch=20`, consent status) | `403`, `404` | Read-only deterministic capture structure |
| `POST /api/v1/audits/{audit_id}/consent` | **New** | Assigned `DEALER` | CSRF, Origin, `Idempotency-Key`; `{ "external_processing_consent": bool, "retention_policy_acknowledged": bool }` | `200` (`PrivacyConsentDto`) | `403`, `409`, `422` | Records timestamped consent/withdrawal without mutating original evidence |
| `POST /api/v1/audits/{audit_id}/upload-batches` | **New** | Assigned `DEALER` | CSRF, Origin, `Idempotency-Key`; `{ "submission_type": "initial"\|"retake" }` | `201` (`UploadBatchDto`: `batch_id`, `max_images=20`, `uploaded_count=0`) | `409`, `422` | Creates durable bounded upload batch (`<=20` unique images per batch, `>20` total across multiple batches per logical audit) |
| `POST /api/v1/audits/{audit_id}/upload-intents` | **New** | Assigned `DEALER` | CSRF, Origin, `Idempotency-Key`; `{ "batch_id": str, "rule_id": str, "view_slot_id"?: str, "media_type": "image/jpeg"\|"image/png", "byte_size": int, "sha256_hex": str, "original_filename"?: str, "replace_evidence_id"?: str }` | `201` (`UploadIntentDto`: `intent_id`, short-lived private `upload_target`, `expires_at`, mode `"direct_put"\|"local_multipart"`) | `403`, `409` (`BATCH_IMAGE_LIMIT_EXCEEDED`), `413`, `415`, `422` | Enables >4.5 MiB uploads to bypass serverless body limits safely (`>=1` to `10,485,760` B) |
| `POST /api/v1/audits/{audit_id}/upload-intents/{intent_id}/finalize` | **New** | Assigned `DEALER` | CSRF, Origin, `Idempotency-Key` | `201` (`UploadedEvidenceV3Dto`: persisted `evidence_id`, reuse/quality warnings generic to dealer) | `400`, `403`, `409` (`INTENT_ALREADY_FINALIZED`, `CHECKSUM_MISMATCH`), `410` (`UPLOAD_INTENT_EXPIRED`), `413`, `415` | Validates magic bytes, full Pillow decode, EXIF transpose, 25 MP, SHA-256, dHash reuse candidates; moves object from private staging to durable key; locks slot |
| `POST /api/v1/audits/{audit_id}/evidence` | Existing + Ext | Assigned `DEALER` | Multipart `file`, `rule_id`, optional `batch_id`, `view_slot_id`, `replace_evidence_id`, `linked_rule_ids[]` | `201` (`UploadedEvidenceV3Dto`) | `400`, `409` (`BATCH_IMAGE_LIMIT_EXCEEDED`), `413`, `415` | Preserved for local storage / direct <=10 MiB multipart; `v3` checks `<=20` per `batch_id` (not audit total) |
| `POST /api/v1/audits/{audit_id}/evidence/{evidence_id}/link-views` | **New** | Assigned `DEALER` | CSRF, Origin; `{ "links": [{ "rule_id": str, "view_slot_id"?: str }] }` | `200` (`DraftSubmissionDto`) | `403`, `409` (`INCOMPATIBLE_VIEW_LINK`, `CROSS_OUTLET_EVIDENCE`), `422` | Explicitly permits reusing one photo across compatible view slots in same audit only |
| `DELETE /api/v1/audits/{audit_id}/draft/evidence/{evidence_id}?rule_id=&view_slot_id=` | **New** | Assigned `DEALER` | CSRF, Origin | `200` (`DraftSubmissionDto`) | `403`, `409` (`INVALID_STATE_TRANSITION`) | Removes draft link; immutable submitted evidence cannot be deleted |
| `GET/PUT /api/v1/audits/{audit_id}/draft` | Existing + Ext | Assigned `DEALER` | Supports `view_slot_id`, `na_requests` | `200` (`DraftSubmissionDto`) | `403`, `409`, `422` | Durable refresh-safe draft state |
| `POST /api/v1/audits/{audit_id}/submissions` | Existing + Ext | Assigned `DEALER` | `{ "idempotency_key": str, "submission_type": "initial"\|"retake", "expected_revision"?: int }` (`If-Match` supported) | `202` (`SubmissionReceiptDto`) | `409` (`OPEN_UPLOAD_INTENTS_PENDING`), `412`, `422` (`MISSING_REQUIRED_VIEW`, `SUBMISSION_INCOMPLETE`) | Locks audit -> validates all required slots across finalized batches -> creates frozen submission & enqueues zero-duplicate `analysis_jobs` -> notification |

### D. Auditor Review (`AUDITOR` assigned to audit)

| Method & Route | Status | Auth / Ownership | Headers & Body | Success | Failures & Codes | Side Effects, Tx & Events |
|---|---|---|---|---|---|---|
| `POST /api/v1/audits/{audit_id}/rules/{rule_id}/decision` | Existing + Ext | Assigned `AUDITOR` | `{ "decision_type", "final_outcome", "reason", "linked_evidence_ids", "retake_due_at"?, "retake_view_slots"?, "suppressed_region_ids"?: str[] }` | `200` (`HumanDecisionDto` + `ETag`) | `403`, `409` (`AUDIT_LOCKED`), `422` | Records confirm/override/manual/N/A/retake; supports bounding-box suppression without altering AI rows |
| `POST /api/v1/audits/{audit_id}/reuse-candidates/{candidate_id}/disposition` | **New** | Assigned `AUDITOR` | CSRF, Origin, `Idempotency-Key`; `{ "disposition": "valid_shared_view"\|"valid_coincidental_similarity"\|"flag_reused_invalid", "note": str }` | `200` (`ReuseCandidateDto`) | `403`, `404`, `409` | Persists auditor adjudication; never auto-fails or triggers dealer accusation |
| `GET /api/v1/audits/{audit_id}/approval-preview` | **New** | Assigned `AUDITOR` / `ADMIN` (read-only) | — | `200` (`ApprovalPreviewDto` + `ETag`: `can_approve`, `blockers[]`, `coverage_percent`, `T`, `P`, `F`, `pending_weight`, `projected_original_score`, `projected_grade`, `unscorable`, `required_task_rule_ids[]`) | `403`, `404` | **Zero DB writes** |
| `POST /api/v1/audits/{audit_id}/complete-review` | Existing + **v3 Ext** | Assigned `AUDITOR` | CSRF, Origin, **`If-Match`**, **`Idempotency-Key`**; `{ "summary_note"?: str, "tasks": [{ "rule_id": str, "owner_user_id": str, "instruction": str, "proof_requirement": str, "severity": "critical"\|"major"\|"minor", "due_at": iso8601 }] }` | `200` (`CompleteReviewV3Response`: `audit_id`, `revision`, `status: "correction_open"\|"closed"`, `baseline_id`, `original_score`, `current_score`, `grade`, `tasks[]`) | `403`, `409` (`IDEMPOTENCY_CONFLICT`, `AUDIT_UNSCORABLE`, `REVIEW_INCOMPLETE`, `INVALID_STATE_TRANSITION`), `412` (`PRECONDITION_FAILED`), `422` (`MISSING_MANDATORY_HEADER`, `APPROVAL_REQUIRES_V3_CONTRACT`) | 10-step lock & idempotency order; atomic creation of `audit_baselines`, `audit_baseline_items`, 1 `corrective_tasks` per failure, events & notifications; `v2` retains compat |
| `POST /api/v1/audits/{audit_id}/simulate-score` | **New** | `ADMIN` / assigned `AUDITOR` / assigned `DEALER` (published own audit) | `{ "selected_task_ids": str[] }` | `200` (`ScoreSimulationDto`: `original_score`, `current_score`, `simulated_score`, `simulated_grade`, `selected_task_ids`, `read_only: true`) | `403`, `404`, `409` (`TASK_ALREADY_RESOLVED`), `422` (`FOREIGN_TASK_NOT_ALLOWED`, `DUPLICATE_TASK_SELECTION`) | **Strictly read-only (zero DB writes)** |

### E. Corrective Tasks (`DEALER` assigned to outlet; `AUDITOR` assigned to audit; `ADMIN` read-only)

| Method & Route | Status | Auth / Ownership | Headers & Body | Success | Failures & Codes | Side Effects, Tx & Events |
|---|---|---|---|---|---|---|
| `GET /api/v1/tasks` | **New** | Authenticated role-scoped | Query `audit_id`, `outlet_id`, `status`, `severity`, `overdue_only`, `page`, `page_size` | `200` (`PaginatedResponse<CorrectiveTaskSummaryDto>`) | `403` | Priority sorted: severity -> overdue -> repeat -> earliest due -> stable ID |
| `GET /api/v1/tasks/{task_id}` | **New** | Role-scoped | — | `200` (`CorrectiveTaskDetailDto` + `ETag`: failure context, required proof, verification guidance, `attempts[]`, latest proof, `correction_advisory_finding`) | `403`, `404` | Rechecks authorization post-reassignment |
| `POST /api/v1/tasks/{task_id}/start` | **New** | Assigned `DEALER` | CSRF, Origin, `Idempotency-Key` | `200` (`CorrectiveTaskDetailDto`) | `403`, `409` (`INVALID_STATE_TRANSITION`) | `open -> in_progress`; logs event |
| `POST /api/v1/tasks/{task_id}/proof-evidence` | **New** | Assigned `DEALER` | CSRF, Origin; multipart JPEG/PNG `<=10 MiB` (or intent flow reuse) | `201` (`UploadedProofEvidenceDto`) | `400`, `403`, `409`, `413`, `415` | Validates & stores private proof image; non-blocking quality warnings; applies privacy pipeline eligibility |
| `POST /api/v1/tasks/{task_id}/proof` | **New** | Assigned `DEALER` | CSRF, Origin, `Idempotency-Key`, optional `If-Match`; `{ "evidence_ids": str[], "note"?: str }` | `201` (`CorrectionProofDto`, task -> `awaiting_verification`) | `403`, `409` (`INVALID_STATE_TRANSITION`, `PROOF_ALREADY_PENDING`), `412`, `422` | Creates immutable `correction_proof_attempts` row (`proof_1`), enqueues `correction_comparison` job, creates notification & event |
| `POST /api/v1/tasks/{task_id}/decision` | **New** | Assigned `AUDITOR` | CSRF, Origin, `If-Match`, `Idempotency-Key`; `{ "proof_id": str, "decision": "accept"\|"reject", "reason": str }` | `200` (`ProofDecisionResponse`: `task`, `proof_decision`, `audit_status`, `original_score`, `current_score`, `audit_closed`) | `403`, `409` (`STALE_PROOF_TARGET`, `TASK_ALREADY_RESOLVED`, `IDEMPOTENCY_CONFLICT`), `412`, `422` | Exact `proof_id` verified `pending`; reject -> `in_progress` (no score credit); accept -> `resolved`, credits weight once; final task atomically sets audit `closed` |

### F. Analytics (`ADMIN`, `AUDITOR`, `DEALER` strictly role-scoped)

| Method & Route | Status | Query Filters | Success | Notes & Invariants |
|---|---|---|---|---|
| `GET /api/v1/analytics/overview` | **New** | `outlet_id`, `region`, `checklist_id`, `checklist_version`, `date_from`, `date_to` (IST) | `200` (`AnalyticsOverviewDto`: KPI counts, `avg_original_score`, `avg_current_score`, `avg_paired_improvement`, `resolution_rate`, `critical_open_count`, `exclusions_count`) | `null` on empty denominators; dealers see own published outlet audits only; summary reconciles 1:1 with drilldown |
| `GET /api/v1/analytics/categories` | **New** | Same cohort + IST date filters | `200` (`CategoryFailureStatsDto[]`: confirmed failure counts & rates, excludes pending submissions) | Reconciles with confirmed baseline `fail` rows |
| `GET /api/v1/analytics/trends` | **New** | Same cohort + IST date filters | `200` (`MonthlyTrendDto[]`: IST month bucket, scored count, avg original/current) | Compatible checklist versions only per cohort |
| `GET /api/v1/analytics/rankings` | **New** | `checklist_id`, `checklist_version`, `region`, `date_from`, `date_to` | `200` (`OutletRankingsResponse`: `outlets[]` with competition tie ranking, `regional_averages[]`, `excluded_unscorable_or_superseded[]`) | Uses latest approved original per outlet per compatible version; regional mean weights each outlet once |
| `GET /api/v1/analytics/corrective-actions` | **New** | Same cohort + IST filters | `200` (`CorrectiveActionMetricsDto`: open/awaiting/resolved/overdue counts, resolution rate, avg time-to-resolve, repeat failures) | Separates overdue by UTC comparison |
| `GET /api/v1/analytics/drilldown` | **New** | Cohort filters + `metric` + `page`, `page_size` | `200` (`PaginatedResponse<AnalyticsDrilldownRowDto>`) | Auditable underlying rows matching summary totals |

### G. Notifications (Authenticated Caller-Scoped)

| Method & Route | Status | Success | Notes |
|---|---|---|---|
| `GET /api/v1/notifications?unread_only=&page=1&page_size=20` | **New** | `200` (`NotificationsInboxResponse`: `{ items, total, page, page_size, total_pages, unread_count }`) | Only returns notifications owned by active caller (`user_id`); includes authorized `deep_link` |
| `GET /api/v1/notifications/unread-count` | **New** | `200` (`{ "unread_count": int }`) | Fast badge polling |
| `POST /api/v1/notifications/{notification_id}/read` | **New** | `200` (`NotificationDto`: `read_at` set, history preserved) | CSRF + Origin required; verifies ownership (`403`/`404` otherwise); never deletes notification |

### H. Reports (Server-Side Private PDF Snapshots)

| Method & Route | Status | Auth & Ownership | Success & Failure Codes | Notes |
|---|---|---|---|---|
| `POST /api/v1/audits/{audit_id}/reports` | **New** | Role-scoped (`ADMIN`, assigned `AUDITOR`, assigned `DEALER` once baseline exists) | `202` or `200` (`ReportSnapshotDto`: cached if `(snapshot_ref, audience, renderer_version)` matches; else `queued`/`generating`) | `Idempotency-Key` supported; `report_type` in `"baseline" \| "interim" \| "final"` |
| `GET /api/v1/audits/{audit_id}/reports` | **New** | Role-scoped | `200` (`ReportSnapshotListDto`) | Lists audience-permitted snapshots cleanly |
| `GET /api/v1/reports/{report_id}` | **New** | Role-scoped (rechecked!) | `200` (`ReportSnapshotDto`: `status`, `sha256_hex`, `error_code`) | `403` immediately after reassignment or dealer mismatch |
| `POST /api/v1/reports/{report_id}/retry` | **New** | Role-scoped (`AUDITOR`/`ADMIN`/`DEALER` permitted for audience) | `202` (`ReportSnapshotDto`) | Only allowed when `status == "failed"` |
| `GET /api/v1/reports/{report_id}/download` | **New** | Role-scoped (rechecked!) | `200` `application/pdf` with `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`, sanitized `Content-Disposition: attachment; filename="..."` | Strips raw AI notes/internal traces on `dealer` audience snapshots |

### I. Analysis Jobs (Role-Scoped Worker Visibility & Safe Retry)

| Method & Route | Status | Auth & Ownership | Success | Notes |
|---|---|---|---|---|
| `GET /api/v1/audits/{audit_id}/jobs` | **New** | Assigned `AUDITOR`, `ADMIN` (`DEALER -> 403`) | `200` (`AuditJobsListDto`: jobs by submission, task proof, `job_purpose`, `processing_status`, `error_code`, `retryable`, provider availability) | Never exposes raw secrets or external payloads |
| `POST /api/v1/jobs/{job_id}/retry` | **New** | Assigned `AUDITOR`, `ADMIN` | `202` (`AnalysisJobDto`) | Only valid when `processing_status IN ("provider_unavailable", "failed")` AND retryable/eligible with valid privacy consent; never forces retries on `manual_only` or denied consent (`409 PRIVACY_CONSENT_REQUIRED`) |
