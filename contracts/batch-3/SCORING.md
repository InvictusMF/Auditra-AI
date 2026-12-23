# Batch 3 Deterministic Scoring, Concurrency & Idempotency Specification

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

---

## 1. Exact Rational Scoring Definitions

All authoritative calculations in Python MUST use exact rational arithmetic (`fractions.Fraction` over integer `weight_snapshot` inputs). Binary floating-point (`float`) MUST NOT be used to accumulate totals, compare grade thresholds, or compute percentages before rounding.

Let the frozen `audit_rules` of an audit have integer positive weights $w_i \ge 1$:
- **$T$ (Total Scorable Weight):** $\sum_{i} w_i - \sum_{i \in \text{Approved N/A}} w_i$
- **$P$ (Confirmed Pass Weight):** $\sum_{i \in \text{Confirmed Pass}} w_i$
- **$F$ (Confirmed Fail Weight):** $\sum_{i \in \text{Confirmed Fail}} w_i$
- **$V$ (Distinct Verified Resolution Weight):** $\sum_{k \in \text{Resolved Corrective Tasks}} w_k$, where each original failed rule can contribute its weight **at most once**.

### Exact Formulas

| Metric | Availability | Formula (`Fraction`) | Display Formatting |
|---|---|---|---|
| **Coverage (%)** | Pre-approval & post-approval (`T > 0`) | $\text{Coverage} = \frac{100 \cdot (P + F)}{T}$ | `ROUND_HALF_UP` to 1 decimal place |
| **Original Score (%)** | Baseline approval & forever immutable (`T > 0`) | $\text{Original} = \frac{100 \cdot P}{T}$ | `ROUND_HALF_UP` to 1 decimal place |
| **Current Score (%)** | Baseline approval (`= Original`) & post-task resolution (`T > 0`) | $\text{Current} = \frac{100 \cdot (P + V)}{T}$ | `ROUND_HALF_UP` to 1 decimal place |
| **Simulated Score (%)** | Read-only `/simulate-score` (`T > 0`) | $\text{Simulated} = \frac{100 \cdot (P + V + S_{\text{selected}})}{T}$ | `ROUND_HALF_UP` to 1 decimal place (`S_selected` = distinct weights of selected unresolved tasks on this audit) |

### Grade Bands *(Project Policy Assumption Pending Company Approval)*
Grade evaluation compares the **exact unrounded rational score** BEFORE applying `ROUND_HALF_UP` display rounding:
- `Excellent`: exact score $\ge 90$
- `Good`: $75 \le \text{exact score} < 90$
- `Needs improvement`: $60 \le \text{exact score} < 75$
- `Poor`: exact score $< 60$

> **Independent Critical Risk Invariant:** The count and list of unresolved `critical`-severity failures (`unresolved_critical_count`, `has_unresolved_critical_risk`) are always tracked and surfaced independently of the percentage grade (e.g., an audit scoring `95.0` `Excellent` with one `5`-weight critical open task still reports `has_unresolved_critical_risk = true`).

### Score Boundaries
- **When $T = 0$ (all rules approved N/A):** The audit is `Unscorable`. Approval MUST fail with `409 AUDIT_UNSCORABLE` and emit no official score. Admins resolve this by calling `POST /api/v1/audits/{id}/supersede`.
- **When $P + F < T$ (pending rules remain):** No official original/current score exists (`original_score = null`, `current_score = null`, `grade = null`); return only `coverage_percent` and `pending_weight`.
- **AI Isolation:** AI findings (`analysis_findings`) NEVER enter $P$, $F$, $T$, $V$, or `grade`. Only persisted `human_review_decisions` (`final_outcome` confirmed by assigned auditor) and `corrective_tasks` (`status="resolved"` via exact pending `proof_id`) affect scoring.

---

## 2. All 16 Deterministic Verification Vectors

| # | Scenario Setup | Exact Unrounded Math | Expected Output & Behavior |
|---|---|---|---|
| **1** | Weights `[20, 20, 15, 15, 15, 15]` (`T = 100`) | Baseline total = `100` | Frozen rule sum verified (`100`) |
| **2** | Confirmed fail `r_sign` (`20`) and `r_labels` (`15`); rest pass (`65`) | `P = 65, F = 35, T = 100` | Ready for approval (`100.0%` coverage), requires `2` task specs |
| **3** | Baseline approval succeeds (`aud_demo_01`) | `100 * 65 / 100 = 65` | `original_score = 65.0`, `current_score = 65.0`, `grade = "Needs improvement"`, `status = "correction_open"`, `2` open tasks |
| **4** | Verify & accept proof for `task_sign` (`20`) | `V = 20`, `100 * (65 + 20) / 100 = 85` | `current_score = 85.0`, `original_score = 65.0`, `grade = "Good"`, `status = "correction_open"` (`task_labels` still open) |
| **5** | Reject proof for `task_labels` (`15`) with reason | `V` stays `20` | `current_score` stays `85.0`, task returns to `in_progress` |
| **6** | Accept replacement proof for `task_labels` (`15`) | `V = 20 + 15 = 35`, `100 * (65 + 35) / 100 = 100` | `current_score = 100.0`, `grade = "Excellent"`, `status = "closed"` atomically |
| **7** | Verify original score post-closure | Immutable baseline snapshot `P = 65` | `original_score` remains **`65.0`** (`audit_baselines` immutable) |
| **8** | Exempt `15` (`N/A`), fail `20`, pass `65` | `T = 100 - 15 = 85`, `P = 65`, `100 * 65 / 85 = 76.470588...` | Displayed `76.5`, grade `"Good"` |
| **9** | Pending `20` (no human decision), pass `80` | `T = 100`, `P = 80`, `F = 0`, `100 * 80 / 100 = 80` | `coverage_percent = 80.0`, `pending_weight = 20`, `original_score = null`, approval blocked `409 REVIEW_INCOMPLETE` |
| **10** | All rules confirmed `pass` (`P = 100, F = 0, T = 100`) | `100 * 100 / 100 = 100` | `original_score = 100.0`, `current_score = 100.0`, `0` tasks, immediate `status = "closed"` |
| **11** | All rules approved `not_applicable` (`T = 0`) | `T = 0` (`100 - 100`) | Approval blocked `409 AUDIT_UNSCORABLE`, `/approval-preview` sets `unscorable: true`, admin `supersede` permitted |
| **12** | Raw rational score equals `2249 / 25` (`89.96`) | Exact `89.96 < 90` | Displayed `90.0` (`ROUND_HALF_UP`), **`grade = "Good"`** (graded before display rounding!) |
| **13** | Concurrent / duplicate resolution attempt on already-resolved task | Existing `verified_credit_granted = true` | Rejected `409 TASK_ALREADY_RESOLVED`; **zero double credit** (`V` unchanged) |
| **14** | Simulator receives task ID belonging to another audit | Foreign `task_id` check | Rejected `422 FOREIGN_TASK_NOT_ALLOWED` |
| **15** | Simulator receives already-resolved task ID | Resolved check | Rejected `409 TASK_ALREADY_RESOLVED` |
| **16** | Valid read-only score simulation (`aud_demo_01` at `65.0`, select `task_sign` `20`) | `100 * (65 + 20) / 100 = 85` | Returns `simulated_score = 85.0`, `read_only = true`, **zero DB rows modified** |

---

## 3. Concurrency, Locking Order & Scoped Idempotency

### Required 10-Step Request Processing & Database Transaction Order (Every Audit/Task Mutation)
Never hold PostgreSQL locks or open transactions during Gemini requests, file streaming, or PDF rendering. Every stateful Batch 3 command executes strictly in this order:
1. **Authenticate and validate request security** (verify active session cookie, active account status, CSRF HMAC, and trusted `Origin` before touching entity locks).
2. **Lock the parent `audits` row and refresh current state** (`SELECT ... FROM audits WHERE audit_id = :id FOR UPDATE` + `populate_existing=True`).
3. **Reauthorize the current actor and resource scope** (verify current role and live outlet/auditor assignment — immediately catching mid-flight reassignment or account disable before replay!).
4. **Check the scoped idempotency record** `(company_id, actor_user_id, endpoint_key, resource_id, idempotency_key)`.
5. **Replay identical completed requests before rejecting the original revision as stale** (if the canonical request payload hash matches, return the original `200`/`201`/`202` receipt and entity IDs — see [`examples/approval-replay.json`](examples/approval-replay.json)).
6. **Reject changed payloads using the same key with `HTTP 409`** (`IDEMPOTENCY_CONFLICT` — see [`examples/error-idempotency-conflict.json`](examples/error-idempotency-conflict.json)).
7. **Validate revision (`If-Match` / `expected_revision`) for new commands** (note: missing mandatory `If-Match` / `Idempotency-Key` headers fail validation with `422 MISSING_MANDATORY_HEADER`, reserving `412` strictly for stale revisions).
8. **Return `HTTP 412` (`PRECONDITION_FAILED`) for stale new commands** (where `expected_revision != persisted revision` — see [`examples/error-stale-revision.json`](examples/error-stale-revision.json)).
9. **Lock child records deterministically** (`audit_rules` ordered by `rule_id`, `corrective_tasks` ordered by `task_id`, `correction_proof_attempts` ordered by `proof_id`) and validate domain invariants (`T > 0`, `0` open retakes, exact `proof_id`).
10. **Execute and persist the atomic operation** (increment `audits.revision += 1`, persist baseline/tasks/credits/events/notifications and idempotency receipt, then commit once).

### Exact Precedence Order (Deterministic HTTP Status Resolution)

Every mutating endpoint resolves competing error conditions in this strict order (no contradictory HTTP status codes):

| Order | Condition Checked | Status & Code | Rationale |
|---|---|---|---|
| **1** | Session invalid / expired / disabled (`401`), or bad CSRF / Origin (`403`) | `401` / `403` | Fails closed before DB locks or idempotency lookups |
| **2** | Acquire row lock (`SELECT ... FOR UPDATE` on parent `audits` -> child `upload_batches` / `submissions` / `corrective_tasks` -> `correction_proof_attempts`) | *(lock & refresh)* | Serializes concurrent writers deterministically (`populate_existing=True`) |
| **3** | Unauthorized caller / revoked role or outlet/auditor reassignment | **`403 FORBIDDEN`** | Checked BEFORE idempotency replay so revoked users cannot replay cached receipts |
| **4** | Scoped `Idempotency-Key` matches identical canonical payload hash | **`200`/`201`/`202` Exact Replay** | Replays exact saved response body (optional `X-Idempotent-Replay: true` header) **before** treating caller's original `If-Match` revision as stale! |
| **5** | Same scoped `Idempotency-Key` with different canonical payload hash | **`409 IDEMPOTENCY_CONFLICT`** | Blocks mutated retries under a used key before revision/state checks |
| **6** | Missing mandatory header (`If-Match` / `Idempotency-Key`), weak/non-integer `ETag` (`W/"..."`), `expected_revision` mismatch vs header, or `v2` `{}` payload on `v3` `complete-review` | **`422`** (`MISSING_MANDATORY_HEADER`, `VALIDATION_ERROR`, `APPROVAL_REQUIRES_V3_CONTRACT`) | Reserves `412` strictly for valid stale revision preconditions |
| **7** | Strong `If-Match: "<rev>"` != persisted authoritative `revision` | **`412 PRECONDITION_FAILED`** | Concurrent edit detected cleanly while preserving unsent UI edits |
| **8** | Target task already `resolved` (`POST /tasks/{id}/*`) | **`409 TASK_ALREADY_RESOLVED`** | Checked before child proof status whenever target task is terminal |
| **9** | Targeted `proof_id` != current `pending_verification` proof | **`409 STALE_PROOF_TARGET`** | Fires deterministically when task is `in_progress`/`awaiting_verification` and proof already decided/superseded |
| **10** | Domain/lifecycle guards (`AUDIT_LOCKED`, `INVALID_STATE_TRANSITION`, `AUDIT_UNSCORABLE`, `REVIEW_INCOMPLETE`) | **`409`** / **`422`** | Executes & commits atomically (`revision += 1`), saving idempotency receipt in the same transaction |

### Authoritative Revision Scopes: Chronological Lifecycle vs. Canonical `7 -> 8` Fixture
- **Full Chronological Lifecycle Revision Accounting (From Fresh `rev 1` Audit with `6` Rules & Consent Mutations):**
  Every `POST /consent` call (initial grant AND any later withdrawal or re-opt-in) acquires the `audits` row lock and advances **`audits.revision += 1`**:
  1. `audit.revision = 1`: `POST /api/v1/audits` (audit assigned).
  2. `audit.revision = 2`: `POST /audits/{id}/consent` (`external_processing_consent: true`, `If-Match: "1"`).
  3. *(Bounded Uploads & Draft Edits: `POST /upload-batches` checks parent `If-Match: "2"` and creates `batch.revision = 1`; `POST /upload-intents` / `finalize` advance `batch.revision` (`1 -> 2 -> ...`, returned as `UploadIntentDto.batch_revision`); draft edits/links advance `draft.revision` without churning `audits.revision`.)*
  4. `audit.revision = 3`: `POST /audits/{id}/submissions` (`initial`, `If-Match: "2"` -> [`examples/submission-receipt.json`](examples/submission-receipt.json), `revision: 3`, `draft_revision: 22`).
  5. *(Optional Consent Withdrawal / Re-grant: `POST /consent` with `external_processing_consent: false` requires `If-Match: "3"` and advances `audit.revision: 3 -> 4`; re-granting consent advances `4 -> 5`. Note: in a 6-rule audit continuing directly from `rev 3` without extra consent toggles, 6 sequential `POST /rules/{rule_id}/decision` calls advance `3 -> 4 -> 5 -> 6 -> 7 -> 8 -> 9`, and `POST /complete-review` advances `9 -> 10`.)*
- **Canonical Issue `#20` Baseline Approval & Correction Fixture (`aud_demo_01` Pre-Conditioned at `rev 6 -> 7 -> 8 -> 11`):**
  Separately from the fresh-from-`1` trace above, the pre-approval/approval fixture set pins Issue `#20`'s exact Given/When/Then baseline approval (`7 -> 8`):
  - **Pre-Approval States (`6 -> 7`):** [`approval-preview-blocked.json`](examples/approval-preview-blocked.json) (`revision: 6`, 5 rules decided, 1 pending) -> final rule decision -> [`approval-preview.json`](examples/approval-preview.json) (`revision: 7`).
  - **Baseline Approval (`7 -> 8`):** `POST /complete-review` (`If-Match: "7"`, `Idempotency-Key: "idem_app_1"`) advances `aud_demo_01` to `revision: 8` ([`approval-complete.json`](examples/approval-complete.json)) and creates `task_sign` (`revision: 1`) and `task_labels` (`revision: 1`) ([`task-creation.json`](examples/task-creation.json)). Identical retry with `If-Match: "7"` + `"idem_app_1"` returns [`examples/approval-replay.json`](examples/approval-replay.json) (**exact byte/field identity** to `approval-complete.json`, optional `X-Idempotent-Replay: true` header); changed payload returns `409`; stale new key with `If-Match: "7"` returns `412` ([`error-stale-revision.json`](examples/error-stale-revision.json)).
  - **Post-Approval Task & Closure Sequence (`task.revision` + `audit_revision: 8 -> 11`):** Every task mutation requires **mandatory strong `If-Match: "<task.revision>"`** + `Idempotency-Key`:
    1. `POST /tasks/task_sign/start` (`If-Match: "1"`) -> `task_sign.revision: 2` (`audit_revision` stays `8`).
    2. `POST /tasks/task_sign/proof-evidence` (`If-Match: "2"`) -> uploads `ev_new_1`, `task_sign.revision: 3`.
    3. `POST /tasks/task_sign/proof` (`If-Match: "3"`) -> creates `proof_1` (`awaiting_verification`), **`task_sign.revision: 4`**, `audit_revision: 8` ([`task-proof-submission.json`](examples/task-proof-submission.json)).
    4. `POST /tasks/task_sign/decision` (`If-Match: "4"`, `accept` `proof_1`) -> **`task_sign.revision: 5`**, **`audit_revision: 9`**, `current_score: 85.0` ([`task-proof-accept.json`](examples/task-proof-accept.json)).
    5. `POST /tasks/task_labels/start` (`If-Match: "1"`) -> `task_labels.revision: 2`; `proof-evidence` (`ev_new_2`, `If-Match: "2"`) -> `task_labels.revision: 3`; `proof` (`proof_labels_1`, `If-Match: "3"`) -> `task_labels.revision: 4` (`audit_revision` stays `9`).
    6. `POST /tasks/task_labels/decision` (`If-Match: "4"`, `reject` `proof_labels_1`) -> **`task_labels.revision: 5`**, **`audit_revision: 10`**, `current_score` stays `85.0` ([`task-proof-reject.json`](examples/task-proof-reject.json)).
    7. `POST /tasks/task_labels/proof-evidence` (`ev_new_3`, `If-Match: "5"`) -> `task_labels.revision: 6`; `proof` (`proof_labels_2`, `If-Match: "6"`) -> `task_labels.revision: 7`.
    8. `POST /tasks/task_labels/decision` (`If-Match: "7"`, `accept` `proof_labels_2`) -> **`task_labels.revision: 8` (`resolved`)**, **`audit_revision: 11`**, `current_score: 100.0`, **`audit_status: "closed"`** ([`task-proof-final-closure.json`](examples/task-proof-final-closure.json)).

### Edge Concurrency Cases
- **Simultaneous Double-Approval:** Thread A locks `audits`, approves (`7 -> 8`), commits idempotency receipt; Thread B acquires lock at `revision=8` -> Step 4 replays if same `Idempotency-Key` + hash, Step 5 fails `409 IDEMPOTENCY_CONFLICT` on changed payload, or Step 7 fails `412 PRECONDITION_FAILED` on a new key with `If-Match: "7"`.
- **Simultaneous Proof Acceptance on Same Task:** Thread A verifies `proof_1` (`status="pending_verification"`), resolves `task_sign` (`revision 4 -> 5`, `audit_revision 8 -> 9`), and closes audit if last task; Thread B with same `Idempotency-Key` + hash hits Step 4 replay; Thread B with new key & old `If-Match: "4"` hits Step 7 `412 PRECONDITION_FAILED` (preserving auditor edits); Thread B with updated `If-Match: "5"` & new key hits Step 8 **`409 TASK_ALREADY_RESOLVED`** (zero double credit!).
- **Reassignment During Active Review:** Admin `reassign-auditor` locks `audits`, updates `assigned_auditor_user_id` & `revision += 1`. Any concurrent tab from the prior auditor fails at Step 3 with `403 FORBIDDEN` BEFORE idempotency replay!
- **Expired Session:** Fails fail-closed at Step 1 (`401 SESSION_EXPIRED`) before touching DB locks or replaying receipts.
- **Late Worker Result:** Worker fences persistence using `claim_token` + verifies `(audit.status IN ('submitted', 'resubmitted', 'in_review', 'retake_requested') OR job_purpose == 'correction_comparison')`; late initial findings after baseline approval or post-closure are persisted ONLY on the historical `submission_id` or discarded safely — **never** mutating `human_review_decisions`, `audit_baselines`, or `closed` audit states.
