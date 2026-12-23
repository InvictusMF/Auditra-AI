# Batch 3 State Transition Specifications

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

This document defines all 11 lifecycle state machines and non-negotiable transition invariants for Batch 3. Legacy Batch 2 `review_completed` records remain readable without retroactive scoring or synthetic tasks.

---

## 1. Audit Lifecycle (`audits.status`)

**Allowed PostgreSQL Check Values:**
`('assigned', 'in_progress', 'submitted', 'in_review', 'retake_requested', 'resubmitted', 'review_completed', 'correction_open', 'closed', 'superseded')`

| From Status | Permitted Next Status | Triggering Actor & Action | Required Guards |
|---|---|---|---|
| `assigned` | `in_progress` | Assigned `DEALER` (upload evidence / save draft) | Active dealer owns outlet |
| `assigned` | `submitted` | Assigned `DEALER` (`POST /submissions` initial) | All required view slots covered across batches (`0` pending upload intents) |
| `in_progress` | `submitted` | Assigned `DEALER` (`POST /submissions` initial) | Complete view coverage (`0` open upload intents) |
| `submitted` | `in_review` | Assigned `AUDITOR` (record first decision) | Active assigned auditor != outlet dealer |
| `submitted` | `retake_requested` | Assigned `AUDITOR` (`request_retake`) | Non-empty reason + future `retake_due_at` |
| `submitted` | `review_completed` | Assigned `AUDITOR` (`v2` only `complete-review`) | Forbidden on `lifecycle_version="v3"` |
| `submitted` | `correction_open` | Assigned `AUDITOR` (`v3` baseline approval) | `T > 0`, `>=1` confirmed failure with complete task spec, `0` pending/retake rules, `If-Match` + `Idempotency-Key` |
| `submitted` | `closed` | Assigned `AUDITOR` (`v3` baseline approval) | `T > 0`, `0` confirmed failures (`P == T`, score `100.0`), `0` pending/retake rules |
| `submitted` | `superseded` | `ADMIN` (`POST /supersede`) | **Strictly verified `T = 0` Unscorable** (`100%` rules decided as approved N/A, `0` pending/retake) + reason + `If-Match` + `Idempotency-Key` + linked replacement created |
| `in_review` | `retake_requested` | Assigned `AUDITOR` (`request_retake`) | Reason + future `retake_due_at` |
| `in_review` | `review_completed` | Assigned `AUDITOR` (`v2` only) | Forbidden on `v3` |
| `in_review` | `correction_open` | Assigned `AUDITOR` (`v3` baseline approval) | `T > 0`, `>=1` confirmed failure + valid task specs |
| `in_review` | `closed` | Assigned `AUDITOR` (`v3` baseline approval) | `T > 0`, `0` confirmed failures (`100.0`) |
| `in_review` | `superseded` | `ADMIN` (`POST /supersede`) | **Strictly verified `T = 0` Unscorable** (`all rules approved N/A`, `0` pending/retake) + reason + `If-Match` + `Idempotency-Key` + linked replacement created |
| `retake_requested` | `resubmitted` | Assigned `DEALER` (`POST /submissions` `retake`) | All open retake rules satisfied |
| `resubmitted` | `in_review` | Assigned `AUDITOR` (record decision) | Prior decisions on untouched rules preserved |
| `resubmitted` | `retake_requested` | Assigned `AUDITOR` (`request_retake`) | Reason + future `retake_due_at` |
| `resubmitted` | `review_completed` | Assigned `AUDITOR` (`v2` only) | Forbidden on `v3` |
| `resubmitted` | `correction_open` | Assigned `AUDITOR` (`v3` baseline approval) | `T > 0`, `>=1` failure |
| `resubmitted` | `closed` | Assigned `AUDITOR` (`v3` baseline approval) | `T > 0`, `0` failures (`100.0`) |
| `resubmitted` | `superseded` | `ADMIN` (`POST /supersede`) | **Strictly verified `T = 0` Unscorable** (`all rules approved N/A`, `0` pending/retake) + reason + `If-Match` + `Idempotency-Key` + linked replacement created |
| `correction_open` | `closed` | System (atomic on last resolved task) | Every issued corrective task for this audit has `status == "resolved"` |
| `review_completed` | *(terminal)* | Immutable historical Batch 2 read-only | Never gains Batch 3 tasks or backfill |
| `closed` | *(terminal)* | Immutable post-closure | Any new issue requires creating a new linked follow-up audit |
| `superseded` | *(terminal)* | Historical audit preserved + excluded from active metrics | Points to `superseded_by_audit_id` |

> **Unscorable Representation & Strict `supersede` Policy:** Rather than adding an ambiguous score column, an audit with `T = 0` (all rules approved N/A, `0` pending/retake) cannot be approved (`409 AUDIT_UNSCORABLE`, surfaced in `/approval-preview` with `unscorable: true`). **Only verified `T = 0` Unscorable audits may transition via `POST /supersede`** to `superseded` with `superseded_by_audit_id`; an admin reason alone MUST NOT supersede an otherwise scorable (`T > 0`) or incomplete audit (`409 AUDIT_NOT_UNSCORABLE`) unless a broader policy is explicitly agreed in a future contract revision.

---

## 2. Checklist Lifecycle (`checklists.status`)

| From | To | Actor & Guard |
|---|---|---|
| *(new)* | `draft` | `ADMIN` via create, `import`, or `clone` |
| `draft` | `draft` | `ADMIN` edits hierarchy, weights, severities, view slots, reference uploads |
| `draft` | `published` | `ADMIN` via `POST /publish`; requires `>=1` rule, positive weights, `>=1` required view, zero unresolved answer types, approved reference images where `reference_image_required=true` |
| `published` | *(immutable)* | Cannot edit or delete; mutations must `clone` to a fresh version string |

---

## 3. Submission Lifecycle (`submissions.status`)

| From | To | Actor & Guard |
|---|---|---|
| *(new)* | `draft` | Auto-created on first `PUT /draft`, `POST /upload-batches`, or `POST /evidence` |
| `draft` | `draft` | Upload finalize, `link-views`, delete draft link, save N/A requests |
| `draft` | `submitted` | `POST /submissions` (atomic under audit row lock; `0` pending upload intents, all required views covered); becomes immutable |
| `submitted` | *(immutable)* | Historical evidence manifests preserved forever; retakes create `submission_version + 1` |

---

## 4. Retake Lifecycle (`retake_requests.status`)

| From | To | Actor & Guard |
|---|---|---|
| *(new)* | `open` | Assigned `AUDITOR` via `request_retake` (pre-approval ONLY; never becomes a scored corrective task) |
| `open` | `resubmitted` | Assigned `DEALER` via `POST /submissions` (`submission_type="retake"`) covering all open retakes |
| `resubmitted` | `open` | Assigned `AUDITOR` requests another retake for the same rule |
| `resubmitted` | `resolved` | Assigned `AUDITOR` accepts outcome or approves baseline (`complete-review`) |

---

## 5. Corrective Task Lifecycle (`corrective_tasks.status`)

| From | To | Triggering Action | Critical Guard |
|---|---|---|---|
| *(new)* | `open` | Atomic on `v3` baseline approval (`1` task per confirmed original failure) | Pre-approval retakes never create corrective tasks |
| `open` | `in_progress` | Assigned `DEALER` (`POST /tasks/{id}/start`) | Active outlet dealer only |
| `open` | `awaiting_verification` | Assigned `DEALER` (`POST /tasks/{id}/proof`) — allowed direct transition | Requires non-empty finalized `evidence_ids` |
| `in_progress` | `awaiting_verification` | Assigned `DEALER` (`POST /tasks/{id}/proof`) | Rejects if another pending proof already exists (`409 PROOF_ALREADY_PENDING`) |
| `awaiting_verification` | `in_progress` | Assigned `AUDITOR` (`POST /tasks/{id}/decision` with `decision="reject"`) | Requires non-empty `reason`; targets exact `pending` `proof_id`; zero score credit |
| `awaiting_verification` | `resolved` | Assigned `AUDITOR` (`POST /tasks/{id}/decision` with `decision="accept"`) | Requires exact `pending` `proof_id` & `reason`; credits weight **once** (`verified_credit_granted = true`); if remaining open tasks `== 0`, atomically transitions audit `correction_open -> closed` |
| `resolved` | *(terminal)* | Immutable | Cannot be re-opened or credited twice (`409 TASK_ALREADY_RESOLVED`) |

---

## 6. Correction Proof Attempt Lifecycle (`correction_proof_attempts.status`)

| From | To | Actor & Guard |
|---|---|---|
| *(new)* | `pending_verification` | Assigned `DEALER` (`POST /tasks/{id}/proof`) |
| `pending_verification` | `rejected` | Assigned `AUDITOR` (`decision="reject"` on exact `proof_id` with reason) |
| `pending_verification` | `accepted` | Assigned `AUDITOR` (`decision="accept"` on exact `proof_id` with reason) |
| `pending_verification` | `superseded` | If a controlled proof replacement flow replaces an unreviewed attempt (any decision targeting a non-pending `proof_id` MUST return **`409 STALE_PROOF_TARGET`**) |
| `rejected` / `accepted` / `superseded` | *(terminal)* | Immutable attempt history preserved for PDFs and analytics |

---

## 7. Upload Batch Lifecycle (`upload_batches.status`)

| From | To | Guard |
|---|---|---|
| *(new)* | `open` | `POST /audits/{id}/upload-batches` (`max_images = 20` per batch) |
| `open` | `open` | Finalized upload intents increment `image_count <= 20` (`21st` rejected with `409 BATCH_IMAGE_LIMIT_EXCEEDED`) |
| `open` | `sealed` | `POST /submissions` seals open batches in the finalized submission |
| `open` | `expired` | Cleanup job on abandoned orphaned drafts outside active submissions |

---

## 8. Upload Intent Lifecycle (`upload_intents.status`)

| From | To | Guard |
|---|---|---|
| *(new)* | `issued` | `POST /upload-intents` checks parent `batch.revision`, reserves staging slot (`direct_put` sets `upload_url` & `required_headers`; `local_multipart` keeps `upload_url = null`, ttl `900s`) |
| `issued` | `finalized` | `POST /upload-intents/{id}/finalize` passes auth, SHA-256, magic bytes, full Pillow decode, 25 MP, dHash; creates immutable `evidence` once and binds `finalized_evidence_id` |
| `issued` | `expired` | `now_utc > expires_at` -> finalize returns `410 UPLOAD_INTENT_EXPIRED`; expired grants are never re-opened on the same ID — safe renewal creates a fresh `issued` intent with `supersedes_intent_id` under batch row lock without creating duplicate `evidence` |
| `issued` | `failed` | Corrupt bytes / SHA-256 mismatch / media mismatch (`400`/`409`/`415`), cleans up staging file |
| `finalized` | *(terminal)* | Replay with matching `Idempotency-Key` returns cached DTO after auth check; renewal/reuse fails `409 INTENT_ALREADY_FINALIZED` |

---

## 9. Analysis Job Lifecycle (`analysis_jobs.status`)

| From | To | Owner & Guard |
|---|---|---|
| *(new)* | `pending` | Created atomically on `/submissions` (`initial`/`retake`) or `/tasks/{id}/proof` (`correction_comparison`) |
| `pending` | `completed` | **Worker short-circuit (`0` Gemini calls):** applies cleanly to either `manual_only` rules OR `privacy_disposition IN ('blocked_consent_absent', 'blocked_consent_withdrawn', 'blocked_uncertain_masking', 'blocked_insufficient_clearance')`; persists `processing_status = "completed"`, `proposed_outcome = "needs_review"`, `error_code = null`, `retryable = false`, leaving manual auditor review active with zero false provider outage |
| `pending` | `processing` | Worker (`FOR UPDATE SKIP LOCKED`, only when `manual_only` is false AND `privacy_disposition == 'cleared'`) sets `claim_token`, `lease_expires_at`, increments `attempt_count` |
| `processing` | `pending` | Lease expired or retryable vision failure (`attempt_count < max_attempts=3`) with `Retry-After` / backoff |
| `processing` | `completed` | Fenced write matching `claim_token`; produces immutable `analysis_findings` (late completion never overwrites newer `submission_version` or existing human decision) |
| `processing` | `provider_unavailable` | Actual Gemini transient exhaustion or quota/auth/credential outage (`proposed_outcome=null`, typed vision error code e.g. `service_unavailable` / `missing_credentials`) |
| `processing` | `failed` | Non-retryable invalid image, malformed JSON, `invalid_evidence_ref`, missing required reference |
| `completed` (privacy-blocked) | `pending` | Explicit `POST /jobs/{id}/retry` ONLY allowed after privacy prerequisite changes (`privacy_consents` granted / masking cleared); returns `409 PRIVACY_CONSENT_REQUIRED` while prerequisite remains unmet |
| `provider_unavailable` / `failed` | `pending` | Manual authorized retry (`POST /jobs/{id}/retry`) only when retryable/remediated AND `privacy_disposition == 'cleared'` |

---

## 10. Report Snapshot Lifecycle (`report_snapshots.status`)

| From | To | Guard |
|---|---|---|
| *(new)* | `queued` | `POST /audits/{id}/reports` if cache miss on `(audit_id, report_type, snapshot_ref, audience, renderer_version)` |
| `queued` | `generating` | Background generator locks snapshot row |
| `generating` | `ready` | Private PDF persisted with `storage_key`, `byte_size`, `sha256_hex` |
| `generating` | `failed` | Generation timeout / render error; error code persisted safely |
| `failed` | `queued` | `POST /reports/{id}/retry` |
| `ready` | *(immutable)* | Baseline PDFs remain permanently immutable and downloadable after corrections |

---

## 11. Notification Lifecycle (`notifications.read_at`)

| State | Permitted Next | Guard |
|---|---|---|
| `unread` (`read_at IS NULL`) | `read` (`read_at = now_utc`) | Active recipient only (`POST /notifications/{id}/read`); idempotent replay preserves earliest `read_at` |
| `read` | *(immutable)* | Never deleted on read; deep links always recheck active permissions on target resource load |
