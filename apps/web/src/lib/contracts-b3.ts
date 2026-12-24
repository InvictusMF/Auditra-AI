import {
  PROCESSING_STATUSES,
  PROPOSED_OUTCOMES,
  type ProcessingStatus,
  type ProposedOutcome,
} from "./audit-types";
import {
  RULE_SEVERITIES,
  type AnalysisJobDto,
  type RuleSeverity,
} from "./contracts-b2";

// ---------- Batch 3 Enumerations ----------

export const VERIFICATION_MODES = [
  "visual_only",
  "mixed",
  "manual_only",
] as const;
export type VerificationMode = (typeof VERIFICATION_MODES)[number];

export const ANSWER_TYPE_STATUSES = [
  "confirmed",
  "needs_human_confirmation",
] as const;
export type AnswerTypeStatus = (typeof ANSWER_TYPE_STATUSES)[number];

export const SCORE_GRADES = [
  "Excellent",
  "Good",
  "Needs improvement",
  "Poor",
] as const;
export type ScoreGrade = (typeof SCORE_GRADES)[number];

export const UPLOAD_MODES = ["direct_put", "local_multipart"] as const;
export type UploadMode = (typeof UPLOAD_MODES)[number];

export const CONSENT_STATUSES = ["absent", "granted", "withdrawn"] as const;
export type ConsentStatus = (typeof CONSENT_STATUSES)[number];

export const CONSENT_DECISIONS = ["granted", "withdrawn"] as const;
export type ConsentDecision = (typeof CONSENT_DECISIONS)[number];

export const REUSE_DISPOSITIONS = [
  "pending_review",
  "valid_shared_view",
  "valid_coincidental_similarity",
  "flag_reused_invalid",
] as const;
export type ReuseDisposition = (typeof REUSE_DISPOSITIONS)[number];

export const CORRECTIVE_TASK_STATUSES = [
  "open",
  "in_progress",
  "awaiting_verification",
  "resolved",
] as const;
export type CorrectiveTaskStatus = (typeof CORRECTIVE_TASK_STATUSES)[number];

export const NOTIFICATION_PRIORITIES = [
  "critical",
  "high",
  "normal",
  "low",
] as const;
export type NotificationPriority = (typeof NOTIFICATION_PRIORITIES)[number];

export const REPORT_STAGES = ["baseline", "interim", "final"] as const;
export type ReportStage = (typeof REPORT_STAGES)[number];

export const REPORT_AUDIENCES = [
  "internal",
  "internal_auditor",
  "dealer",
] as const;
export type ReportAudience = (typeof REPORT_AUDIENCES)[number];

export const JOB_PURPOSES = [
  "initial_review",
  "retake_review",
  "correction_comparison",
] as const;
export type JobPurpose = (typeof JOB_PURPOSES)[number];

export const GRADE_POLICY_NOTE =
  "Project policy thresholds pending company approval (Excellent >= 90, Good >= 75, Needs improvement >= 60, Poor < 60)." as const;

// ---------- DTO Interfaces ----------

export interface ChecklistImportIssueDto {
  row_number: number;
  column: string | null;
  code: string;
  message: string;
}

export interface ChecklistImportRulePreviewDto {
  rule_id: string;
  source_group_id: string;
  group_title: string;
  source_focus_id: string;
  focus_area_title: string;
  source_question_id: string;
  stable_key: string;
  title: string;
  category: string;
  criterion: string;
  required_view: string;
  verification_mode: VerificationMode;
  answer_type_status: AnswerTypeStatus;
  weight: number;
  severity: RuleSeverity;
  na_eligible: boolean;
  reference_image_required: boolean;
  display_order: number;
  retake_guidance: string | null;
  subject_linkage: string | null;
}

export interface ChecklistImportPreviewDto {
  valid: boolean;
  source_filename: string;
  source_sha256: string | null;
  source_fingerprint: string;
  already_imported: boolean;
  existing_checklist_id: string | null;
  existing_version: string | null;
  group_count: number;
  focus_area_count: number;
  question_count: number;
  confirmed_answer_type_count: number;
  unresolved_answer_type_count: number;
  row_errors: ChecklistImportIssueDto[];
  warnings: ChecklistImportIssueDto[];
  rules: ChecklistImportRulePreviewDto[];
}

export interface ChecklistImportResultDto {
  checklist_id: string;
  version: string;
  title: string;
  status: string;
  revision: number;
  source_kind: string;
  source_fingerprint: string;
  group_count: number;
  focus_area_count: number;
  question_count: number;
  unresolved_answer_type_count: number;
  warnings: ChecklistImportIssueDto[];
}

export interface ChecklistVersionDiffItemDto {
  rule_id: string;
  change_type: "added" | "removed" | "modified";
  changed_fields: string[];
}

export interface ChecklistVersionDiffDto {
  checklist_id: string;
  base_version: string;
  target_version: string;
  added_count: number;
  removed_count: number;
  modified_count: number;
  items: ChecklistVersionDiffItemDto[];
}

export interface RequiredViewSlotDto {
  view_slot_id: string;
  rule_id: string;
  slot_label: string;
  required_count: number;
  display_order: number;
  reuse_group: string | null;
  linked_evidence_ids: string[];
}

export interface CapturePlanRuleDto {
  rule_id: string;
  title: string;
  criterion: string;
  required_view: string;
  focus_area_title: string | null;
  source_question_id: string | null;
  verification_mode: VerificationMode;
  weight: number;
  severity: RuleSeverity | string;
  view_slots: RequiredViewSlotDto[];
}

export interface CapturePlanDto {
  audit_id: string;
  lifecycle_version: "v2" | "v3";
  revision: number;
  consent_status: ConsentStatus;
  upload_mode: UploadMode;
  rules: CapturePlanRuleDto[];
}

export interface ConsentRecordDto {
  consent_id: string;
  audit_id: string;
  decision: ConsentDecision;
  consent_version: string;
  audit_revision: number;
  recorded_at: string;
}

export interface UploadBatchDto {
  batch_id: string;
  audit_id: string;
  purpose: string;
  status: string;
  max_images: number;
  committed_count: number;
  revision: number;
  created_at: string;
  intent_ids: string[];
}

export interface UploadIntentDto {
  intent_id: string;
  batch_id: string;
  batch_revision: number;
  audit_id: string;
  rule_id: string;
  view_slot_id: string | null;
  upload_mode: UploadMode;
  upload_url: string | null;
  required_headers: Record<string, string>;
  expires_at: string;
  status: string;
  finalized_evidence_id: string | null;
}

export interface SubmissionEvidenceLinkDto {
  link_id: string;
  rule_id: string;
  view_slot_id: string;
  evidence_id: string;
}

export interface ReuseCandidateDto {
  candidate_id: string;
  audit_id: string;
  rule_id: string;
  evidence_id: string;
  matched_evidence_id: string;
  same_outlet: boolean;
  method: string;
  hamming_distance: number;
  disposition: ReuseDisposition;
  reviewed_by: string | null;
  disposition_note: string | null;
}

export interface RationalScoreDto {
  total_scorable_weight_t: number;
  exempt_weight: number;
  passed_weight_p: number;
  failed_weight_f: number;
  verified_weight_v: number;
  coverage_numerator: number;
  coverage_score_display: string | null;
  original_score_num: number;
  original_score_den: number;
  original_score_display: string | null;
  original_grade: ScoreGrade | null;
  current_score_num: number;
  current_score_den: number;
  current_score_display: string | null;
  current_grade: ScoreGrade | null;
  is_unscorable: boolean;
}

export interface ApprovalPreviewItemDto {
  rule_id: string;
  title: string;
  weight: number;
  severity: string;
  final_outcome: "pass" | "fail" | "not_applicable" | null;
  evidence_ready: boolean;
  is_repeat_failure: boolean;
}

export interface TaskOwnerOptionDto {
  user_id: string;
  full_name: string;
  role: "DEALER";
}

export interface CorrectiveTaskSpecInput {
  rule_id: string;
  owner_user_id: string;
  instruction: string;
  proof_requirement: string;
  severity: "critical" | "major" | "minor";
  due_at: string;
}

export type PrivacyClearanceDecision =
  | "clear_no_mask"
  | "clear_with_masks"
  | "withhold_manual";

export interface MaskRegionDto {
  x_min: number;
  y_min: number;
  x_max: number;
  y_max: number;
  reason: string;
}

export interface PrivacyClearanceStatusDto {
  asset_type: "evidence" | "correction_proof" | "reference_image";
  asset_id: string;
  audit_id: string | null;
  media_url: string;
  consent_status: "absent" | "granted" | "withdrawn" | "not_applicable";
  privacy_disposition: string;
  clearance_decision: string | null;
  clearance_note: string | null;
  cleared_by_user_id: string | null;
  reviewer_role: string | null;
  source_sha256_hex: string;
  derived_sha256_hex: string | null;
  exif_orientation: number | null;
  width: number | null;
  height: number | null;
  masked_regions: MaskRegionDto[];
  created_at: string | null;
}

export interface ApprovalPreviewDto {
  audit_id: string;
  lifecycle_version: "v2" | "v3";
  revision: number;
  ready_for_approval: boolean;
  blocking_reasons: string[];
  score_preview: RationalScoreDto;
  will_open_correction: boolean;
  open_task_count: number;
  items: ApprovalPreviewItemDto[];
  /**
   * True when the server returned items with final_outcome === null yet included
   * them in score_preview (known PR #23 defect in services/corrections.py:134).
   * UI must suppress projected scores when true!
   */
  has_undecided_items: boolean;
  pending_weight: number;
  eligible_owners: TaskOwnerOptionDto[];
}

export interface BaselineApprovalReceiptDto {
  baseline_id: string | null;
  audit_id: string;
  status: string;
  revision: number;
  score: RationalScoreDto | null;
  task_ids_created: string[];
  approved_at: string | null;
}

export interface SupersedeAuditResponseDto {
  superseded_audit_id: string;
  superseded_revision: number;
  replacement_audit_id: string;
  replacement_status: string;
  replacement_due_at: string;
}

export interface SimulateScoreResponseDto {
  audit_id: string;
  read_only: true;
  baseline_score: RationalScoreDto;
  simulated_score: RationalScoreDto;
}

export interface ProofAttemptDto {
  proof_id: string;
  task_id: string;
  attempt_number: number;
  submitted_by: string;
  evidence_ids: string[];
  note: string | null;
  status: string;
  submitted_at: string;
}

export interface ProofVerificationDecisionDto {
  decision_id: string;
  proof_id: string;
  task_id: string;
  auditor_user_id: string;
  decision: "accept" | "reject";
  reason: string;
  decided_at: string;
}

export interface CorrectiveTaskDto {
  task_id: string;
  audit_id: string;
  baseline_id: string;
  outlet_id: string;
  rule_id: string;
  owner_user_id: string;
  issued_by: string;
  revision: number;
  status: CorrectiveTaskStatus;
  weight_snapshot: number;
  severity: RuleSeverity | string;
  instruction: string;
  proof_requirement: string;
  due_at: string;
  verified_credit_granted: boolean;
  resolved_by: string | null;
  resolved_at: string | null;
  created_at: string;
  owner_eligible?: boolean;
  eligible_dealer_user_id?: string | null;
  eligible_dealer_name?: string | null;
  proof_attempts: ProofAttemptDto[];
  decisions: ProofVerificationDecisionDto[];
}

export interface TaskDecisionReceiptDto {
  task: CorrectiveTaskDto;
  audit_status: string;
  audit_revision: number;
  score: RationalScoreDto;
}

export interface NotificationDto {
  notification_id: string;
  recipient_user_id: string;
  audit_id: string | null;
  task_id: string | null;
  event_type: string;
  priority: NotificationPriority;
  title: string;
  body: string;
  deep_link: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationsListDto {
  items: NotificationDto[];
  total: number;
  unread_count: number;
}

export interface ReportSnapshotDto {
  report_id: string;
  audit_id: string;
  stage: ReportStage;
  audience: ReportAudience;
  audit_revision: number;
  status: string;
  sha256_hex: string | null;
  byte_size: number | null;
  failure_code: string | null;
  generated_at: string | null;
  created_at: string;
  download_url: string;
}

export interface AnalyticsOverviewDto {
  scored_audits: number;
  average_original_score: string | null;
  average_current_score: string | null;
  open_tasks: number;
  resolved_tasks: number;
  overdue_tasks: number;
}

export interface AnalyticsCategoryRowDto {
  category: string;
  pass: number;
  fail: number;
  not_applicable: number;
  repeat_fails: number;
  pass_rate_pct: string | null;
}

export interface AnalyticsTrendRowDto {
  ist_date: string;
  audit_count: number;
  average_original_score: string | null;
  average_current_score: string | null;
}

export interface AnalyticsRankingRowDto {
  rank: number;
  outlet_id: string;
  outlet_code: string;
  outlet_name: string;
  region: string | null;
  audit_id: string;
  approved_at?: string | null;
  original_score: string | null;
  current_score: string | null;
  regional_average_original_score?: string | null;
  regional_average_current_score: string | null;
  ranking_basis?: string | null;
}

export interface AnalyticsRankingsDto {
  rankings: AnalyticsRankingRowDto[];
  regional_averages: Record<string, string | null>;
}

export interface AnalyticsCorrectiveActionsDto {
  total_tasks: number;
  by_status: {
    open: number;
    in_progress: number;
    awaiting_verification: number;
    resolved: number;
  };
  closure_rate_pct: string | null;
}

export interface AnalyticsDrilldownRowDto {
  audit_id: string;
  outlet_id: string;
  outlet_code: string;
  checklist_id: string;
  checklist_version: string;
  approved_at: string;
  original_score: string | null;
  current_score: string | null;
  verified_weight_v: number;
  audit_status: string;
}

export interface AnalysisJobV3Dto extends AnalysisJobDto {
  job_purpose: JobPurpose | null;
  verification_mode: VerificationMode | null;
  proof_id: string | null;
  privacy_disposition: string | null;
}

export interface VisionFindingV3Meta {
  job_purpose: JobPurpose | null;
  verification_mode: VerificationMode | null;
  proof_id: string | null;
  processing_status: ProcessingStatus;
  proposed_outcome: ProposedOutcome | null;
  advisory_only: true;
}

// ---------- Runtime Type Guards & Primitive Coercions ----------

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asNonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0
    ? value.trim()
    : null;
}

function asOptionalString(value: unknown): string | null {
  if (value === undefined || value === null) {
    return null;
  }
  return typeof value === "string" ? value : null;
}

function asInt(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && Number.isFinite(value)
    ? value
    : null;
}

function asNonNegInt(value: unknown): number | null {
  const n = asInt(value);
  return n !== null && n >= 0 ? n : null;
}

function asPositiveInt(value: unknown): number | null {
  const n = asInt(value);
  return n !== null && n >= 1 ? n : null;
}

function asScoreDisplay(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    return trimmed.length > 0 ? trimmed : null;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return value.toFixed(1);
  }
  return null;
}

function isOneOf<T extends string>(
  value: unknown,
  allowed: readonly T[],
): value is T {
  return typeof value === "string" && (allowed as readonly string[]).includes(value);
}

// ---------- Strict Boundary Parsers ----------

function parseImportIssue(raw: unknown): ChecklistImportIssueDto | null {
  if (typeof raw === "string") {
    const msg = asNonEmptyString(raw);
    return msg ? { row_number: 0, column: null, code: "WARNING", message: msg } : null;
  }
  if (!isRecord(raw)) {
    return null;
  }
  const message = asNonEmptyString(raw.message);
  if (!message) {
    return null;
  }
  return {
    row_number: asNonNegInt(raw.row_number) ?? 0,
    column: asOptionalString(raw.column),
    code: asNonEmptyString(raw.code) ?? "ISSUE",
    message,
  };
}

export function parseChecklistImportPreview(
  raw: unknown,
): ChecklistImportPreviewDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const fingerprint = asNonEmptyString(raw.source_fingerprint);
  const groupCount = asNonNegInt(raw.group_count);
  const focusCount = asNonNegInt(raw.focus_area_count);
  const questionCount = asNonNegInt(raw.question_count);
  if (
    !fingerprint ||
    groupCount === null ||
    focusCount === null ||
    questionCount === null
  ) {
    return null;
  }

  const rawRows = Array.isArray(raw.rules)
    ? raw.rules
    : Array.isArray(raw.rows)
      ? raw.rows
      : [];

  const rules: ChecklistImportRulePreviewDto[] = [];
  for (let i = 0; i < rawRows.length; i++) {
    const r = rawRows[i];
    if (!isRecord(r)) {
      return null;
    }
    const sourceQuestionId = asNonEmptyString(r.source_question_id);
    const stableKey = asNonEmptyString(r.stable_key);
    const title = asNonEmptyString(r.title);
    const weight = asPositiveInt(r.weight ?? 1);
    const sev = isOneOf(r.severity, RULE_SEVERITIES) ? r.severity : "major";
    const mode = isOneOf(r.verification_mode, VERIFICATION_MODES)
      ? r.verification_mode
      : "manual_only";
    const answerStatus = isOneOf(r.answer_type_status, ANSWER_TYPE_STATUSES)
      ? r.answer_type_status
      : "confirmed";
    if (!sourceQuestionId || !stableKey || !title || weight === null) {
      return null;
    }
    const requiredView =
      asNonEmptyString(r.required_view) ??
      (Array.isArray(r.required_views)
        ? r.required_views
            .map(asNonEmptyString)
            .filter((v): v is string => v !== null)
            .join("; ")
        : "") ??
      "Required photograph";

    rules.push({
      rule_id: asNonEmptyString(r.rule_id) ?? stableKey,
      source_group_id: asNonEmptyString(r.source_group_id) ?? "G?",
      group_title: asNonEmptyString(r.group_title) ?? asNonEmptyString(r.source_group_id) ?? "Section",
      source_focus_id: asNonEmptyString(r.source_focus_id) ?? sourceQuestionId,
      focus_area_title:
        asNonEmptyString(r.focus_area_title) ??
        asNonEmptyString(r.source_focus_id) ??
        "Focus Area",
      source_question_id: sourceQuestionId,
      stable_key: stableKey,
      title,
      category: asNonEmptyString(r.category) ?? "dealership_standards",
      criterion: asNonEmptyString(r.criterion) ?? title,
      required_view: requiredView || "Required photograph",
      verification_mode: mode,
      answer_type_status: answerStatus,
      weight,
      severity: sev,
      na_eligible: Boolean(r.na_eligible),
      reference_image_required: Boolean(r.reference_image_required),
      display_order: asNonNegInt(r.display_order) ?? i + 1,
      retake_guidance: asOptionalString(r.retake_guidance),
      subject_linkage: asOptionalString(r.subject_linkage),
    });
  }

  const rowErrors = (
    Array.isArray(raw.row_errors)
      ? raw.row_errors
      : Array.isArray(raw.validation_errors)
        ? raw.validation_errors
        : []
  )
    .map(parseImportIssue)
    .filter((x): x is ChecklistImportIssueDto => x !== null);

  const warnings = (Array.isArray(raw.warnings) ? raw.warnings : [])
    .map(parseImportIssue)
    .filter((x): x is ChecklistImportIssueDto => x !== null);

  const unresolvedCount =
    asNonNegInt(raw.unresolved_answer_type_count) ??
    asNonNegInt(raw.missing_answer_type_count) ??
    rules.filter((x) => x.answer_type_status === "needs_human_confirmation").length;
  const confirmedCount =
    asNonNegInt(raw.confirmed_answer_type_count) ??
    Math.max(0, questionCount - unresolvedCount);

  return {
    valid: typeof raw.valid === "boolean" ? raw.valid : rowErrors.length === 0,
    source_filename: asNonEmptyString(raw.source_filename) ?? "template.xlsx",
    source_sha256: asOptionalString(raw.source_sha256),
    source_fingerprint: fingerprint,
    already_imported: Boolean(raw.already_imported),
    existing_checklist_id: asOptionalString(raw.existing_checklist_id),
    existing_version: asOptionalString(raw.existing_version),
    group_count: groupCount,
    focus_area_count: focusCount,
    question_count: questionCount,
    confirmed_answer_type_count: confirmedCount,
    unresolved_answer_type_count: unresolvedCount,
    row_errors: rowErrors,
    warnings,
    rules,
  };
}

export function parseChecklistImportResult(
  raw: unknown,
): ChecklistImportResultDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const checklistId = asNonEmptyString(raw.checklist_id);
  const version = asNonEmptyString(raw.version);
  const title = asNonEmptyString(raw.title);
  const status = asNonEmptyString(raw.status);
  const revision = asPositiveInt(raw.revision);
  const fingerprint = asNonEmptyString(raw.source_fingerprint);
  if (!checklistId || !version || !title || !status || revision === null || !fingerprint) {
    return null;
  }
  return {
    checklist_id: checklistId,
    version,
    title,
    status,
    revision,
    source_kind: asNonEmptyString(raw.source_kind) ?? "imported",
    source_fingerprint: fingerprint,
    group_count: asNonNegInt(raw.group_count) ?? 0,
    focus_area_count: asNonNegInt(raw.focus_area_count) ?? 0,
    question_count: asNonNegInt(raw.question_count) ?? 0,
    unresolved_answer_type_count: asNonNegInt(raw.unresolved_answer_type_count) ?? 0,
    warnings: Array.isArray(raw.warnings)
      ? raw.warnings
          .map(parseImportIssue)
          .filter((x): x is ChecklistImportIssueDto => x !== null)
      : [],
  };
}

export function parseChecklistVersionDiff(
  raw: unknown,
): ChecklistVersionDiffDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const checklistId = asNonEmptyString(raw.checklist_id);
  const baseVersion = asNonEmptyString(raw.base_version);
  const targetVersion = asNonEmptyString(raw.target_version);
  if (!checklistId || !baseVersion || !targetVersion || !Array.isArray(raw.items)) {
    return null;
  }
  const items: ChecklistVersionDiffItemDto[] = [];
  for (const entry of raw.items) {
    if (!isRecord(entry)) {
      return null;
    }
    const ruleId = asNonEmptyString(entry.rule_id);
    if (
      !ruleId ||
      (entry.change_type !== "added" &&
        entry.change_type !== "removed" &&
        entry.change_type !== "modified")
    ) {
      return null;
    }
    items.push({
      rule_id: ruleId,
      change_type: entry.change_type,
      changed_fields: Array.isArray(entry.changed_fields)
        ? entry.changed_fields
            .map(asNonEmptyString)
            .filter((x): x is string => x !== null)
        : [],
    });
  }
  return {
    checklist_id: checklistId,
    base_version: baseVersion,
    target_version: targetVersion,
    added_count: asNonNegInt(raw.added_count) ?? 0,
    removed_count: asNonNegInt(raw.removed_count) ?? 0,
    modified_count: asNonNegInt(raw.modified_count) ?? 0,
    items,
  };
}

export function parseCapturePlan(raw: unknown): CapturePlanDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const auditId = asNonEmptyString(raw.audit_id);
  const revision = asPositiveInt(raw.revision);
  if (
    !auditId ||
    revision === null ||
    !isOneOf(raw.consent_status, CONSENT_STATUSES) ||
    !Array.isArray(raw.rules)
  ) {
    return null;
  }
  const rules: CapturePlanRuleDto[] = [];
  for (const entry of raw.rules) {
    if (!isRecord(entry)) {
      return null;
    }
    const ruleId = asNonEmptyString(entry.rule_id);
    const title = asNonEmptyString(entry.title);
    const criterion = asNonEmptyString(entry.criterion);
    const requiredView = asNonEmptyString(entry.required_view);
    const weight = asPositiveInt(entry.weight);
    if (
      !ruleId ||
      !title ||
      !criterion ||
      !requiredView ||
      weight === null ||
      !isOneOf(entry.verification_mode, VERIFICATION_MODES)
    ) {
      return null;
    }
    const viewSlots: RequiredViewSlotDto[] = [];
    if (Array.isArray(entry.view_slots)) {
      for (const sl of entry.view_slots) {
        if (!isRecord(sl)) {
          return null;
        }
        const slotId = asNonEmptyString(sl.view_slot_id);
        const slotLabel = asNonEmptyString(sl.slot_label);
        if (!slotId || !slotLabel) {
          return null;
        }
        viewSlots.push({
          view_slot_id: slotId,
          rule_id: asNonEmptyString(sl.rule_id) ?? ruleId,
          slot_label: slotLabel,
          required_count: asPositiveInt(sl.required_count) ?? 1,
          display_order: asNonNegInt(sl.display_order) ?? 0,
          reuse_group: asOptionalString(sl.reuse_group),
          linked_evidence_ids: Array.isArray(sl.linked_evidence_ids)
            ? sl.linked_evidence_ids
                .map(asNonEmptyString)
                .filter((x): x is string => x !== null)
            : [],
        });
      }
      viewSlots.sort((a, b) => a.display_order - b.display_order);
    }
    rules.push({
      rule_id: ruleId,
      title,
      criterion,
      required_view: requiredView,
      focus_area_title: asOptionalString(entry.focus_area_title),
      source_question_id: asOptionalString(entry.source_question_id),
      verification_mode: entry.verification_mode,
      weight,
      severity: asNonEmptyString(entry.severity) ?? "major",
      view_slots: viewSlots,
    });
  }
  return {
    audit_id: auditId,
    lifecycle_version: raw.lifecycle_version === "v3" ? "v3" : "v2",
    revision,
    consent_status: raw.consent_status,
    upload_mode: raw.upload_mode === "direct_put" ? "direct_put" : "local_multipart",
    rules,
  };
}

export function parseConsentRecord(raw: unknown): ConsentRecordDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const consentId = asNonEmptyString(raw.consent_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const version = asNonEmptyString(raw.consent_version);
  const auditRev = asPositiveInt(raw.audit_revision);
  const recordedAt = asNonEmptyString(raw.recorded_at);
  if (
    !consentId ||
    !auditId ||
    !version ||
    auditRev === null ||
    !recordedAt ||
    !isOneOf(raw.decision, CONSENT_DECISIONS)
  ) {
    return null;
  }
  return {
    consent_id: consentId,
    audit_id: auditId,
    decision: raw.decision,
    consent_version: version,
    audit_revision: auditRev,
    recorded_at: recordedAt,
  };
}

export function parseUploadBatch(raw: unknown): UploadBatchDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const batchId = asNonEmptyString(raw.batch_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const revision = asPositiveInt(raw.revision);
  const maxImages = asPositiveInt(raw.max_images ?? 20);
  const committed = asNonNegInt(raw.committed_count ?? raw.uploaded_count ?? 0);
  const createdAt = asNonEmptyString(raw.created_at);
  if (
    !batchId ||
    !auditId ||
    revision === null ||
    maxImages === null ||
    committed === null ||
    !createdAt
  ) {
    return null;
  }
  return {
    batch_id: batchId,
    audit_id: auditId,
    purpose: asNonEmptyString(raw.purpose) ?? "submission",
    status: asNonEmptyString(raw.status) ?? "open",
    max_images: maxImages,
    committed_count: committed,
    revision,
    created_at: createdAt,
    intent_ids: Array.isArray(raw.intent_ids)
      ? raw.intent_ids
          .map(asNonEmptyString)
          .filter((x): x is string => x !== null)
      : [],
  };
}

export function parseUploadIntent(raw: unknown): UploadIntentDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const intentId = asNonEmptyString(raw.intent_id);
  const batchId = asNonEmptyString(raw.batch_id);
  const batchRevision = asPositiveInt(raw.batch_revision);
  const auditId = asNonEmptyString(raw.audit_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const expiresAt = asNonEmptyString(raw.expires_at);
  if (
    !intentId ||
    !batchId ||
    batchRevision === null ||
    !auditId ||
    !ruleId ||
    !expiresAt ||
    !isOneOf(raw.upload_mode, UPLOAD_MODES)
  ) {
    return null;
  }
  const requiredHeaders: Record<string, string> = {};
  if (isRecord(raw.required_headers)) {
    for (const [k, v] of Object.entries(raw.required_headers)) {
      if (typeof v === "string") {
        requiredHeaders[k] = v;
      }
    }
  }
  return {
    intent_id: intentId,
    batch_id: batchId,
    batch_revision: batchRevision,
    audit_id: auditId,
    rule_id: ruleId,
    view_slot_id: asOptionalString(raw.view_slot_id),
    upload_mode: raw.upload_mode,
    upload_url: asOptionalString(raw.upload_url),
    required_headers: requiredHeaders,
    expires_at: expiresAt,
    status: asNonEmptyString(raw.status) ?? "issued",
    finalized_evidence_id: asOptionalString(raw.finalized_evidence_id),
  };
}

export function parseSubmissionEvidenceLink(
  raw: unknown,
): SubmissionEvidenceLinkDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const linkId = asNonEmptyString(raw.link_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const slotId = asNonEmptyString(raw.view_slot_id);
  const evidenceId = asNonEmptyString(raw.evidence_id);
  if (!linkId || !ruleId || !slotId || !evidenceId) {
    return null;
  }
  return {
    link_id: linkId,
    rule_id: ruleId,
    view_slot_id: slotId,
    evidence_id: evidenceId,
  };
}

export function parseReuseCandidate(raw: unknown): ReuseCandidateDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const candidateId = asNonEmptyString(raw.candidate_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const evidenceId = asNonEmptyString(raw.evidence_id);
  const matchedId = asNonEmptyString(raw.matched_evidence_id);
  const hamming = asNonNegInt(raw.hamming_distance);
  if (
    !candidateId ||
    !auditId ||
    !ruleId ||
    !evidenceId ||
    !matchedId ||
    hamming === null ||
    !isOneOf(raw.disposition, REUSE_DISPOSITIONS)
  ) {
    return null;
  }
  return {
    candidate_id: candidateId,
    audit_id: auditId,
    rule_id: ruleId,
    evidence_id: evidenceId,
    matched_evidence_id: matchedId,
    same_outlet: Boolean(raw.same_outlet),
    method: asNonEmptyString(raw.method) ?? "dhash",
    hamming_distance: hamming,
    disposition: raw.disposition,
    reviewed_by: asOptionalString(raw.reviewed_by),
    disposition_note: asOptionalString(raw.disposition_note),
  };
}

export function parseRationalScore(raw: unknown): RationalScoreDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const t = asNonNegInt(raw.total_scorable_weight_t);
  const exempt = asNonNegInt(raw.exempt_weight ?? 0);
  const p = asNonNegInt(raw.passed_weight_p);
  const f = asNonNegInt(raw.failed_weight_f);
  const v = asNonNegInt(raw.verified_weight_v ?? 0);
  const covNum = asNonNegInt(raw.coverage_numerator ?? 0);
  const origNum = asNonNegInt(raw.original_score_num ?? 0);
  const origDen = asPositiveInt(raw.original_score_den ?? 1);
  const currNum = asNonNegInt(raw.current_score_num ?? 0);
  const currDen = asPositiveInt(raw.current_score_den ?? 1);
  if (
    t === null ||
    exempt === null ||
    p === null ||
    f === null ||
    v === null ||
    covNum === null ||
    origNum === null ||
    origDen === null ||
    currNum === null ||
    currDen === null
  ) {
    return null;
  }
  const origGrade = isOneOf(raw.original_grade, SCORE_GRADES)
    ? raw.original_grade
    : null;
  const currGrade = isOneOf(raw.current_grade, SCORE_GRADES)
    ? raw.current_grade
    : null;
  const isUnscorable =
    typeof raw.is_unscorable === "boolean" ? raw.is_unscorable : t === 0;
  return {
    total_scorable_weight_t: t,
    exempt_weight: exempt,
    passed_weight_p: p,
    failed_weight_f: f,
    verified_weight_v: v,
    coverage_numerator: covNum,
    coverage_score_display: isUnscorable
      ? null
      : asScoreDisplay(raw.coverage_score_display),
    original_score_num: origNum,
    original_score_den: origDen,
    original_score_display: isUnscorable
      ? null
      : asScoreDisplay(raw.original_score_display),
    original_grade: isUnscorable ? null : origGrade,
    current_score_num: currNum,
    current_score_den: currDen,
    current_score_display: isUnscorable
      ? null
      : asScoreDisplay(raw.current_score_display),
    current_grade: isUnscorable ? null : currGrade,
    is_unscorable: isUnscorable,
  };
}

export function parseApprovalPreview(raw: unknown): ApprovalPreviewDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const auditId = asNonEmptyString(raw.audit_id);
  const revision = asPositiveInt(raw.revision);
  if (!auditId || revision === null) {
    return null;
  }

  // Handle both merged runtime ApprovalPreviewDto and canonical contract example shape.
  const isCanonicalExample = !("score_preview" in raw) && "total_scorable_weight_t" in raw;
  let scorePreview: RationalScoreDto | null;
  const items: ApprovalPreviewItemDto[] = [];
  let ready: boolean;
  let blockers: string[];
  let openTaskCount: number;
  let willOpenCorrection: boolean;

  if (isCanonicalExample) {
    const t = asNonNegInt(raw.total_scorable_weight_t) ?? 0;
    const p = asNonNegInt(raw.passed_weight_p) ?? 0;
    const f = asNonNegInt(raw.failed_weight_f) ?? 0;
    const unscorable = Boolean(raw.unscorable) || t === 0;
    scorePreview = {
      total_scorable_weight_t: t,
      exempt_weight: 0,
      passed_weight_p: p,
      failed_weight_f: f,
      verified_weight_v: 0,
      coverage_numerator: 100 * (p + f),
      coverage_score_display: unscorable ? null : asScoreDisplay(raw.coverage_percent),
      original_score_num: 100 * p,
      original_score_den: Math.max(1, t),
      original_score_display: unscorable ? null : asScoreDisplay(raw.projected_original_score),
      original_grade: isOneOf(raw.projected_grade, SCORE_GRADES) ? raw.projected_grade : null,
      current_score_num: 100 * p,
      current_score_den: Math.max(1, t),
      current_score_display: unscorable ? null : asScoreDisplay(raw.projected_original_score),
      current_grade: isOneOf(raw.projected_grade, SCORE_GRADES) ? raw.projected_grade : null,
      is_unscorable: unscorable,
    };
    ready = Boolean(raw.can_approve);
    blockers = Array.isArray(raw.blockers)
      ? raw.blockers.map(asNonEmptyString).filter((x): x is string => x !== null)
      : [];
    const reqIds = Array.isArray(raw.required_task_rule_ids)
      ? raw.required_task_rule_ids
          .map(asNonEmptyString)
          .filter((x): x is string => x !== null)
      : [];
    openTaskCount = reqIds.length;
    willOpenCorrection = openTaskCount > 0;
  } else {
    scorePreview = parseRationalScore(raw.score_preview);
    if (!scorePreview || !Array.isArray(raw.items)) {
      return null;
    }
    for (const it of raw.items) {
      if (!isRecord(it)) {
        return null;
      }
      const rid = asNonEmptyString(it.rule_id);
      const title = asNonEmptyString(it.title);
      const weight = asPositiveInt(it.weight);
      if (!rid || !title || weight === null) {
        return null;
      }
      const out =
        it.final_outcome === "pass" ||
        it.final_outcome === "fail" ||
        it.final_outcome === "not_applicable"
          ? it.final_outcome
          : null;
      items.push({
        rule_id: rid,
        title,
        weight,
        severity: asNonEmptyString(it.severity) ?? "major",
        final_outcome: out,
        evidence_ready: Boolean(it.evidence_ready),
        is_repeat_failure: Boolean(it.is_repeat_failure),
      });
    }
    ready = Boolean(raw.ready_for_approval);
    blockers = Array.isArray(raw.blocking_reasons)
      ? raw.blocking_reasons
          .map(asNonEmptyString)
          .filter((x): x is string => x !== null)
      : [];
    openTaskCount = asNonNegInt(raw.open_task_count) ?? 0;
    willOpenCorrection = Boolean(raw.will_open_correction);
  }

  const pendingWeight =
    items.length > 0
      ? items
          .filter((it) => it.final_outcome === null)
          .reduce((acc, it) => acc + it.weight, 0)
      : asNonNegInt(raw.pending_weight) ?? 0;
  const hasUndecided = pendingWeight > 0 || items.some((it) => it.final_outcome === null);

  const eligibleOwners: TaskOwnerOptionDto[] = [];
  if (Array.isArray(raw.eligible_owners)) {
    for (const o of raw.eligible_owners) {
      if (!isRecord(o)) {
        continue;
      }
      const uid = asNonEmptyString(o.user_id);
      const name = asNonEmptyString(o.full_name);
      // Fail-closed: ONLY an active assigned DEALER is eligible to own corrective tasks.
      if (uid && name && o.role === "DEALER") {
        eligibleOwners.push({ user_id: uid, full_name: name, role: "DEALER" });
      }
    }
  }

  return {
    audit_id: auditId,
    lifecycle_version: raw.lifecycle_version === "v2" ? "v2" : "v3",
    revision,
    ready_for_approval: ready && !hasUndecided,
    blocking_reasons: blockers,
    score_preview: scorePreview,
    will_open_correction: willOpenCorrection,
    open_task_count: openTaskCount,
    items,
    has_undecided_items: hasUndecided,
    pending_weight: pendingWeight,
    eligible_owners: eligibleOwners,
  };
}

export function parseBaselineApprovalReceipt(
  raw: unknown,
): BaselineApprovalReceiptDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const auditId = asNonEmptyString(raw.audit_id);
  const status = asNonEmptyString(raw.status);
  const revision = asPositiveInt(raw.revision);
  if (!auditId || !status || revision === null) {
    return null;
  }
  return {
    baseline_id: asOptionalString(raw.baseline_id),
    audit_id: auditId,
    status,
    revision,
    score: raw.score ? parseRationalScore(raw.score) : null,
    task_ids_created: Array.isArray(raw.task_ids_created)
      ? raw.task_ids_created
          .map(asNonEmptyString)
          .filter((x): x is string => x !== null)
      : Array.isArray(raw.tasks)
        ? raw.tasks
            .map((t) =>
              isRecord(t) ? asNonEmptyString(t.task_id) : asNonEmptyString(t),
            )
            .filter((x): x is string => x !== null)
        : [],
    approved_at: asOptionalString(raw.approved_at),
  };
}

export function parseSupersedeAuditResponse(
  raw: unknown,
): SupersedeAuditResponseDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const oldId = asNonEmptyString(raw.superseded_audit_id);
  const oldRev = asPositiveInt(raw.superseded_revision);
  const newId = asNonEmptyString(raw.replacement_audit_id);
  const newStatus = asNonEmptyString(raw.replacement_status);
  const newDue = asNonEmptyString(raw.replacement_due_at);
  if (!oldId || oldRev === null || !newId || !newStatus || !newDue) {
    return null;
  }
  return {
    superseded_audit_id: oldId,
    superseded_revision: oldRev,
    replacement_audit_id: newId,
    replacement_status: newStatus,
    replacement_due_at: newDue,
  };
}

export function parseSimulateScoreResponse(
  raw: unknown,
): SimulateScoreResponseDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const auditId = asNonEmptyString(raw.audit_id);
  if (!auditId || raw.read_only !== true) {
    return null;
  }
  const baselineScore = parseRationalScore(raw.baseline_score);
  const simulatedScore = parseRationalScore(raw.simulated_score);
  if (!baselineScore || !simulatedScore) {
    return null;
  }
  return {
    audit_id: auditId,
    read_only: true,
    baseline_score: baselineScore,
    simulated_score: simulatedScore,
  };
}

export function parseProofAttempt(raw: unknown): ProofAttemptDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const proofId = asNonEmptyString(raw.proof_id);
  const taskId = asNonEmptyString(raw.task_id);
  const attemptNum = asPositiveInt(raw.attempt_number);
  const submittedBy = asNonEmptyString(raw.submitted_by);
  const submittedAt = asNonEmptyString(raw.submitted_at);
  if (
    !proofId ||
    !taskId ||
    attemptNum === null ||
    !submittedBy ||
    !submittedAt ||
    !Array.isArray(raw.evidence_ids)
  ) {
    return null;
  }
  return {
    proof_id: proofId,
    task_id: taskId,
    attempt_number: attemptNum,
    submitted_by: submittedBy,
    evidence_ids: raw.evidence_ids
      .map(asNonEmptyString)
      .filter((x): x is string => x !== null),
    note: asOptionalString(raw.note),
    status: asNonEmptyString(raw.status) ?? "pending_verification",
    submitted_at: submittedAt,
  };
}

export function parseProofVerificationDecision(
  raw: unknown,
): ProofVerificationDecisionDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const decisionId = asNonEmptyString(raw.decision_id);
  const proofId = asNonEmptyString(raw.proof_id);
  const taskId = asNonEmptyString(raw.task_id);
  const auditorId = asNonEmptyString(raw.auditor_user_id);
  const reason = asNonEmptyString(raw.reason);
  const decidedAt = asNonEmptyString(raw.decided_at);
  if (
    !decisionId ||
    !proofId ||
    !taskId ||
    !auditorId ||
    !reason ||
    !decidedAt ||
    (raw.decision !== "accept" && raw.decision !== "reject")
  ) {
    return null;
  }
  return {
    decision_id: decisionId,
    proof_id: proofId,
    task_id: taskId,
    auditor_user_id: auditorId,
    decision: raw.decision,
    reason,
    decided_at: decidedAt,
  };
}

export function parseCorrectiveTask(raw: unknown): CorrectiveTaskDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const taskId = asNonEmptyString(raw.task_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const baselineId = asNonEmptyString(raw.baseline_id);
  const outletId = asNonEmptyString(raw.outlet_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const ownerId = asNonEmptyString(raw.owner_user_id);
  const issuedBy = asNonEmptyString(raw.issued_by);
  const revision = asPositiveInt(raw.revision);
  const weight = asPositiveInt(raw.weight_snapshot);
  const instruction = asNonEmptyString(raw.instruction);
  const proofReq = asNonEmptyString(raw.proof_requirement);
  const dueAt = asNonEmptyString(raw.due_at);
  const createdAt = asNonEmptyString(raw.created_at);
  if (
    !taskId ||
    !auditId ||
    !baselineId ||
    !outletId ||
    !ruleId ||
    !ownerId ||
    !issuedBy ||
    revision === null ||
    weight === null ||
    !instruction ||
    !proofReq ||
    !dueAt ||
    !createdAt ||
    !isOneOf(raw.status, CORRECTIVE_TASK_STATUSES)
  ) {
    return null;
  }
  const attempts = Array.isArray(raw.proof_attempts)
    ? raw.proof_attempts
        .map(parseProofAttempt)
        .filter((x): x is ProofAttemptDto => x !== null)
    : [];
  attempts.sort((a, b) => a.attempt_number - b.attempt_number);

  const decisions = Array.isArray(raw.decisions)
    ? raw.decisions
        .map(parseProofVerificationDecision)
        .filter((x): x is ProofVerificationDecisionDto => x !== null)
    : [];

  return {
    task_id: taskId,
    audit_id: auditId,
    baseline_id: baselineId,
    outlet_id: outletId,
    rule_id: ruleId,
    owner_user_id: ownerId,
    issued_by: issuedBy,
    revision,
    status: raw.status,
    weight_snapshot: weight,
    severity: asNonEmptyString(raw.severity) ?? "major",
    instruction,
    proof_requirement: proofReq,
    due_at: dueAt,
    verified_credit_granted: Boolean(raw.verified_credit_granted),
    resolved_by: asOptionalString(raw.resolved_by),
    resolved_at: asOptionalString(raw.resolved_at),
    created_at: createdAt,
    owner_eligible:
      typeof raw.owner_eligible === "boolean" ? raw.owner_eligible : true,
    eligible_dealer_user_id: asOptionalString(raw.eligible_dealer_user_id),
    eligible_dealer_name: asOptionalString(raw.eligible_dealer_name),
    proof_attempts: attempts,
    decisions,
  };
}

export function parseCorrectiveTaskList(
  raw: unknown,
): CorrectiveTaskDto[] | null {
  const arr = Array.isArray(raw)
    ? raw
    : isRecord(raw) && Array.isArray(raw.items)
      ? raw.items
      : null;
  if (!arr) {
    return null;
  }
  const out: CorrectiveTaskDto[] = [];
  for (const item of arr) {
    const parsed = parseCorrectiveTask(item);
    if (!parsed) {
      return null;
    }
    out.push(parsed);
  }
  return out;
}

export function parseTaskDecisionReceipt(
  raw: unknown,
): TaskDecisionReceiptDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const task = parseCorrectiveTask(raw.task);
  const auditStatus = asNonEmptyString(raw.audit_status);
  const auditRev = asPositiveInt(raw.audit_revision);
  const score = parseRationalScore(raw.score);
  if (!task || !auditStatus || auditRev === null || !score) {
    return null;
  }
  return {
    task,
    audit_status: auditStatus,
    audit_revision: auditRev,
    score,
  };
}

export function parseNotification(raw: unknown): NotificationDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const id = asNonEmptyString(raw.notification_id);
  const recipient = asNonEmptyString(raw.recipient_user_id);
  const eventType = asNonEmptyString(raw.event_type);
  const title = asNonEmptyString(raw.title);
  const body = asOptionalString(raw.body) ?? asOptionalString(raw.message) ?? "";
  const createdAt = asNonEmptyString(raw.created_at);
  if (!id || !recipient || !eventType || !title || !createdAt) {
    return null;
  }
  const priority = isOneOf(raw.priority, NOTIFICATION_PRIORITIES)
    ? raw.priority
    : "normal";
  const payloadDeepLink =
    isRecord(raw.payload) ? asOptionalString(raw.payload.deep_link) : null;
  return {
    notification_id: id,
    recipient_user_id: recipient,
    audit_id: asOptionalString(raw.audit_id),
    task_id: asOptionalString(raw.task_id),
    event_type: eventType,
    priority,
    title,
    body,
    deep_link: payloadDeepLink ?? asOptionalString(raw.deep_link),
    read_at: asOptionalString(raw.read_at),
    created_at: createdAt,
  };
}

export function parseNotificationsList(
  raw: unknown,
): NotificationsListDto | null {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    return null;
  }
  const total = asNonNegInt(raw.total);
  const unreadCount = asNonNegInt(raw.unread_count);
  if (total === null || unreadCount === null) {
    return null;
  }
  const items: NotificationDto[] = [];
  for (const item of raw.items) {
    const parsed = parseNotification(item);
    if (!parsed) {
      return null;
    }
    items.push(parsed);
  }
  return { items, total, unread_count: unreadCount };
}

export function parseReportSnapshot(raw: unknown): ReportSnapshotDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const reportId = asNonEmptyString(raw.report_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const status = asNonEmptyString(raw.status);
  const createdAt = asNonEmptyString(raw.created_at);
  const downloadUrl =
    asNonEmptyString(raw.download_url) ??
    (reportId ? `/api/v1/reports/${encodeURIComponent(reportId)}/download` : null);
  const stageRaw = raw.stage ?? raw.report_type;
  if (
    !reportId ||
    !auditId ||
    !status ||
    !createdAt ||
    !downloadUrl ||
    !isOneOf(stageRaw, REPORT_STAGES) ||
    !isOneOf(raw.audience, REPORT_AUDIENCES)
  ) {
    return null;
  }
  return {
    report_id: reportId,
    audit_id: auditId,
    stage: stageRaw,
    audience: raw.audience,
    audit_revision: asPositiveInt(raw.audit_revision) ?? 1,
    status,
    sha256_hex: asOptionalString(raw.sha256_hex),
    byte_size: asNonNegInt(raw.byte_size),
    failure_code: asOptionalString(raw.failure_code),
    generated_at: asOptionalString(raw.generated_at),
    created_at: createdAt,
    download_url: downloadUrl,
  };
}

export function parseReportSnapshotList(
  raw: unknown,
): ReportSnapshotDto[] | null {
  const arr = Array.isArray(raw)
    ? raw
    : isRecord(raw) && Array.isArray(raw.items)
      ? raw.items
      : null;
  if (!arr) {
    return null;
  }
  const out: ReportSnapshotDto[] = [];
  for (const item of arr) {
    const parsed = parseReportSnapshot(item);
    if (!parsed) {
      return null;
    }
    out.push(parsed);
  }
  return out;
}

export function parseAnalyticsOverview(
  raw: unknown,
): AnalyticsOverviewDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const scoredAudits = asNonNegInt(raw.scored_audits);
  const openTasks = asNonNegInt(raw.open_tasks ?? 0);
  const resolvedTasks = asNonNegInt(raw.resolved_tasks ?? 0);
  const overdueTasks = asNonNegInt(raw.overdue_tasks ?? 0);
  if (
    scoredAudits === null ||
    openTasks === null ||
    resolvedTasks === null ||
    overdueTasks === null
  ) {
    return null;
  }
  return {
    scored_audits: scoredAudits,
    average_original_score: asScoreDisplay(raw.average_original_score),
    average_current_score: asScoreDisplay(raw.average_current_score),
    open_tasks: openTasks,
    resolved_tasks: resolvedTasks,
    overdue_tasks: overdueTasks,
  };
}

export function parseAnalyticsCategories(
  raw: unknown,
): AnalyticsCategoryRowDto[] | null {
  if (!Array.isArray(raw)) {
    return null;
  }
  const out: AnalyticsCategoryRowDto[] = [];
  for (const item of raw) {
    if (!isRecord(item)) {
      return null;
    }
    const category = asNonEmptyString(item.category);
    if (!category) {
      return null;
    }
    out.push({
      category,
      pass: asNonNegInt(item.pass) ?? 0,
      fail: asNonNegInt(item.fail) ?? 0,
      not_applicable: asNonNegInt(item.not_applicable) ?? 0,
      repeat_fails: asNonNegInt(item.repeat_fails) ?? 0,
      pass_rate_pct: asScoreDisplay(item.pass_rate_pct),
    });
  }
  return out;
}

export function parseAnalyticsTrends(
  raw: unknown,
): AnalyticsTrendRowDto[] | null {
  if (!Array.isArray(raw)) {
    return null;
  }
  const out: AnalyticsTrendRowDto[] = [];
  for (const item of raw) {
    if (!isRecord(item)) {
      return null;
    }
    const istDate = asNonEmptyString(item.ist_date);
    const count = asNonNegInt(item.audit_count);
    if (!istDate || count === null) {
      return null;
    }
    out.push({
      ist_date: istDate,
      audit_count: count,
      average_original_score: asScoreDisplay(item.average_original_score),
      average_current_score: asScoreDisplay(item.average_current_score),
    });
  }
  return out;
}

export function parseAnalyticsRankings(
  raw: unknown,
): AnalyticsRankingsDto | null {
  if (!isRecord(raw) || !Array.isArray(raw.rankings)) {
    return null;
  }
  const rankings: AnalyticsRankingRowDto[] = [];
  for (const item of raw.rankings) {
    if (!isRecord(item)) {
      return null;
    }
    const rank = asPositiveInt(item.rank);
    const outletId = asNonEmptyString(item.outlet_id);
    const outletCode = asNonEmptyString(item.outlet_code);
    const outletName = asNonEmptyString(item.outlet_name);
    const auditId = asNonEmptyString(item.audit_id);
    if (!rank || !outletId || !outletCode || !outletName || !auditId) {
      return null;
    }
    rankings.push({
      rank,
      outlet_id: outletId,
      outlet_code: outletCode,
      outlet_name: outletName,
      region: asOptionalString(item.region),
      audit_id: auditId,
      approved_at: asOptionalString(item.approved_at),
      original_score: asScoreDisplay(item.original_score),
      current_score: asScoreDisplay(item.current_score),
      regional_average_original_score: asScoreDisplay(
        item.regional_average_original_score,
      ),
      regional_average_current_score: asScoreDisplay(
        item.regional_average_current_score,
      ),
      ranking_basis: asOptionalString(item.ranking_basis),
    });
  }
  const regionalAverages: Record<string, string | null> = {};
  if (isRecord(raw.regional_averages)) {
    for (const [k, v] of Object.entries(raw.regional_averages)) {
      regionalAverages[k] = asScoreDisplay(v);
    }
  }
  return { rankings, regional_averages: regionalAverages };
}

export function parseAnalyticsCorrectiveActions(
  raw: unknown,
): AnalyticsCorrectiveActionsDto | null {
  if (!isRecord(raw) || !isRecord(raw.by_status)) {
    return null;
  }
  const total = asNonNegInt(raw.total_tasks);
  if (total === null) {
    return null;
  }
  return {
    total_tasks: total,
    by_status: {
      open: asNonNegInt(raw.by_status.open) ?? 0,
      in_progress: asNonNegInt(raw.by_status.in_progress) ?? 0,
      awaiting_verification:
        asNonNegInt(raw.by_status.awaiting_verification) ?? 0,
      resolved: asNonNegInt(raw.by_status.resolved) ?? 0,
    },
    closure_rate_pct: asScoreDisplay(raw.closure_rate_pct),
  };
}

export function parseAnalyticsDrilldown(
  raw: unknown,
): AnalyticsDrilldownRowDto[] | null {
  if (!Array.isArray(raw)) {
    return null;
  }
  const out: AnalyticsDrilldownRowDto[] = [];
  for (const item of raw) {
    if (!isRecord(item)) {
      return null;
    }
    const auditId = asNonEmptyString(item.audit_id);
    const outletId = asNonEmptyString(item.outlet_id);
    const outletCode = asNonEmptyString(item.outlet_code);
    const checklistId = asNonEmptyString(item.checklist_id);
    const checklistVersion = asNonEmptyString(item.checklist_version);
    const approvedAt = asNonEmptyString(item.approved_at);
    const auditStatus = asNonEmptyString(item.audit_status);
    if (
      !auditId ||
      !outletId ||
      !outletCode ||
      !checklistId ||
      !checklistVersion ||
      !approvedAt ||
      !auditStatus
    ) {
      return null;
    }
    out.push({
      audit_id: auditId,
      outlet_id: outletId,
      outlet_code: outletCode,
      checklist_id: checklistId,
      checklist_version: checklistVersion,
      approved_at: approvedAt,
      original_score: asScoreDisplay(item.original_score),
      current_score: asScoreDisplay(item.current_score),
      verified_weight_v: asNonNegInt(item.verified_weight_v) ?? 0,
      audit_status: auditStatus,
    });
  }
  return out;
}

export function parseAnalysisJobV3(raw: unknown): AnalysisJobV3Dto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const jobId = asNonEmptyString(raw.job_id);
  const submissionId = asNonEmptyString(raw.submission_id);
  const submissionVersion = asPositiveInt(raw.submission_version);
  const auditId = asNonEmptyString(raw.audit_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  if (
    !jobId ||
    !submissionId ||
    submissionVersion === null ||
    !auditId ||
    !ruleId ||
    !isOneOf(raw.status, PROCESSING_STATUSES)
  ) {
    return null;
  }
  return {
    job_id: jobId,
    submission_id: submissionId,
    submission_version: submissionVersion,
    audit_id: auditId,
    rule_id: ruleId,
    status: raw.status,
    attempt_count: asNonNegInt(raw.attempt_count) ?? 0,
    max_attempts: asPositiveInt(raw.max_attempts) ?? 3,
    error_code: asOptionalString(raw.error_code),
    retryable: typeof raw.retryable === "boolean" ? raw.retryable : null,
    created_at: asOptionalString(raw.created_at),
    completed_at: asOptionalString(raw.completed_at),
    job_purpose: isOneOf(raw.job_purpose, JOB_PURPOSES)
      ? raw.job_purpose
      : null,
    verification_mode: isOneOf(raw.verification_mode, VERIFICATION_MODES)
      ? raw.verification_mode
      : null,
    proof_id: asOptionalString(raw.proof_id),
    privacy_disposition: asOptionalString(raw.privacy_disposition),
  };
}

export function parseAnalysisJobV3List(
  raw: unknown,
): AnalysisJobV3Dto[] | null {
  if (!Array.isArray(raw)) {
    return null;
  }
  const out: AnalysisJobV3Dto[] = [];
  for (const item of raw) {
    const parsed = parseAnalysisJobV3(item);
    if (!parsed) {
      return null;
    }
    out.push(parsed);
  }
  return out;
}

export function parseVisionFindingV3Meta(
  raw: unknown,
): VisionFindingV3Meta | null {
  if (!isRecord(raw) || raw.advisory_only !== true) {
    return null;
  }
  if (!isOneOf(raw.processing_status, PROCESSING_STATUSES)) {
    return null;
  }
  let outcome: ProposedOutcome | null = null;
  if (raw.processing_status === "completed") {
    if (!isOneOf(raw.proposed_outcome, PROPOSED_OUTCOMES)) {
      return null;
    }
    outcome = raw.proposed_outcome;
  } else if (raw.proposed_outcome !== null && raw.proposed_outcome !== undefined) {
    return null;
  }
  return {
    job_purpose: isOneOf(raw.job_purpose, JOB_PURPOSES)
      ? raw.job_purpose
      : null,
    verification_mode: isOneOf(raw.verification_mode, VERIFICATION_MODES)
      ? raw.verification_mode
      : null,
    proof_id: asOptionalString(raw.proof_id),
    processing_status: raw.processing_status,
    proposed_outcome: outcome,
    advisory_only: true,
  };
}

export function formatStrongEtag(revision: number): string {
  if (!Number.isInteger(revision) || revision < 1) {
    throw new Error(`Invalid revision for strong ETag: ${revision}`);
  }
  return `"${revision}"`;
}

export function parseStrongEtagRevision(etag: string | null): number | null {
  if (!etag) {
    return null;
  }
  const trimmed = etag.trim();
  // Reject weak ETags (`W/"..."`) strictly per Batch 3 contract.
  if (trimmed.startsWith("W/") || trimmed.startsWith("w/")) {
    return null;
  }
  const match = /^"(\d+)"$/.exec(trimmed);
  if (!match) {
    return null;
  }
  const parsed = Number(match[1]);
  return Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
}

export function formatScoreOrDash(value: string | null | undefined): string {
  if (!value || value.trim().length === 0) {
    return "—";
  }
  return value.endsWith("%") ? value : `${value}%`;
}

export function parsePrivacyClearanceStatus(
  raw: unknown,
): PrivacyClearanceStatusDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const assetId = asNonEmptyString(raw.asset_id);
  const mediaUrl = asNonEmptyString(raw.media_url);
  const privacyDisposition = asNonEmptyString(raw.privacy_disposition);
  const sourceSha = asNonEmptyString(raw.source_sha256_hex);
  const assetType =
    raw.asset_type === "evidence" ||
    raw.asset_type === "correction_proof" ||
    raw.asset_type === "reference_image"
      ? raw.asset_type
      : null;
  const consentStatus =
    raw.consent_status === "absent" ||
    raw.consent_status === "granted" ||
    raw.consent_status === "withdrawn" ||
    raw.consent_status === "not_applicable"
      ? raw.consent_status
      : null;
  if (
    !assetId ||
    !mediaUrl ||
    !privacyDisposition ||
    !sourceSha ||
    !assetType ||
    !consentStatus
  ) {
    return null;
  }
  const regions: MaskRegionDto[] = [];
  if (Array.isArray(raw.masked_regions)) {
    for (const r of raw.masked_regions) {
      if (!isRecord(r)) {
        continue;
      }
      const xMin = Number(r.x_min);
      const yMin = Number(r.y_min);
      const xMax = Number(r.x_max);
      const yMax = Number(r.y_max);
      if (
        Number.isFinite(xMin) &&
        Number.isFinite(yMin) &&
        Number.isFinite(xMax) &&
        Number.isFinite(yMax)
      ) {
        regions.push({
          x_min: xMin,
          y_min: yMin,
          x_max: xMax,
          y_max: yMax,
          reason: asNonEmptyString(r.reason) ?? "pii_redaction",
        });
      }
    }
  }
  return {
    asset_type: assetType,
    asset_id: assetId,
    audit_id: asOptionalString(raw.audit_id),
    media_url: mediaUrl,
    consent_status: consentStatus,
    privacy_disposition: privacyDisposition,
    clearance_decision: asOptionalString(raw.clearance_decision),
    clearance_note: asOptionalString(raw.clearance_note),
    cleared_by_user_id: asOptionalString(raw.cleared_by_user_id),
    reviewer_role: asOptionalString(raw.reviewer_role),
    source_sha256_hex: sourceSha,
    derived_sha256_hex: asOptionalString(raw.derived_sha256_hex),
    exif_orientation: asNonNegInt(raw.exif_orientation),
    width: asNonNegInt(raw.width),
    height: asNonNegInt(raw.height),
    masked_regions: regions,
    created_at: asOptionalString(raw.created_at),
  };
}
