export const BATCH_1_AUDIT_ID = "aud_2026_12_voltra_s17" as const;
export const BATCH_1_OUTLET_ID = "outlet_voltra_s17" as const;
export const BATCH_1_OUTLET_NAME = "Voltra Electronics - Sector 17 Flagship" as const;
export const BATCH_1_RULE_ID = "rule_counter_unobstructed" as const;
export const BATCH_1_DEV_DEALER_USER_ID = "usr_dealer_s17" as const;
export const BATCH_1_DEV_AUDITOR_USER_ID = "usr_auditor_01" as const;
export const BATCH_1_REQUIRED_PHOTO_INSTRUCTION =
  "Photograph the full checkout counter and customer approach in one frame." as const;

export const ALLOWED_EVIDENCE_MIME_TYPES = [
  "image/jpeg",
  "image/png",
  "image/webp",
] as const;

export const ALLOWED_EVIDENCE_EXTENSIONS = [
  ".jpg",
  ".jpeg",
  ".png",
  ".webp",
] as const;

export type AllowedMediaType = (typeof ALLOWED_EVIDENCE_MIME_TYPES)[number];

export const PROCESSING_STATUSES = [
  "pending",
  "processing",
  "completed",
  "provider_unavailable",
  "failed",
] as const;

export type ProcessingStatus = (typeof PROCESSING_STATUSES)[number];

export const PROPOSED_OUTCOMES = [
  "pass",
  "fail",
  "insufficient_evidence",
  "needs_review",
] as const;

export type ProposedOutcome = (typeof PROPOSED_OUTCOMES)[number];

export interface AuditCompany {
  company_id: string;
  name: string;
}

export interface AuditOutlet {
  outlet_id: string;
  name: string;
  city?: string | null;
}

export interface AuditChecklist {
  checklist_id: string;
  version: string;
}

export interface AssignedAuditor {
  user_id: string;
  display_name: string;
}

export interface AuditRule {
  rule_id: string;
  title: string;
  criterion: string;
  required_view: string;
  evidence_required: boolean;
  latest_evidence_id: string | null;
}

export interface AssignedAudit {
  audit_id: string;
  company: AuditCompany;
  outlet: AuditOutlet;
  checklist: AuditChecklist;
  assigned_auditor: AssignedAuditor;
  status: string;
  due_at: string;
  rules: AuditRule[];
}

export interface UploadedEvidence {
  evidence_id: string;
  audit_id: string;
  rule_id: string;
  uploaded_by: string;
  media_type: AllowedMediaType;
  byte_size: number;
  private_url: string;
  processing_status: ProcessingStatus;
  uploaded_at: string;
}

export interface ProposedFinding {
  finding_id: string;
  audit_id: string;
  rule_id: string;
  evidence_id: string;
  processing_status: ProcessingStatus;
  proposed_outcome: ProposedOutcome | null;
  observation: string;
  advisory_only: true;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export function isAllowedMediaType(value: unknown): value is AllowedMediaType {
  return (
    typeof value === "string" &&
    (ALLOWED_EVIDENCE_MIME_TYPES as readonly string[]).includes(value)
  );
}

export function isProcessingStatus(value: unknown): value is ProcessingStatus {
  return (
    typeof value === "string" &&
    (PROCESSING_STATUSES as readonly string[]).includes(value)
  );
}

export function isProposedOutcome(value: unknown): value is ProposedOutcome {
  return (
    typeof value === "string" &&
    (PROPOSED_OUTCOMES as readonly string[]).includes(value)
  );
}

function parseAuditRule(raw: unknown): AuditRule | null {
  if (!isRecord(raw)) {
    return null;
  }
  if (
    !isNonEmptyString(raw.rule_id) ||
    !isNonEmptyString(raw.title) ||
    !isNonEmptyString(raw.criterion) ||
    !isNonEmptyString(raw.required_view) ||
    typeof raw.evidence_required !== "boolean"
  ) {
    return null;
  }

  let latestEvidenceId: string | null = null;
  if (raw.latest_evidence_id === null) {
    latestEvidenceId = null;
  } else if (isNonEmptyString(raw.latest_evidence_id)) {
    latestEvidenceId = raw.latest_evidence_id;
  } else {
    return null;
  }

  return {
    rule_id: raw.rule_id,
    title: raw.title,
    criterion: raw.criterion,
    required_view: raw.required_view,
    evidence_required: raw.evidence_required,
    latest_evidence_id: latestEvidenceId,
  };
}

export function parseAssignedAudit(raw: unknown): AssignedAudit | null {
  if (!isRecord(raw)) {
    return null;
  }
  if (
    !isNonEmptyString(raw.audit_id) ||
    !isNonEmptyString(raw.status) ||
    !isNonEmptyString(raw.due_at) ||
    !isRecord(raw.company) ||
    !isNonEmptyString(raw.company.company_id) ||
    !isNonEmptyString(raw.company.name) ||
    !isRecord(raw.outlet) ||
    !isNonEmptyString(raw.outlet.outlet_id) ||
    !isNonEmptyString(raw.outlet.name) ||
    !isRecord(raw.checklist) ||
    !isNonEmptyString(raw.checklist.checklist_id) ||
    !isNonEmptyString(raw.checklist.version) ||
    !isRecord(raw.assigned_auditor) ||
    !isNonEmptyString(raw.assigned_auditor.user_id) ||
    !isNonEmptyString(raw.assigned_auditor.display_name) ||
    !Array.isArray(raw.rules)
  ) {
    return null;
  }

  const parsedRules: AuditRule[] = [];
  for (const item of raw.rules) {
    const parsed = parseAuditRule(item);
    if (!parsed) {
      return null;
    }
    parsedRules.push(parsed);
  }

  const cityValue = raw.outlet.city;
  if (
    cityValue !== undefined &&
    cityValue !== null &&
    typeof cityValue !== "string"
  ) {
    return null;
  }

  return {
    audit_id: raw.audit_id,
    company: {
      company_id: raw.company.company_id,
      name: raw.company.name,
    },
    outlet: {
      outlet_id: raw.outlet.outlet_id,
      name: raw.outlet.name,
      city: cityValue ?? null,
    },
    checklist: {
      checklist_id: raw.checklist.checklist_id,
      version: raw.checklist.version,
    },
    assigned_auditor: {
      user_id: raw.assigned_auditor.user_id,
      display_name: raw.assigned_auditor.display_name,
    },
    status: raw.status,
    due_at: raw.due_at,
    rules: parsedRules,
  };
}

export function parseUploadedEvidence(raw: unknown): UploadedEvidence | null {
  if (!isRecord(raw)) {
    return null;
  }
  if (
    !isNonEmptyString(raw.evidence_id) ||
    !isNonEmptyString(raw.audit_id) ||
    !isNonEmptyString(raw.rule_id) ||
    !isNonEmptyString(raw.uploaded_by) ||
    !isAllowedMediaType(raw.media_type) ||
    typeof raw.byte_size !== "number" ||
    !Number.isFinite(raw.byte_size) ||
    raw.byte_size <= 0 ||
    !isNonEmptyString(raw.private_url) ||
    !isProcessingStatus(raw.processing_status) ||
    !isNonEmptyString(raw.uploaded_at)
  ) {
    return null;
  }

  return {
    evidence_id: raw.evidence_id,
    audit_id: raw.audit_id,
    rule_id: raw.rule_id,
    uploaded_by: raw.uploaded_by,
    media_type: raw.media_type,
    byte_size: raw.byte_size,
    private_url: raw.private_url,
    processing_status: raw.processing_status,
    uploaded_at: raw.uploaded_at,
  };
}

export function parseProposedFinding(raw: unknown): ProposedFinding | null {
  if (!isRecord(raw)) {
    return null;
  }
  if (
    !isNonEmptyString(raw.finding_id) ||
    !isNonEmptyString(raw.audit_id) ||
    !isNonEmptyString(raw.rule_id) ||
    !isNonEmptyString(raw.evidence_id) ||
    !isProcessingStatus(raw.processing_status) ||
    !isNonEmptyString(raw.observation) ||
    raw.advisory_only !== true
  ) {
    return null;
  }

  // Enforce the exact invariant from backend/src/auditra/vision/contracts.py:
  // proposed_outcome is required when completed and must be null otherwise.
  if (raw.processing_status === "completed") {
    if (!isProposedOutcome(raw.proposed_outcome)) {
      return null;
    }
    return {
      finding_id: raw.finding_id,
      audit_id: raw.audit_id,
      rule_id: raw.rule_id,
      evidence_id: raw.evidence_id,
      processing_status: raw.processing_status,
      proposed_outcome: raw.proposed_outcome,
      observation: raw.observation,
      advisory_only: true,
    };
  }

  if (raw.proposed_outcome !== null) {
    return null;
  }

  return {
    finding_id: raw.finding_id,
    audit_id: raw.audit_id,
    rule_id: raw.rule_id,
    evidence_id: raw.evidence_id,
    processing_status: raw.processing_status,
    proposed_outcome: null,
    observation: raw.observation,
    advisory_only: true,
  };
}

export type AuditScopeValidation =
  | { ok: true; rule: AuditRule }
  | { ok: false; reason: string };

export function validateBatch1AuditScope(
  audit: AssignedAudit,
  expectedAuditId: string = BATCH_1_AUDIT_ID,
  expectedOutletId: string = BATCH_1_OUTLET_ID,
  expectedRuleId: string = BATCH_1_RULE_ID,
): AuditScopeValidation {
  if (audit.audit_id !== expectedAuditId) {
    return {
      ok: false,
      reason: `Expected audit ${expectedAuditId}, but backend returned ${audit.audit_id}.`,
    };
  }

  if (audit.outlet.outlet_id !== expectedOutletId) {
    return {
      ok: false,
      reason: `Expected outlet ${expectedOutletId}, but backend returned ${audit.outlet.outlet_id}.`,
    };
  }

  const targetRule = audit.rules.find((rule) => rule.rule_id === expectedRuleId);
  if (!targetRule) {
    return {
      ok: false,
      reason: `Required Batch 1 rule ${expectedRuleId} was not found in the audit checklist.`,
    };
  }

  return {
    ok: true,
    rule: targetRule,
  };
}

export function doesFindingMatchContext(
  finding: ProposedFinding,
  context: {
    auditId: string;
    ruleId: string;
    evidenceId: string;
  },
): boolean {
  return (
    finding.audit_id === context.auditId &&
    finding.rule_id === context.ruleId &&
    finding.evidence_id === context.evidenceId
  );
}
