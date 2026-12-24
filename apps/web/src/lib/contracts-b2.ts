import {
  PROCESSING_STATUSES,
  PROPOSED_OUTCOMES,
  type AllowedMediaType,
  type ProcessingStatus,
  type ProposedOutcome,
} from "./audit-types";

export const ACCOUNT_ROLES = ["ADMIN", "DEALER", "AUDITOR"] as const;
export type AccountRole = (typeof ACCOUNT_ROLES)[number];

export const ACCOUNT_STATUSES = [
  "pending_activation",
  "active",
  "disabled",
] as const;
export type AccountStatus = (typeof ACCOUNT_STATUSES)[number];

export const OUTLET_STATUSES = ["active", "archived"] as const;
export type OutletStatus = (typeof OUTLET_STATUSES)[number];

export const CHECKLIST_STATUSES = ["draft", "published"] as const;
export type ChecklistStatus = (typeof CHECKLIST_STATUSES)[number];

export const RULE_SEVERITIES = ["critical", "major", "minor"] as const;
export type RuleSeverity = (typeof RULE_SEVERITIES)[number];

export const AUDIT_STATUSES = [
  "assigned",
  "in_progress",
  "submitted",
  "in_review",
  "retake_requested",
  "resubmitted",
  "review_completed",
  "correction_open",
  "closed",
  "superseded",
] as const;
export type AuditStatus = (typeof AUDIT_STATUSES)[number];

export const LIFECYCLE_VERSIONS = ["v2", "v3"] as const;
export type LifecycleVersion = (typeof LIFECYCLE_VERSIONS)[number];

export const DECISION_TYPES = [
  "confirm_ai",
  "override_ai",
  "manual_decision",
  "accept_na",
  "reject_na",
  "request_retake",
] as const;
export type DecisionType = (typeof DECISION_TYPES)[number];

export const FINAL_OUTCOMES = ["pass", "fail", "not_applicable"] as const;
export type FinalOutcome = (typeof FINAL_OUTCOMES)[number];

export const QUALITY_WARNING_CODES = [
  "low_resolution",
  "blurry",
  "too_dark",
  "too_bright",
  "framing_warning",
  "ambiguous_view",
] as const;
export type QualityWarningCode = (typeof QUALITY_WARNING_CODES)[number];

export const RETAKE_STATUSES = ["open", "resubmitted", "resolved"] as const;
export type RetakeStatus = (typeof RETAKE_STATUSES)[number];

export const NA_REQUEST_STATUSES = ["pending", "accepted", "rejected"] as const;
export type NaRequestStatus = (typeof NA_REQUEST_STATUSES)[number];

export interface AuthAccount {
  user_id: string;
  email: string;
  full_name: string;
  role: AccountRole;
  status: AccountStatus;
  outlet_id: string | null;
  outlet_name: string | null;
  created_at: string | null;
  updated_at: string | null;
  disabled_at: string | null;
}

export interface AuthSessionState {
  account: AuthAccount;
  csrf_token: string;
}

export interface ActivationValidationDto {
  valid: boolean;
  email: string;
  full_name: string;
  expires_at: string;
  password_policy: string | null;
}

export interface AuditEventDto {
  event_id: string;
  audit_id: string;
  actor_user_id: string | null;
  actor_name: string | null;
  actor_role: string;
  event_type: string;
  summary: string | null;
  payload: Record<string, unknown> | null;
  created_at: string;
}

export interface AdminOverview {
  total_outlets: number;
  total_assigned_audits: number;
  pending_submissions: number;
  awaiting_review: number;
  overdue_audits: number;
  recent_activity: AuditEventDto[];
}

export interface OutletDto {
  outlet_id: string;
  code: string;
  name: string;
  city: string | null;
  region: string | null;
  status: OutletStatus;
  assigned_dealer_user_id: string | null;
  assigned_dealer_name: string | null;
  assigned_dealer_email: string | null;
  active_audit_count: number | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface ChecklistRuleDto {
  rule_id: string;
  title: string;
  category: string;
  criterion: string;
  required_view: string;
  weight: number;
  severity: RuleSeverity;
  na_eligible: boolean;
  reference_image_required: boolean;
  reference_image_id: string | null;
  reference_image_url: string | null;
  display_order: number;
  latest_evidence_id: string | null;
  verification_mode?: "visual_only" | "mixed" | "manual_only";
  answer_type_status?: "confirmed" | "needs_human_confirmation";
  source_question_id?: string | null;
  stable_key?: string | null;
  retake_guidance?: string | null;
  subject_linkage?: string | null;
  focus_area_id?: string | null;
  reference_approved_by?: string | null;
  reference_approved_at?: string | null;
}

export interface ChecklistVersionDto {
  checklist_id: string;
  version: string;
  title: string;
  description: string | null;
  status: ChecklistStatus;
  revision?: number;
  source_kind?: string;
  source_fingerprint?: string | null;
  published_at: string | null;
  created_by: string | null;
  created_at: string | null;
  rules: ChecklistRuleDto[];
}

export interface ChecklistDto {
  checklist_id: string;
  title: string;
  description: string | null;
  latest_version: string | null;
  versions: ChecklistVersionDto[];
}

export interface AuditSummaryDto {
  audit_id: string;
  outlet_id: string;
  outlet_code: string | null;
  outlet_name: string;
  outlet_city: string | null;
  checklist_id: string;
  checklist_version: string;
  checklist_title: string | null;
  assigned_auditor_user_id: string | null;
  assigned_auditor_name: string | null;
  assigned_dealer_user_id: string | null;
  assigned_dealer_name: string | null;
  status: AuditStatus;
  lifecycle_version?: LifecycleVersion;
  revision?: number;
  due_at: string;
  active_retake_due_at: string | null;
  is_overdue: boolean;
  total_rules: number | null;
  ready_rules: number | null;
  has_open_retake: boolean;
  latest_submission_version: number | null;
  submitted_at: string | null;
  reviewed_at: string | null;
}

export interface QualityWarningDto {
  code: QualityWarningCode;
  severity: "warning";
  guidance: string;
}

export interface UploadedEvidenceB2Dto {
  evidence_id: string;
  audit_id: string;
  rule_id: string;
  uploaded_by: string;
  media_type: AllowedMediaType;
  byte_size: number;
  private_url: string;
  sha256_hex: string | null;
  processing_status: ProcessingStatus | null;
  quality_warnings: QualityWarningDto[];
  uploaded_at: string;
  submission_id: string | null;
  submission_version: number | null;
  original_filename: string | null;
}

export interface DraftNaRequestDto {
  rule_id: string;
  reason: string;
  status?: NaRequestStatus;
  decision_reason?: string | null;
}

export interface DraftSubmissionDto {
  audit_id: string;
  submission_id: string | null;
  submission_version: number | null;
  rule_evidence_map: Record<string, string[]>;
  na_requests: DraftNaRequestDto[];
  evidence_items: UploadedEvidenceB2Dto[];
  updated_at: string | null;
}

export interface SubmissionReceiptDto {
  submission_id: string;
  audit_id: string;
  submission_version: number;
  submission_type: "initial" | "retake";
  status: string;
  submitted_at: string;
  analysis_job_ids: string[];
  processing_status: ProcessingStatus | null;
}

export interface AnalysisJobDto {
  job_id: string;
  submission_id: string;
  submission_version: number;
  audit_id: string;
  rule_id: string;
  status: ProcessingStatus;
  attempt_count: number;
  max_attempts: number;
  error_code: string | null;
  retryable: boolean | null;
  created_at: string | null;
  completed_at: string | null;
}

export interface BoundingRegionDto {
  evidence_id: string;
  label: string;
  x_min: number;
  y_min: number;
  x_max: number;
  y_max: number;
}

export interface ProposedFindingB2Dto {
  finding_id: string;
  job_id: string;
  audit_id: string;
  rule_id: string;
  submission_id: string;
  submission_version: number;
  evidence_ids: string[];
  processing_status: ProcessingStatus;
  proposed_outcome: ProposedOutcome | null;
  observation: string;
  bounding_regions: BoundingRegionDto[];
  quality_warnings: QualityWarningDto[];
  advisory_only: true;
  model_name: string | null;
  prompt_version: string | null;
  completed_at: string | null;
}

export interface HumanDecisionDto {
  decision_id: string;
  audit_id: string;
  rule_id: string;
  submission_id: string;
  submission_version: number | null;
  finding_id: string | null;
  decision_type: DecisionType;
  final_outcome: FinalOutcome | null;
  reason: string | null;
  linked_evidence_ids: string[];
  decided_by: string;
  decided_by_name: string | null;
  decided_at: string;
  is_current: boolean;
}

export interface RetakeRequestDto {
  retake_id: string;
  audit_id: string;
  rule_id: string;
  submission_id: string;
  requested_by: string;
  requested_by_name: string | null;
  reason: string;
  retake_due_at: string;
  status: RetakeStatus;
  resolved_submission_id: string | null;
  created_at: string;
}

export interface AuditDetailDto extends AuditSummaryDto {
  rules: ChecklistRuleDto[];
  latest_submission: SubmissionReceiptDto | null;
  retakes: RetakeRequestDto[];
  approved_outcomes: HumanDecisionDto[];
  summary_note: string | null;
}

export interface AuditorSubmissionVersionDto {
  submission_id: string;
  submission_version: number;
  submission_type: "initial" | "retake";
  submitted_at: string;
  evidence_items: UploadedEvidenceB2Dto[];
}

export interface AuditorReviewRuleDto {
  rule: ChecklistRuleDto;
  current_submission_id: string | null;
  current_submission_version: number | null;
  current_evidence: UploadedEvidenceB2Dto[];
  historical_evidence: UploadedEvidenceB2Dto[];
  na_request: DraftNaRequestDto | null;
  analysis_job: AnalysisJobDto | null;
  finding: ProposedFindingB2Dto | null;
  current_decision: HumanDecisionDto | null;
  decision_history: HumanDecisionDto[];
  retakes: RetakeRequestDto[];
}

export interface AuditorReviewWorkspaceDto {
  audit: AuditDetailDto;
  submissions: AuditorSubmissionVersionDto[];
  rules: AuditorReviewRuleDto[];
  can_complete_review: boolean;
  incomplete_reasons: string[];
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ApiErrorDetailItem {
  loc: string[] | null;
  msg: string;
  type: string | null;
}

export interface StructuredApiError {
  error: {
    code: string;
    message: string;
    details: ApiErrorDetailItem[] | null;
    request_id: string | null;
  } | null;
  detail: string | null;
  sanitized_message: string;
  code: string | null;
  request_id: string | null;
}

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

function asNonNegInt(value: unknown): number | null {
  return typeof value === "number" &&
    Number.isInteger(value) &&
    Number.isFinite(value) &&
    value >= 0
    ? value
    : null;
}

function asPositiveInt(value: unknown): number | null {
  return typeof value === "number" &&
    Number.isInteger(value) &&
    Number.isFinite(value) &&
    value >= 1
    ? value
    : null;
}

function isOneOf<T extends string>(
  value: unknown,
  allowed: readonly T[],
): value is T {
  return typeof value === "string" && (allowed as readonly string[]).includes(value);
}

const B2_UPLOAD_MEDIA_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;

export function sanitizeDetailText(raw: string): string | null {
  const collapsed = raw.replace(/\s+/g, " ").trim();
  if (!collapsed) {
    return null;
  }
  if (
    /traceback\s*\(most recent call last\)/i.test(collapsed) ||
    /<!doctype|<html|<body/i.test(collapsed) ||
    /[A-Za-z]:\\|\/(home|Users|var|etc|srv|opt|app)\//.test(collapsed) ||
    /\bFile\s+"[^"]+",\s+line\s+\d+/i.test(collapsed) ||
    /\bat\s+[A-Za-z0-9_$.]+\s+\([^)]+\)/.test(collapsed) ||
    /activate\?token=/i.test(collapsed)
  ) {
    return null;
  }
  if (collapsed.length <= 240) {
    return collapsed;
  }
  return `${collapsed.slice(0, 237).trimEnd()}...`;
}

export function parseStructuredApiError(raw: unknown): StructuredApiError {
  if (!isRecord(raw)) {
    return {
      error: null,
      detail: null,
      sanitized_message: "Request failed with an unreadable response.",
      code: null,
      request_id: null,
    };
  }

  let parsedErrorObj: StructuredApiError["error"] = null;
  if (isRecord(raw.error)) {
    const code = asNonEmptyString(raw.error.code) ?? "API_ERROR";
    const msgRaw = asNonEmptyString(raw.error.message) ?? "";
    const msg = sanitizeDetailText(msgRaw) ?? "Request failed.";
    const reqId = asOptionalString(raw.error.request_id);
    let details: ApiErrorDetailItem[] | null = null;
    if (Array.isArray(raw.error.details)) {
      details = raw.error.details
        .map((item): ApiErrorDetailItem | null => {
          if (!isRecord(item)) {
            return null;
          }
          const itemMsg = asNonEmptyString(item.msg ?? item.message);
          const safeMsg = itemMsg ? sanitizeDetailText(itemMsg) : null;
          if (!safeMsg) {
            return null;
          }
          const loc = Array.isArray(item.loc)
            ? item.loc.map((part) => String(part))
            : null;
          return {
            loc,
            msg: safeMsg,
            type: asOptionalString(item.type),
          };
        })
        .filter((x): x is ApiErrorDetailItem => x !== null);
      if (details.length === 0) {
        details = null;
      }
    }
    parsedErrorObj = {
      code,
      message: msg,
      details,
      request_id: reqId,
    };
  }

  let detailStr: string | null = null;
  if (typeof raw.detail === "string") {
    detailStr = sanitizeDetailText(raw.detail);
  } else if (Array.isArray(raw.detail)) {
    const msgs = raw.detail
      .map((item) => {
        if (isRecord(item) && typeof item.msg === "string") {
          return sanitizeDetailText(item.msg);
        }
        return null;
      })
      .filter((m): m is string => m !== null);
    if (msgs.length > 0) {
      detailStr = sanitizeDetailText(msgs.join("; "));
    }
  } else if (typeof raw.message === "string") {
    detailStr = sanitizeDetailText(raw.message);
  }

  const sanitizedMessage =
    parsedErrorObj?.message ??
    detailStr ??
    "The request could not be completed.";

  return {
    error: parsedErrorObj,
    detail: detailStr,
    sanitized_message: sanitizedMessage,
    code: parsedErrorObj?.code ?? null,
    request_id: parsedErrorObj?.request_id ?? null,
  };
}

export function parseAuthAccount(raw: unknown): AuthAccount | null {
  if (!isRecord(raw)) {
    return null;
  }
  const userId = asNonEmptyString(raw.user_id);
  const email = asNonEmptyString(raw.email);
  const fullName = asNonEmptyString(raw.full_name ?? raw.display_name);
  if (
    !userId ||
    !email ||
    !fullName ||
    !isOneOf(raw.role, ACCOUNT_ROLES) ||
    !isOneOf(raw.status, ACCOUNT_STATUSES)
  ) {
    return null;
  }

  return {
    user_id: userId,
    email,
    full_name: fullName,
    role: raw.role,
    status: raw.status,
    outlet_id: asOptionalString(raw.outlet_id),
    outlet_name: asOptionalString(raw.outlet_name),
    created_at: asOptionalString(raw.created_at),
    updated_at: asOptionalString(raw.updated_at),
    disabled_at: asOptionalString(raw.disabled_at),
  };
}

export function parseAuthSessionState(raw: unknown): AuthSessionState | null {
  if (!isRecord(raw)) {
    return null;
  }
  const account = parseAuthAccount(raw.account);
  const csrfToken = asNonEmptyString(raw.csrf_token);
  if (!account || !csrfToken) {
    return null;
  }
  return {
    account,
    csrf_token: csrfToken,
  };
}

export function parseActivationValidation(
  raw: unknown,
): ActivationValidationDto | null {
  if (!isRecord(raw) || typeof raw.valid !== "boolean") {
    return null;
  }
  const email = asNonEmptyString(raw.email);
  const fullName = asNonEmptyString(raw.full_name);
  const expiresAt = asNonEmptyString(raw.expires_at);
  if (!email || !fullName || !expiresAt) {
    return null;
  }
  return {
    valid: raw.valid,
    email,
    full_name: fullName,
    expires_at: expiresAt,
    password_policy: asOptionalString(raw.password_policy),
  };
}

export function parseAuditEvent(raw: unknown): AuditEventDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const eventId = asNonEmptyString(raw.event_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const actorRole = asNonEmptyString(raw.actor_role) ?? "SYSTEM";
  const eventType = asNonEmptyString(raw.event_type);
  const createdAt = asNonEmptyString(raw.created_at);
  if (!eventId || !auditId || !eventType || !createdAt) {
    return null;
  }
  return {
    event_id: eventId,
    audit_id: auditId,
    actor_user_id: asOptionalString(raw.actor_user_id),
    actor_name: asOptionalString(raw.actor_name),
    actor_role: actorRole,
    event_type: eventType,
    summary: asOptionalString(raw.summary),
    payload: isRecord(raw.payload) ? raw.payload : null,
    created_at: createdAt,
  };
}

export function parseAdminOverview(raw: unknown): AdminOverview | null {
  if (!isRecord(raw)) {
    return null;
  }
  const totalOutlets = asNonNegInt(raw.total_outlets);
  const totalAssignedAudits = asNonNegInt(raw.total_assigned_audits);
  const pendingSubmissions = asNonNegInt(raw.pending_submissions);
  const awaitingReview = asNonNegInt(raw.awaiting_review);
  const overdueAudits = asNonNegInt(raw.overdue_audits);
  if (
    totalOutlets === null ||
    totalAssignedAudits === null ||
    pendingSubmissions === null ||
    awaitingReview === null ||
    overdueAudits === null ||
    !Array.isArray(raw.recent_activity)
  ) {
    return null;
  }

  const events = raw.recent_activity
    .map(parseAuditEvent)
    .filter((item): item is AuditEventDto => item !== null);

  return {
    total_outlets: totalOutlets,
    total_assigned_audits: totalAssignedAudits,
    pending_submissions: pendingSubmissions,
    awaiting_review: awaitingReview,
    overdue_audits: overdueAudits,
    recent_activity: events,
  };
}

export function parseOutlet(raw: unknown): OutletDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const outletId = asNonEmptyString(raw.outlet_id);
  const code = asNonEmptyString(raw.code);
  const name = asNonEmptyString(raw.name);
  if (!outletId || !code || !name || !isOneOf(raw.status, OUTLET_STATUSES)) {
    return null;
  }
  const dealerUserId =
    asOptionalString(raw.assigned_dealer_user_id) ??
    asOptionalString(raw.dealer_user_id);

  return {
    outlet_id: outletId,
    code,
    name,
    city: asOptionalString(raw.city),
    region: asOptionalString(raw.region),
    status: raw.status,
    assigned_dealer_user_id: dealerUserId,
    assigned_dealer_name: asOptionalString(raw.assigned_dealer_name),
    assigned_dealer_email: asOptionalString(raw.assigned_dealer_email),
    active_audit_count: asNonNegInt(raw.active_audit_count),
    created_at: asOptionalString(raw.created_at),
    updated_at: asOptionalString(raw.updated_at),
  };
}

export function parseChecklistRule(raw: unknown): ChecklistRuleDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const ruleId = asNonEmptyString(raw.rule_id);
  const title = asNonEmptyString(raw.title);
  const category = asNonEmptyString(raw.category) ?? "general";
  const criterion = asNonEmptyString(raw.criterion);
  const requiredView = asNonEmptyString(raw.required_view);
  const weight = asPositiveInt(raw.weight ?? 1);
  const severityRaw = raw.severity ?? "major";
  if (
    !ruleId ||
    !title ||
    !criterion ||
    !requiredView ||
    weight === null ||
    !isOneOf(severityRaw, RULE_SEVERITIES)
  ) {
    return null;
  }

  const naEligible =
    typeof raw.na_eligible === "boolean" ? raw.na_eligible : false;
  const refRequired =
    typeof raw.reference_image_required === "boolean"
      ? raw.reference_image_required
      : false;
  const displayOrder = asNonNegInt(raw.display_order) ?? 0;

  return {
    rule_id: ruleId,
    title,
    category,
    criterion,
    required_view: requiredView,
    weight,
    severity: severityRaw,
    na_eligible: naEligible,
    reference_image_required: refRequired,
    reference_image_id: asOptionalString(raw.reference_image_id),
    reference_image_url: asOptionalString(raw.reference_image_url),
    display_order: displayOrder,
    latest_evidence_id: asOptionalString(raw.latest_evidence_id),
    verification_mode:
      raw.verification_mode === "visual_only" ||
      raw.verification_mode === "mixed" ||
      raw.verification_mode === "manual_only"
        ? raw.verification_mode
        : undefined,
    answer_type_status:
      raw.answer_type_status === "confirmed" ||
      raw.answer_type_status === "needs_human_confirmation"
        ? raw.answer_type_status
        : undefined,
    source_question_id: asOptionalString(raw.source_question_id),
    stable_key: asOptionalString(raw.stable_key),
    focus_area_id: asOptionalString(raw.focus_area_id),
    retake_guidance: asOptionalString(raw.retake_guidance),
    subject_linkage: asOptionalString(raw.subject_linkage),
    reference_approved_by: asOptionalString(raw.reference_approved_by),
    reference_approved_at: asOptionalString(raw.reference_approved_at),
  };
}

export function parseChecklistVersion(raw: unknown): ChecklistVersionDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const checklistId = asNonEmptyString(raw.checklist_id);
  const version = asNonEmptyString(raw.version);
  const title = asNonEmptyString(raw.title);
  if (
    !checklistId ||
    !version ||
    !title ||
    !isOneOf(raw.status, CHECKLIST_STATUSES) ||
    !Array.isArray(raw.rules)
  ) {
    return null;
  }

  const rules: ChecklistRuleDto[] = [];
  for (const r of raw.rules) {
    const parsed = parseChecklistRule(r);
    if (!parsed) {
      return null;
    }
    rules.push(parsed);
  }
  rules.sort((a, b) => a.display_order - b.display_order);

  return {
    checklist_id: checklistId,
    version,
    title,
    description: asOptionalString(raw.description),
    status: raw.status,
    revision: asPositiveInt(raw.revision) ?? undefined,
    source_kind: asOptionalString(raw.source_kind) ?? undefined,
    source_fingerprint: asOptionalString(raw.source_fingerprint),
    published_at: asOptionalString(raw.published_at),
    created_by: asOptionalString(raw.created_by),
    created_at: asOptionalString(raw.created_at),
    rules,
  };
}

export function parseChecklist(raw: unknown): ChecklistDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const checklistId = asNonEmptyString(raw.checklist_id);
  const title = asNonEmptyString(raw.title);
  if (!checklistId || !title || !Array.isArray(raw.versions)) {
    return null;
  }
  const versions: ChecklistVersionDto[] = [];
  for (const v of raw.versions) {
    const parsed = parseChecklistVersion(v);
    if (!parsed) {
      return null;
    }
    versions.push(parsed);
  }
  return {
    checklist_id: checklistId,
    title,
    description: asOptionalString(raw.description),
    latest_version: asOptionalString(raw.latest_version),
    versions,
  };
}

export function parseQualityWarning(raw: unknown): QualityWarningDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const guidance = asNonEmptyString(raw.guidance);
  if (
    !isOneOf(raw.code, QUALITY_WARNING_CODES) ||
    raw.severity !== "warning" ||
    !guidance
  ) {
    return null;
  }
  return {
    code: raw.code,
    severity: "warning",
    guidance,
  };
}

export function parseBoundingRegion(raw: unknown): BoundingRegionDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const evidenceId = asNonEmptyString(raw.evidence_id);
  const label = asNonEmptyString(raw.label);
  const { x_min, y_min, x_max, y_max } = raw;
  if (
    !evidenceId ||
    !label ||
    typeof x_min !== "number" ||
    typeof y_min !== "number" ||
    typeof x_max !== "number" ||
    typeof y_max !== "number" ||
    !Number.isFinite(x_min) ||
    !Number.isFinite(y_min) ||
    !Number.isFinite(x_max) ||
    !Number.isFinite(y_max) ||
    x_min < 0 ||
    x_min >= x_max ||
    x_max > 1 ||
    y_min < 0 ||
    y_min >= y_max ||
    y_max > 1
  ) {
    return null;
  }
  return {
    evidence_id: evidenceId,
    label,
    x_min,
    y_min,
    x_max,
    y_max,
  };
}

export function parseUploadedEvidenceB2(
  raw: unknown,
): UploadedEvidenceB2Dto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const evidenceId = asNonEmptyString(raw.evidence_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const uploadedBy = asNonEmptyString(raw.uploaded_by);
  const privateUrl = asNonEmptyString(raw.private_url);
  const uploadedAt = asNonEmptyString(raw.uploaded_at);
  if (
    !evidenceId ||
    !auditId ||
    !ruleId ||
    !uploadedBy ||
    !isOneOf(raw.media_type, B2_UPLOAD_MEDIA_TYPES) ||
    typeof raw.byte_size !== "number" ||
    !Number.isFinite(raw.byte_size) ||
    raw.byte_size <= 0 ||
    !privateUrl ||
    !uploadedAt
  ) {
    return null;
  }

  const warnings: QualityWarningDto[] = Array.isArray(raw.quality_warnings)
    ? raw.quality_warnings
        .map(parseQualityWarning)
        .filter((w): w is QualityWarningDto => w !== null)
    : [];

  return {
    evidence_id: evidenceId,
    audit_id: auditId,
    rule_id: ruleId,
    uploaded_by: uploadedBy,
    media_type: raw.media_type,
    byte_size: raw.byte_size,
    private_url: privateUrl,
    sha256_hex: asOptionalString(raw.sha256_hex),
    processing_status: isOneOf(raw.processing_status, PROCESSING_STATUSES)
      ? raw.processing_status
      : null,
    quality_warnings: warnings,
    uploaded_at: uploadedAt,
    submission_id: asOptionalString(raw.submission_id),
    submission_version: asPositiveInt(raw.submission_version),
    original_filename: asOptionalString(raw.original_filename),
  };
}

export function parseAuditSummary(raw: unknown): AuditSummaryDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const auditId = asNonEmptyString(raw.audit_id);
  const outletObj = isRecord(raw.outlet) ? raw.outlet : null;
  const checklistObj = isRecord(raw.checklist) ? raw.checklist : null;
  const auditorObj = isRecord(raw.assigned_auditor) ? raw.assigned_auditor : null;

  const outletId =
    asNonEmptyString(raw.outlet_id) ??
    (outletObj ? asNonEmptyString(outletObj.outlet_id) : null);
  const outletName =
    asNonEmptyString(raw.outlet_name) ??
    (outletObj ? asNonEmptyString(outletObj.name) : null);
  const checklistId =
    asNonEmptyString(raw.checklist_id) ??
    (checklistObj ? asNonEmptyString(checklistObj.checklist_id) : null);
  const checklistVersion =
    asNonEmptyString(raw.checklist_version) ??
    (checklistObj ? asNonEmptyString(checklistObj.version) : null);
  const dueAt = asNonEmptyString(raw.due_at);

  if (
    !auditId ||
    !outletId ||
    !outletName ||
    !checklistId ||
    !checklistVersion ||
    !isOneOf(raw.status, AUDIT_STATUSES) ||
    !dueAt
  ) {
    return null;
  }

  const activeRetakeDueAt = asOptionalString(raw.active_retake_due_at);
  const serverOverdue =
    typeof raw.is_overdue === "boolean" ? raw.is_overdue : false;

  return {
    audit_id: auditId,
    outlet_id: outletId,
    outlet_code:
      asOptionalString(raw.outlet_code) ??
      (outletObj ? asOptionalString(outletObj.code) : null),
    outlet_name: outletName,
    outlet_city:
      asOptionalString(raw.outlet_city) ??
      (outletObj ? asOptionalString(outletObj.city) : null),
    checklist_id: checklistId,
    checklist_version: checklistVersion,
    checklist_title:
      asOptionalString(raw.checklist_title) ??
      (checklistObj ? asOptionalString(checklistObj.title) : null),
    assigned_auditor_user_id:
      asOptionalString(raw.assigned_auditor_user_id) ??
      (auditorObj ? asOptionalString(auditorObj.user_id) : null),
    assigned_auditor_name:
      asOptionalString(raw.assigned_auditor_name) ??
      (auditorObj
        ? asOptionalString(auditorObj.full_name ?? auditorObj.display_name)
        : null),
    assigned_dealer_user_id: asOptionalString(raw.assigned_dealer_user_id),
    assigned_dealer_name: asOptionalString(raw.assigned_dealer_name),
    status: raw.status,
    lifecycle_version: isOneOf(raw.lifecycle_version, LIFECYCLE_VERSIONS)
      ? raw.lifecycle_version
      : "v2",
    revision: asPositiveInt(raw.revision) ?? 1,
    due_at: dueAt,
    active_retake_due_at: activeRetakeDueAt,
    is_overdue: serverOverdue,
    total_rules: asNonNegInt(raw.total_rules),
    ready_rules: asNonNegInt(raw.ready_rules),
    has_open_retake:
      typeof raw.has_open_retake === "boolean"
        ? raw.has_open_retake
        : raw.status === "retake_requested",
    latest_submission_version: asPositiveInt(raw.latest_submission_version),
    submitted_at: asOptionalString(raw.submitted_at),
    reviewed_at: asOptionalString(raw.reviewed_at),
  };
}

export function parseSubmissionReceipt(
  raw: unknown,
): SubmissionReceiptDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const submissionId = asNonEmptyString(raw.submission_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const submissionVersion = asPositiveInt(raw.submission_version);
  const submittedAt = asNonEmptyString(raw.submitted_at);
  const status = asNonEmptyString(raw.status) ?? "submitted";
  if (
    !submissionId ||
    !auditId ||
    submissionVersion === null ||
    !submittedAt ||
    (raw.submission_type !== "initial" && raw.submission_type !== "retake") ||
    !Array.isArray(raw.analysis_job_ids)
  ) {
    return null;
  }

  return {
    submission_id: submissionId,
    audit_id: auditId,
    submission_version: submissionVersion,
    submission_type: raw.submission_type,
    status,
    submitted_at: submittedAt,
    analysis_job_ids: raw.analysis_job_ids
      .map(asNonEmptyString)
      .filter((x): x is string => x !== null),
    processing_status: isOneOf(raw.processing_status, PROCESSING_STATUSES)
      ? raw.processing_status
      : null,
  };
}

export function parseHumanDecision(raw: unknown): HumanDecisionDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const decisionId = asNonEmptyString(raw.decision_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const submissionId = asNonEmptyString(raw.submission_id);
  const decidedBy = asNonEmptyString(raw.decided_by);
  const decidedAt = asNonEmptyString(raw.decided_at);
  if (
    !decisionId ||
    !auditId ||
    !ruleId ||
    !submissionId ||
    !decidedBy ||
    !decidedAt ||
    !isOneOf(raw.decision_type, DECISION_TYPES)
  ) {
    return null;
  }

  let finalOutcome: FinalOutcome | null = null;
  if (raw.final_outcome !== null && raw.final_outcome !== undefined) {
    if (!isOneOf(raw.final_outcome, FINAL_OUTCOMES)) {
      return null;
    }
    finalOutcome = raw.final_outcome;
  }

  const linkedIds = Array.isArray(raw.linked_evidence_ids)
    ? raw.linked_evidence_ids
        .map(asNonEmptyString)
        .filter((x): x is string => x !== null)
    : [];

  return {
    decision_id: decisionId,
    audit_id: auditId,
    rule_id: ruleId,
    submission_id: submissionId,
    submission_version: asPositiveInt(raw.submission_version),
    finding_id: asOptionalString(raw.finding_id),
    decision_type: raw.decision_type,
    final_outcome: finalOutcome,
    reason: asOptionalString(raw.reason),
    linked_evidence_ids: linkedIds,
    decided_by: decidedBy,
    decided_by_name: asOptionalString(raw.decided_by_name),
    decided_at: decidedAt,
    is_current: typeof raw.is_current === "boolean" ? raw.is_current : true,
  };
}

export function parseRetakeRequest(raw: unknown): RetakeRequestDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const retakeId = asNonEmptyString(raw.retake_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const submissionId = asNonEmptyString(raw.submission_id);
  const requestedBy = asNonEmptyString(raw.requested_by);
  const reason = asNonEmptyString(raw.reason);
  const retakeDueAt = asNonEmptyString(raw.retake_due_at);
  const createdAt = asNonEmptyString(raw.created_at);
  if (
    !retakeId ||
    !auditId ||
    !ruleId ||
    !submissionId ||
    !requestedBy ||
    !reason ||
    !retakeDueAt ||
    !createdAt ||
    !isOneOf(raw.status, RETAKE_STATUSES)
  ) {
    return null;
  }

  return {
    retake_id: retakeId,
    audit_id: auditId,
    rule_id: ruleId,
    submission_id: submissionId,
    requested_by: requestedBy,
    requested_by_name: asOptionalString(raw.requested_by_name),
    reason,
    retake_due_at: retakeDueAt,
    status: raw.status,
    resolved_submission_id: asOptionalString(raw.resolved_submission_id),
    created_at: createdAt,
  };
}

export function parseAuditDetail(raw: unknown): AuditDetailDto | null {
  const summary = parseAuditSummary(raw);
  if (!summary || !isRecord(raw) || !Array.isArray(raw.rules)) {
    return null;
  }
  const rules: ChecklistRuleDto[] = [];
  for (const r of raw.rules) {
    const parsed = parseChecklistRule(r);
    if (!parsed) {
      return null;
    }
    rules.push(parsed);
  }
  rules.sort((a, b) => a.display_order - b.display_order);

  const retakes = Array.isArray(raw.retakes)
    ? raw.retakes
        .map(parseRetakeRequest)
        .filter((x): x is RetakeRequestDto => x !== null)
    : [];

  // Preserve approved outcomes for completed legacy reviews and Batch 3 baseline/closed audits.
  const canShowApprovedOutcomes =
    summary.status === "review_completed" ||
    summary.status === "correction_open" ||
    summary.status === "closed";
  const approvedOutcomes =
    canShowApprovedOutcomes && Array.isArray(raw.approved_outcomes)
      ? raw.approved_outcomes
          .map(parseHumanDecision)
          .filter((x): x is HumanDecisionDto => x !== null)
      : [];

  const latestSubmission = raw.latest_submission
    ? parseSubmissionReceipt(raw.latest_submission)
    : null;

  return {
    ...summary,
    rules,
    latest_submission: latestSubmission,
    retakes,
    approved_outcomes: approvedOutcomes,
    summary_note: canShowApprovedOutcomes
      ? asOptionalString(raw.summary_note)
      : null,
  };
}

export function parseDraftSubmission(raw: unknown): DraftSubmissionDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const auditId = asNonEmptyString(raw.audit_id);
  if (!auditId || !isRecord(raw.rule_evidence_map)) {
    return null;
  }

  const ruleEvidenceMap: Record<string, string[]> = {};
  for (const [ruleId, val] of Object.entries(raw.rule_evidence_map)) {
    if (typeof val === "string" && val.trim().length > 0) {
      ruleEvidenceMap[ruleId] = [val.trim()];
    } else if (Array.isArray(val)) {
      ruleEvidenceMap[ruleId] = val
        .map(asNonEmptyString)
        .filter((x): x is string => x !== null);
    }
  }

  const naRequests: DraftNaRequestDto[] = [];
  if (Array.isArray(raw.na_requests)) {
    for (const item of raw.na_requests) {
      if (isRecord(item)) {
        const rId = asNonEmptyString(item.rule_id);
        const reason = typeof item.reason === "string" ? item.reason : "";
        if (rId) {
          naRequests.push({
            rule_id: rId,
            reason,
            status: isOneOf(item.status, NA_REQUEST_STATUSES)
              ? item.status
              : undefined,
            decision_reason: asOptionalString(item.decision_reason),
          });
        }
      }
    }
  } else if (isRecord(raw.na_requests)) {
    for (const [rId, val] of Object.entries(raw.na_requests)) {
      if (typeof val === "string") {
        naRequests.push({ rule_id: rId, reason: val });
      } else if (isRecord(val) && typeof val.reason === "string") {
        naRequests.push({
          rule_id: rId,
          reason: val.reason,
          status: isOneOf(val.status, NA_REQUEST_STATUSES) ? val.status : undefined,
          decision_reason: asOptionalString(val.decision_reason),
        });
      }
    }
  }

  const evidenceItems = Array.isArray(raw.evidence_items)
    ? raw.evidence_items
        .map(parseUploadedEvidenceB2)
        .filter((x): x is UploadedEvidenceB2Dto => x !== null)
    : [];

  return {
    audit_id: auditId,
    submission_id: asOptionalString(raw.submission_id),
    submission_version: asPositiveInt(raw.submission_version),
    rule_evidence_map: ruleEvidenceMap,
    na_requests: naRequests,
    evidence_items: evidenceItems,
    updated_at: asOptionalString(raw.updated_at),
  };
}

export function parseAnalysisJob(raw: unknown): AnalysisJobDto | null {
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
  };
}

export function parseProposedFindingB2(
  raw: unknown,
): ProposedFindingB2Dto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const findingId = asNonEmptyString(raw.finding_id);
  const jobId = asNonEmptyString(raw.job_id);
  const auditId = asNonEmptyString(raw.audit_id);
  const ruleId = asNonEmptyString(raw.rule_id);
  const submissionId = asNonEmptyString(raw.submission_id);
  const submissionVersion = asPositiveInt(raw.submission_version);
  const observation = asNonEmptyString(raw.observation);
  if (
    !findingId ||
    !jobId ||
    !auditId ||
    !ruleId ||
    !submissionId ||
    submissionVersion === null ||
    !isOneOf(raw.processing_status, PROCESSING_STATUSES) ||
    !observation ||
    raw.advisory_only !== true ||
    !Array.isArray(raw.evidence_ids)
  ) {
    return null;
  }

  let proposedOutcome: ProposedOutcome | null = null;
  if (raw.processing_status === "completed") {
    if (!isOneOf(raw.proposed_outcome, PROPOSED_OUTCOMES)) {
      return null;
    }
    proposedOutcome = raw.proposed_outcome;
  } else if (raw.proposed_outcome !== null && raw.proposed_outcome !== undefined) {
    return null;
  }

  // Isolate malformed bounding regions so usable finding and evidence remain available.
  const boundingRegions = Array.isArray(raw.bounding_regions)
    ? raw.bounding_regions
        .map(parseBoundingRegion)
        .filter((r): r is BoundingRegionDto => r !== null)
    : [];

  const qualityWarnings = Array.isArray(raw.quality_warnings)
    ? raw.quality_warnings
        .map(parseQualityWarning)
        .filter((w): w is QualityWarningDto => w !== null)
    : [];

  return {
    finding_id: findingId,
    job_id: jobId,
    audit_id: auditId,
    rule_id: ruleId,
    submission_id: submissionId,
    submission_version: submissionVersion,
    evidence_ids: raw.evidence_ids
      .map(asNonEmptyString)
      .filter((x): x is string => x !== null),
    processing_status: raw.processing_status,
    proposed_outcome: proposedOutcome,
    observation,
    bounding_regions: boundingRegions,
    quality_warnings: qualityWarnings,
    advisory_only: true,
    model_name: asOptionalString(raw.model_name),
    prompt_version: asOptionalString(raw.prompt_version),
    completed_at: asOptionalString(raw.completed_at),
  };
}

export function parseAuditorReviewWorkspace(
  raw: unknown,
): AuditorReviewWorkspaceDto | null {
  if (!isRecord(raw)) {
    return null;
  }
  const audit = parseAuditDetail(raw.audit);
  if (!audit || !Array.isArray(raw.rules)) {
    return null;
  }

  const submissions: AuditorSubmissionVersionDto[] = Array.isArray(
    raw.submissions,
  )
    ? raw.submissions
        .map((sub): AuditorSubmissionVersionDto | null => {
          if (!isRecord(sub)) {
            return null;
          }
          const subId = asNonEmptyString(sub.submission_id);
          const subVer = asPositiveInt(sub.submission_version);
          const submittedAt = asNonEmptyString(sub.submitted_at);
          if (
            !subId ||
            subVer === null ||
            !submittedAt ||
            (sub.submission_type !== "initial" && sub.submission_type !== "retake")
          ) {
            return null;
          }
          const items = Array.isArray(sub.evidence_items)
            ? sub.evidence_items
                .map(parseUploadedEvidenceB2)
                .filter((x): x is UploadedEvidenceB2Dto => x !== null)
            : [];
          return {
            submission_id: subId,
            submission_version: subVer,
            submission_type: sub.submission_type,
            submitted_at: submittedAt,
            evidence_items: items,
          };
        })
        .filter((s): s is AuditorSubmissionVersionDto => s !== null)
    : [];

  const rules: AuditorReviewRuleDto[] = [];
  for (const entry of raw.rules) {
    if (!isRecord(entry)) {
      return null;
    }
    const parsedRule = parseChecklistRule(entry.rule ?? entry);
    if (!parsedRule) {
      return null;
    }
    const currentEvidence = Array.isArray(entry.current_evidence)
      ? entry.current_evidence
          .map(parseUploadedEvidenceB2)
          .filter((x): x is UploadedEvidenceB2Dto => x !== null)
      : [];
    const historicalEvidence = Array.isArray(entry.historical_evidence)
      ? entry.historical_evidence
          .map(parseUploadedEvidenceB2)
          .filter((x): x is UploadedEvidenceB2Dto => x !== null)
      : [];

    let naRequest: DraftNaRequestDto | null = null;
    if (isRecord(entry.na_request)) {
      const rId = asNonEmptyString(entry.na_request.rule_id) ?? parsedRule.rule_id;
      const reason =
        typeof entry.na_request.reason === "string"
          ? entry.na_request.reason
          : "";
      naRequest = {
        rule_id: rId,
        reason,
        status: isOneOf(entry.na_request.status, NA_REQUEST_STATUSES)
          ? entry.na_request.status
          : undefined,
        decision_reason: asOptionalString(entry.na_request.decision_reason),
      };
    }

    const analysisJob = entry.analysis_job
      ? parseAnalysisJob(entry.analysis_job)
      : null;
    const finding = entry.finding ? parseProposedFindingB2(entry.finding) : null;
    const currentDecision = entry.current_decision
      ? parseHumanDecision(entry.current_decision)
      : null;
    const decisionHistory = Array.isArray(entry.decision_history)
      ? entry.decision_history
          .map(parseHumanDecision)
          .filter((x): x is HumanDecisionDto => x !== null)
      : [];
    const retakes = Array.isArray(entry.retakes)
      ? entry.retakes
          .map(parseRetakeRequest)
          .filter((x): x is RetakeRequestDto => x !== null)
      : [];

    rules.push({
      rule: parsedRule,
      current_submission_id: asOptionalString(entry.current_submission_id),
      current_submission_version: asPositiveInt(entry.current_submission_version),
      current_evidence: currentEvidence,
      historical_evidence: historicalEvidence,
      na_request: naRequest,
      analysis_job: analysisJob,
      finding,
      current_decision: currentDecision,
      decision_history: decisionHistory,
      retakes,
    });
  }

  return {
    audit,
    submissions,
    rules,
    can_complete_review:
      typeof raw.can_complete_review === "boolean"
        ? raw.can_complete_review
        : false,
    incomplete_reasons: Array.isArray(raw.incomplete_reasons)
      ? raw.incomplete_reasons
          .map(asNonEmptyString)
          .filter((x): x is string => x !== null)
      : [],
  };
}

export function parsePaginatedResponse<T>(
  raw: unknown,
  itemParser: (item: unknown) => T | null,
): PaginatedResponse<T> | null {
  if (!isRecord(raw) || !Array.isArray(raw.items)) {
    return null;
  }
  const total = asNonNegInt(raw.total);
  const page = asPositiveInt(raw.page);
  const pageSize = asPositiveInt(raw.page_size);
  const totalPages = asNonNegInt(raw.total_pages);
  if (
    total === null ||
    page === null ||
    pageSize === null ||
    totalPages === null
  ) {
    return null;
  }

  const items: T[] = [];
  for (const item of raw.items) {
    const parsed = itemParser(item);
    if (!parsed) {
      return null;
    }
    items.push(parsed);
  }

  return {
    items,
    total,
    page,
    page_size: pageSize,
    total_pages: totalPages,
  };
}
