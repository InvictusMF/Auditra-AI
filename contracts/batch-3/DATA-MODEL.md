# Batch 3 Additive PostgreSQL Data Model Specification

> **Status:** `DRAFT — PENDING FRONTEND AND VISION INTEGRATION REVIEW`

This specification extends Alembic revision `20261215_0003` additively (`20261220_0004_*`) while preserving all existing Batch 1–2 rows, constraints, and `image/webp` compatibility.

---

## 1. Additive Extensions to Existing Batch 1–2 Tables

| Existing Table | Proposed Additive Columns / Constraint Updates | Purpose & Legacy Preservation |
|---|---|---|
| `checklists` | `source_kind VARCHAR(32) NOT NULL DEFAULT 'manual'`, `source_fingerprint VARCHAR(64) NULL` | Tracks manual vs imported template origin & rerun deduplication; historical checklists default `'manual'` |
| `checklist_rules` | `focus_area_id VARCHAR(64) FK`, `source_group_id VARCHAR(64) NULL`, `source_focus_id VARCHAR(64) NULL`, `source_question_id VARCHAR(64) NULL`, `stable_key VARCHAR(128) NULL`, `verification_mode VARCHAR(24) NOT NULL DEFAULT 'visual_only'`, `coverage_rule VARCHAR(32) NOT NULL DEFAULT 'all_required_views'`, `subject_linkage VARCHAR(128) NULL`, `retake_guidance TEXT NULL`, `answer_type_status VARCHAR(24) NOT NULL DEFAULT 'confirmed'`, `allowed_evidence_types JSONB NOT NULL DEFAULT '["image/jpeg","image/png"]'`, `reference_approved_by VARCHAR(64) FK NULL`, `reference_approved_at TIMESTAMPTZ NULL`, `rule_fingerprint VARCHAR(64) NULL` | Preserves string dotted source IDs (`54` questions) without float coercion or renumbering; links focus area & verification mode |
| `audits` | `lifecycle_version VARCHAR(8) NOT NULL DEFAULT 'v2'`, `revision INTEGER NOT NULL DEFAULT 1`, `superseded_by_audit_id VARCHAR(64) FK NULL`, `supersedes_audit_id VARCHAR(64) FK NULL`, `supersede_reason TEXT NULL`, `closed_at TIMESTAMPTZ NULL`, `unscorable_at TIMESTAMPTZ NULL`; expand `ck_audits_status` to include `'correction_open'`, `'closed'`, `'superseded'`; add `ck_audits_lifecycle_version`, `ck_audits_revision_positive` | Protects Batch 1–2 rows as `lifecycle_version = 'v2'`; zero synthetic score/task backfill |
| `audit_rules` | `focus_area_title_snapshot VARCHAR(255) NULL`, `source_question_id_snapshot VARCHAR(64) NULL`, `verification_mode_snapshot VARCHAR(24) NOT NULL DEFAULT 'visual_only'`, `reference_sha256_snapshot VARCHAR(64) NULL`, `rule_fingerprint VARCHAR(64) NOT NULL DEFAULT ''`, `suppressed_region_ids JSONB NOT NULL DEFAULT '[]'::jsonb` | Freezes complete Batch 3 hierarchy, reference hash, and fingerprint at assignment time for repeat detection |
| `evidence` | `batch_id VARCHAR(64) FK NULL`, `intent_id VARCHAR(64) FK NULL`, `perceptual_hash_hex VARCHAR(16) NULL`, `exif_orientation INTEGER NULL`, `width INTEGER NULL`, `height INTEGER NULL`, `derived_privacy_key VARCHAR(255) NULL`, `privacy_redacted_at TIMESTAMPTZ NULL`, `training_excluded BOOLEAN NOT NULL DEFAULT FALSE` | Records pHash for reuse checks, EXIF dimensions, batch/intent origin, and training exclusion; preserves legacy `image/webp` rows cleanly |
| `analysis_jobs` | `job_purpose VARCHAR(32) NOT NULL DEFAULT 'initial_review'`, `verification_mode VARCHAR(24) NOT NULL DEFAULT 'visual_only'`, `proof_id VARCHAR(64) FK NULL`, `input_version INTEGER NOT NULL DEFAULT 1` | Distinguishes initial/retake vs correction proof comparison & `manual_only`; includes composite uniqueness on active `(job_purpose, submission_id, proof_id, rule_id, input_version)` |

---

## 2. New Normalized Batch 3 Tables

### Template Hierarchy & View Slots
1. **`checklist_groups`**: `group_id (PK)`, `checklist_id`, `checklist_version`, `source_group_id (VARCHAR(64) NULL)`, `title`, `display_order >= 1`. Composite FK to `checklists`. Unique `(checklist_id, checklist_version, group_id)`.
2. **`focus_areas`**: `focus_area_id (PK)`, `checklist_id`, `checklist_version`, `group_id`, `source_focus_id (VARCHAR(64) NULL)`, `title`, `display_order >= 1`. Unique `(checklist_id, checklist_version, focus_area_id)`.
3. **`required_view_slots`**: `view_slot_id (PK)`, `checklist_id`, `checklist_version`, `rule_id`, `slot_label`, `required_count >= 1`, `display_order >= 1`, `reuse_group VARCHAR(64) NULL` (explicitly controls compatible same-audit photo reuse across linked view slots!).

### Multi-Batch Uploads, Staged Intents & Reuse
4. **`upload_batches`**: `batch_id (PK)`, `audit_id (FK audits CASCADE)`, `submission_id (FK submissions)`, `submission_type ('initial'|'retake')`, `status ('open'|'sealed'|'expired')`, `max_images INT CHECK (= 20)`, `created_by (FK accounts)`, `created_at`, `sealed_at`.
5. **`upload_intents`**: `intent_id (PK)`, `batch_id (FK upload_batches)`, `audit_id`, `rule_id`, `view_slot_id NULL`, `company_id`, `uploaded_by (FK accounts)`, `declared_media_type ('image/jpeg'|'image/png')`, `declared_byte_size (1..10485760)`, `declared_sha256_hex`, `staging_storage_key (UNIQUE)`, `status ('issued'|'finalized'|'expired'|'failed')`, `expires_at`, `finalized_evidence_id NULL`, `created_at`. Index on `(status, expires_at)` for deterministic cleanup.
6. **`submission_evidence_links`**: Extends/augments `submission_evidence` with `(submission_id, audit_id, rule_id, view_slot_id, evidence_id)` (`UNIQUE(submission_id, rule_id, view_slot_id, evidence_id)`) allowing safe compatible same-audit reuse across explicit slots.
7. **`reuse_candidates`**: `candidate_id (PK)`, `audit_id (FK audits)`, `rule_id`, `evidence_id (FK evidence)`, `matched_evidence_id (FK evidence)`, `same_outlet BOOLEAN`, `method ('sha256'|'dhash_64')`, `hamming_distance INT CHECK (>=0)`, `disposition ('pending_review'|'valid_shared_view'|'valid_coincidental_similarity'|'flag_reused_invalid')`, `reviewed_by (FK accounts NULL)`, `disposition_note TEXT NULL`, `reviewed_at`. Unique `(audit_id, rule_id, evidence_id, matched_evidence_id)`.

### Runtime Privacy, Consent & Dataset Export Governance
8. **`privacy_consents`**: `consent_id (PK)`, `audit_id (FK audits)`, `company_id`, `granted_by (FK accounts)`, `external_processing_consented BOOLEAN`, `withdrawn_at TIMESTAMPTZ NULL`, `training_export_permitted BOOLEAN NOT NULL DEFAULT FALSE`, `created_at`.
9. **`evidence_derivations`**: `derivation_id (PK)`, `evidence_id (FK evidence NULL)`, `proof_evidence_id NULL`, `reference_image_id NULL`, `storage_key (UNIQUE)`, `sha256_hex`, `exif_stripped BOOLEAN`, `normalized_orientation INT`, `masked_regions JSONB`, `manual_fallback_triggered BOOLEAN NOT NULL DEFAULT FALSE`, `fallback_reason TEXT NULL`, `consent_id (FK privacy_consents NULL)`, `created_at`.
10. **`training_export_exclusions`**: Tracks withdrawal/retention/exclusion requests (`exclusion_id`, `scope_type ('company'|'outlet'|'audit'|'evidence')`, `scope_id`, `reason`, `excluded_by`, `created_at`) enforcing disabled-by-default export governance.

### Baseline Approvals, Scoring & Corrective Tasks
11. **`audit_baselines`**: `baseline_id (PK)`, `audit_id (FK audits RESTRICT, UNIQUE(audit_id))`, `company_id`, `outlet_id`, `approved_by (FK accounts RESTRICT)`, `approved_at`, `audit_revision INT`, `total_scorable_weight_t INT CHECK (t >= 1)`, `passed_weight_p INT CHECK (p >= 0)`, `failed_weight_f INT CHECK (f >= 0)`, `exempt_weight INT CHECK (exempt_weight >= 0)`, `coverage_numerator INT`, `original_score_num INT`, `original_score_den INT`, `original_score_display VARCHAR(10)`, `original_grade VARCHAR(32)`, `unresolved_critical_count INT DEFAULT 0`, `summary_note TEXT NULL`. (`UNIQUE(audit_id)` strictly guarantees at most **1 immutable baseline** per audit!)
12. **`audit_baseline_items`**: `item_id (PK)`, `baseline_id (FK audit_baselines RESTRICT)`, `audit_id`, `rule_id`, `weight_snapshot INT CHECK (weight_snapshot >= 1)`, `severity_snapshot`, `rule_fingerprint`, `final_outcome ('pass'|'fail'|'not_applicable')`, `is_repeat_failure BOOLEAN NOT NULL DEFAULT FALSE`. Unique `(baseline_id, rule_id)`.
13. **`corrective_tasks`**: `task_id (PK)`, `audit_id (FK audits RESTRICT)`, `baseline_id (FK audit_baselines RESTRICT)`, `company_id`, `outlet_id`, `rule_id`, `owner_user_id (FK accounts RESTRICT)`, `issued_by (FK accounts RESTRICT)`, `status ('open'|'in_progress'|'awaiting_verification'|'resolved')`, `weight_snapshot INT CHECK (>= 1)`, `severity ('critical'|'major'|'minor')`, `instruction TEXT NOT NULL`, `proof_requirement TEXT NOT NULL`, `due_at TIMESTAMPTZ NOT NULL`, `verified_credit_granted BOOLEAN NOT NULL DEFAULT FALSE`, `resolved_by (FK accounts NULL)`, `resolved_at TIMESTAMPTZ NULL`, `created_at`. **`UNIQUE(baseline_id, rule_id)`** enforces strictly one task per original failed rule! Partial check: `verified_credit_granted = TRUE` iff `status = 'resolved'`.
14. **`correction_proof_attempts`**: `proof_id (PK)`, `task_id (FK corrective_tasks RESTRICT)`, `audit_id`, `attempt_number INT CHECK (>= 1)`, `submitted_by (FK accounts)`, `evidence_ids JSONB NOT NULL`, `note TEXT NULL`, `status ('pending_verification'|'accepted'|'rejected'|'superseded')`, `submitted_at`. `UNIQUE(task_id, attempt_number)`. Partial unique index enforcing at most **one** `pending_verification` proof per `task_id`!
15. **`proof_verification_decisions`**: `decision_id (PK)`, `proof_id (FK correction_proof_attempts RESTRICT, UNIQUE(proof_id))`, `task_id (FK corrective_tasks RESTRICT)`, `auditor_user_id (FK accounts RESTRICT)`, `decision ('accept'|'reject')`, `reason TEXT NOT NULL`, `decided_at`. (`UNIQUE(proof_id)` strictly guarantees at most 1 decision per proof attempt!).

### Repeat Fingerprints, Notifications, Reports & Scoped Idempotency
16. **`outlet_rule_streaks`**: `(outlet_id, rule_fingerprint)` tracking `consecutive_fail_count` across consecutive approved baselines (`last_audit_id`, `last_baseline_id`, `updated_at`), resetting cleanly on `pass`, `not_applicable`, or changed `rule_fingerprint`.
17. **`notifications`**: `notification_id (PK)`, `company_id`, `recipient_user_id (FK accounts CASCADE)`, `audit_id NULL`, `task_id NULL`, `event_type`, `dedupe_key VARCHAR(255) NOT NULL`, `title`, `message`, `deep_link`, `read_at TIMESTAMPTZ NULL`, `created_at`. **`UNIQUE(recipient_user_id, dedupe_key)`** guarantees zero duplicate alerts per `(event, recipient, deadline_revision)`.
18. **`report_snapshots`**: `report_id (PK)`, `audit_id (FK audits CASCADE)`, `company_id`, `report_type ('baseline'|'interim'|'final')`, `snapshot_ref VARCHAR(128)`, `audience ('internal_auditor'|'dealer')`, `renderer_version VARCHAR(32)`, `status ('queued'|'generating'|'ready'|'failed')`, `storage_key NULL`, `byte_size NULL`, `sha256_hex NULL`, `error_code NULL`, `requested_by`, `created_at`, `completed_at`. **`UNIQUE(audit_id, report_type, snapshot_ref, audience, renderer_version)`** enforces immutable deterministic caching!
19. **`idempotency_records`**: `record_id (PK)`, `company_id`, `actor_user_id`, `endpoint_key`, `resource_id`, `idempotency_key`, `request_fingerprint VARCHAR(64) NOT NULL`, `response_status INT NOT NULL`, `response_body JSONB NOT NULL`, `created_at`, `expires_at`. **`UNIQUE(company_id, actor_user_id, endpoint_key, resource_id, idempotency_key)`** isolates idempotency across tenants, actors, endpoints, and audits.

---

## 3. Upgrade, Rollback & Legacy Preservation Strategy

1. **Zero Silent Backfill:** Upgrading `20261215_0003 -> 20261220_0004` adds nullable columns and default `'v2'` on existing `audits`. Zero historical `review_completed` audits are rewritten into `closed` or given synthetic scores or tasks.
2. **Legacy `image/webp` Integrity:** `ck_evidence_media_type` continues permitting `'image/webp'` for existing reads (`GET /api/v1/evidence/{id}/file`) while Batch 3 write endpoints restrict new evidence/reference/proof uploads to `'image/jpeg'` and `'image/png'`.
3. **Tenant & Deletion Policies:** Every operational table includes `company_id` or joins cleanly through `audits`/`outlets` with `RESTRICT` on approved financial/compliance history (`audit_baselines`, `corrective_tasks`, `correction_proof_attempts`).
4. **Safe Rollback & Restoration Plan:**
   - Pre-upgrade backup (`pg_dump --format=custom --no-owner auditra_db > pre_b3_backup.dump`).
   - Verified downgrade path (`alembic downgrade 20261215_0003`) reverses only additive columns/tables if aborted prior to Batch 3 production writes; once Batch 3 audits exist, production recovery uses database snapshot restoration (`pg_restore`) to prevent dropping committed baselines or proofs.
