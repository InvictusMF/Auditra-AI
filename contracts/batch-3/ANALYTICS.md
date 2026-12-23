# Batch 3 Analytics, Deadlines, Notifications & Simulator Contract

> **Status:** `AGREED — INTEGRATED (Confirmed by @InvictusMF #19 & @veerbora019-star #21)`

---

## 1. UTC Persistence & IST (`Asia/Kolkata`) Half-Open Filtering

- **Persistence & API Transport:** Store and serialize all timestamps in UTC ISO-8601 (`Z`).
- **IST Date Filtering:** Query params `date_from=YYYY-MM-DD` and `date_to=YYYY-MM-DD` map to half-open IST intervals converted to UTC:
  - `start_utc = Asia/Kolkata(date_from 00:00:00).astimezone(UTC)`
  - `end_utc_exclusive = (Asia/Kolkata(date_to 00:00:00) + 1 day).astimezone(UTC)`
  - SQL predicate uses `ts >= start_utc AND ts < end_utc_exclusive` (`[start, end)`), ensuring exact IST midnight boundaries and zero off-by-one overlaps.
- **Deadline Clock Rules & Dynamic `is_overdue`:**
  - Initial deadline stops at **first initial submit** (`submitted_at`).
  - Retake deadline stops at **requested retake resubmission**.
  - Correction task deadline runs continuously until **`status == "resolved"`**.
  - `is_overdue` is computed dynamically (`now_utc > effective_due_at`), preserving exact lateness minutes and immutable `deadline_revised` reasons.

---

## 2. Analytics Formulas, Denominators & Ranking Rules

| Metric | Definition & Invariant | Undefined Denominator |
|---|---|---|
| **Original Score / Current Score / Coverage** | Rational exact math from `audit_baselines` & resolved tasks (pending submissions NEVER mixed into confirmed failures!) | `null` (`T=0` excluded) |
| **Approved Score Means + Sample Sizes** | `{ "mean": float \| null, "count": int }` over `audit_baselines` (`status IN ('correction_open', 'closed')`), NEVER averaging rounded displays if raw rationals differ or mixing incompatible checklist versions silently | `mean: null, count: 0` |
| **Paired Score Improvement** | Mean `(current_score - original_score)` across audits that have both an approved baseline and tasks (or closed) | `null` (`count: 0`) |
| **Monthly Trends** | Grouped by IST month (`YYYY-MM` in `Asia/Kolkata`) over compatible versions | Empty `[]` |
| **Failure Categories & Recurring Failures** | Confirmed baseline `final_outcome == 'fail'` grouped by `category_snapshot` / `rule_fingerprint` | `rate: null` if `0` items |
| **Task Metrics (`outstanding`, `overdue`, `critical`, `resolution_rate`)** | `resolution_rate = 100 * resolved_tasks / issued_tasks` | `null` when `issued_tasks == 0` |
| **Comparable Outlet Rankings** | Ranks **latest approved original score per outlet per compatible checklist version**, using standard competition ties (`1, 1, 3`) + `approved_at` + explicit `excluded_count` (`superseded` / unscorable / unapproved) | Empty `outlets: []` |
| **Regional Performance Averages** | Weights **each scored outlet once** (via its latest approved baseline in the cohort/version), preventing multi-audit outlets from skewing regional means | `mean: null, outlet_count: 0` |

Summary SQL queries on `/analytics/overview` MUST reconcile 1:1 with paginated `/analytics/drilldown` rows under identical filters.

---

## 3. Repeat Violation Fingerprinting & Priority Sorting

- **Rule Fingerprint:** SHA-256 over canonical `{criterion_snapshot, required_view_snapshot, weight_snapshot, severity_snapshot, reference_sha256_snapshot}`.
- **Repeat Rule *(Project Policy Assumption Pending Company Approval)*:** Same `outlet_id` fails the **unchanged** `rule_fingerprint` across **`2` consecutive approved baselines** (`audit_baselines`). Passing (`pass`), approved exemption (`not_applicable`), or a checklist edit changing `rule_fingerprint` resets the outlet's streak cleanly to `0`.
- **Queue Priority Sort Order (Auditor Queue & Task Lists):** `(severity_rank ['critical':0, 'major':1, 'minor':2], is_overdue DESC, is_repeat_failure DESC, due_at ASC, task_or_audit_id ASC)`.

---

## 4. Durable Notifications Contract

- **Events Covered:** `audit_assigned`, `submission_received`, `retake_requested`, `retake_resubmitted`, `checklist_published`, `task_issued`, `proof_submitted`, `correction_accepted`, `correction_rejected`, `audit_or_task_overdue`, `audit_closed`.
- **Deduplication Key:** `(recipient_user_id, dedupe_key)` where `dedupe_key` incorporates `(event_type, entity_id, version_or_deadline_revision)` — e.g. changing a deadline updates `deadline_revision`, allowing fresh overdue alerts cleanly without duplicating unchanged overdue cycles. On overdue, notify both responsible actor (`DEALER`/`AUDITOR`) AND `ADMIN`.
- **Mark-Read & Auth:** `POST /notifications/{id}/read` sets `read_at` while keeping the record permanently visible. Clicking deep links re-evaluates target RBAC live (returning `403`/`401` immediately if reassigned or disabled).
