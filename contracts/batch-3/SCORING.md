# Batch 3 Deterministic Scoring, Concurrency & Idempotency Specification

> **Status:** `DRAFT — PENDING FRONTEND AND VISION INTEGRATION REVIEW`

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

### Explicit `aud_demo_01` Revision 7 -> 8 Resolution Matrix

| Scenario | Request Headers / Body | Expected Outcome |
|---|---|---|
| **Baseline Approval** | `If-Match: "7"`, `Idempotency-Key: "idem_app_1"`, fails `r_sign` + `r_labels` | `200 OK`, advances `aud_demo_01` to `revision: 8`, `ETag: "8"`, returns `baseline_id`, `original_score: 65.0`, `current_score: 65.0`, `["task_sign", "task_labels"]`, `status: "correction_open"` |
| **Identical Retry (Same Actor & Same Key)** | `If-Match: "7"`, `Idempotency-Key: "idem_app_1"`, identical canonical payload hash | Reauthorizes caller first (if disabled/reassigned -> `403`/`401`), then replays **exact saved `200` receipt** (`revision: 8`, same `baseline_id` and task IDs) without `412` |
| **Same Key with Changed Payload** | `If-Match: "7"`, `Idempotency-Key: "idem_app_1"`, different `tasks[]` / `summary_note` | **`409 IDEMPOTENCY_CONFLICT`** |
| **Different Key with Stale Revision** | `If-Match: "7"`, `Idempotency-Key: "idem_app_2"` while DB is at `revision: 8` | **`412 PRECONDITION_FAILED`** (contains current revision metadata so UI preserves unsent edits for reconciliation) |

### Edge Concurrency Cases
- **Simultaneous Double-Approval:** Thread A locks `audits`, approves (`7 -> 8`), commits idempotency receipt; Thread B acquires lock at `revision=8` -> replays if same `Idempotency-Key` + hash, or returns `412` (new key) / `409 INVALID_STATE_TRANSITION`!
- **Simultaneous Proof Acceptance on Same Task:** Thread A verifies `proof_1` (`status="pending_verification"`), resolves task, commits revision increment (`8 -> 9`), and closes audit if last task; Thread B reads `proof_1` `accepted` & `task` `resolved` -> returns cached receipt (same `Idempotency-Key`) or `409 TASK_ALREADY_RESOLVED` (zero double credit!).
- **Reassignment During Active Review:** Admin `reassign-auditor` locks `audits`, updates `assigned_auditor_user_id` & `revision += 1`. Any concurrent tab from the prior auditor fails at Step 3 with `403 FORBIDDEN` BEFORE idempotency replay!
- **Expired Session:** Fails fail-closed at auth middleware (`401 SESSION_EXPIRED`) before touching DB locks or replaying receipts.
- **Late Worker Result:** Worker fences persistence using `claim_token` + verifies `(audit.status IN ('submitted', 'resubmitted', 'in_review', 'retake_requested') OR job_purpose == 'correction_comparison')`; late initial findings after baseline approval or post-closure are persisted ONLY on the historical `submission_id` or discarded safely — **never** mutating `human_review_decisions`, `audit_baselines`, or `closed` audit states.
