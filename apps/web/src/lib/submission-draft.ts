import type {
  AuditEventDto,
  AuditStatus,
  ChecklistRuleDto,
  DraftNaRequestDto,
  FinalOutcome,
  HumanDecisionDto,
} from "./contracts-b2";
import { MAX_SUBMISSION_IMAGES } from "./evidence-validation";

export function countUniqueSubmissionImages(params: {
  ruleEvidenceMap: Record<string, string[]>;
  pendingNewCount: number;
}): number {
  const uniqueIds = new Set<string>();
  for (const ids of Object.values(params.ruleEvidenceMap)) {
    for (const id of ids) {
      if (id.trim()) {
        uniqueIds.add(id.trim());
      }
    }
  }
  return uniqueIds.size + Math.max(0, params.pendingNewCount);
}

export function canAddOrReplaceImage(params: {
  ruleEvidenceMap: Record<string, string[]>;
  pendingNewCount: number;
  replacingEvidenceId: string | null;
}): { allowed: true } | { allowed: false; reason: string } {
  const total = countUniqueSubmissionImages({
    ruleEvidenceMap: params.ruleEvidenceMap,
    pendingNewCount: params.pendingNewCount,
  });

  if (params.replacingEvidenceId) {
    if (total > MAX_SUBMISSION_IMAGES) {
      return {
        allowed: false,
        reason: `Maximum of ${MAX_SUBMISSION_IMAGES} images per submission exceeded.`,
      };
    }
    return { allowed: true };
  }

  if (total + 1 > MAX_SUBMISSION_IMAGES) {
    return {
      allowed: false,
      reason: `This submission already uses ${total} of ${MAX_SUBMISSION_IMAGES} maximum images. Remove or replace an existing image before adding another.`,
    };
  }

  return { allowed: true };
}

export function applyReplacementFailureOrCancel(
  ruleEvidenceMap: Record<string, string[]>,
  ruleId: string,
  previousEvidenceId: string,
): Record<string, string[]> {
  // Prior valid evidence ID remains untouched on replacement failure or cancellation.
  void ruleId;
  void previousEvidenceId;
  return ruleEvidenceMap;
}

export function applyReplacementSuccess(
  ruleEvidenceMap: Record<string, string[]>,
  ruleId: string,
  previousEvidenceId: string,
  newEvidenceId: string,
): Record<string, string[]> {
  const current = ruleEvidenceMap[ruleId] ?? [];
  const next = current.includes(previousEvidenceId)
    ? current.map((id) => (id === previousEvidenceId ? newEvidenceId : id))
    : [...current, newEvidenceId];
  return {
    ...ruleEvidenceMap,
    [ruleId]: next,
  };
}

export function isAuditEditableByDealer(status: AuditStatus | string): boolean {
  return (
    status === "assigned" ||
    status === "in_progress" ||
    status === "retake_requested"
  );
}

export function isRuleEditableInAudit(
  status: AuditStatus | string,
  ruleId: string,
  openRetakeRuleIds: readonly string[],
): boolean {
  if (!isAuditEditableByDealer(status)) {
    return false;
  }
  if (status === "retake_requested") {
    return openRetakeRuleIds.includes(ruleId);
  }
  return true;
}

export interface PreflightIssue {
  ruleId: string;
  title: string;
  message: string;
}

export interface SubmissionPreflightResult {
  ready: boolean;
  readyRulesCount: number;
  totalRequiredRulesCount: number;
  totalImagesCount: number;
  blockedByPendingWork: boolean;
  issues: PreflightIssue[];
}

export function evaluateSubmissionPreflight(params: {
  auditStatus: AuditStatus | string;
  rules: readonly ChecklistRuleDto[];
  ruleEvidenceMap: Record<string, string[]>;
  naRequests: readonly DraftNaRequestDto[];
  openRetakeRuleIds: readonly string[];
  pendingUploadsCount: number;
  isSavingDraft: boolean;
}): SubmissionPreflightResult {
  const {
    auditStatus,
    rules,
    ruleEvidenceMap,
    naRequests,
    openRetakeRuleIds,
    pendingUploadsCount,
    isSavingDraft,
  } = params;

  const targetRules =
    auditStatus === "retake_requested"
      ? rules.filter((r) => openRetakeRuleIds.includes(r.rule_id))
      : rules;

  const issues: PreflightIssue[] = [];
  let readyRulesCount = 0;

  for (const rule of targetRules) {
    const evIds = (ruleEvidenceMap[rule.rule_id] ?? []).filter((id) =>
      Boolean(id.trim()),
    );
    const naReq = naRequests.find((n) => n.rule_id === rule.rule_id);

    if (naReq) {
      if (!rule.na_eligible) {
        issues.push({
          ruleId: rule.rule_id,
          title: rule.title,
          message: "This rule is not eligible for an N/A request.",
        });
        continue;
      }
      if (evIds.length > 0) {
        issues.push({
          ruleId: rule.rule_id,
          title: rule.title,
          message:
            "Conflicting evidence and N/A request on the same rule. Remove either the photo or the N/A request.",
        });
        continue;
      }
      if (!naReq.reason.trim()) {
        issues.push({
          ruleId: rule.rule_id,
          title: rule.title,
          message: "Provide a non-empty explanation for the N/A request.",
        });
        continue;
      }
      readyRulesCount += 1;
      continue;
    }

    if (evIds.length === 0) {
      issues.push({
        ruleId: rule.rule_id,
        title: rule.title,
        message: rule.na_eligible
          ? "Upload at least one photograph or submit an eligible N/A explanation."
          : "Upload at least one required photograph for this rule.",
      });
      continue;
    }

    readyRulesCount += 1;
  }

  const totalImagesCount = countUniqueSubmissionImages({
    ruleEvidenceMap,
    pendingNewCount: pendingUploadsCount,
  });

  if (totalImagesCount > MAX_SUBMISSION_IMAGES) {
    issues.push({
      ruleId: "_submission",
      title: "Submission image limit",
      message: `Total images (${totalImagesCount}) exceed the ${MAX_SUBMISSION_IMAGES}-image submission limit.`,
    });
  }

  const blockedByPendingWork = pendingUploadsCount > 0 || isSavingDraft;
  const ready =
    isAuditEditableByDealer(auditStatus) &&
    !blockedByPendingWork &&
    issues.length === 0 &&
    targetRules.length > 0;

  return {
    ready,
    readyRulesCount,
    totalRequiredRulesCount: targetRules.length,
    totalImagesCount,
    blockedByPendingWork,
    issues,
  };
}

export interface DealerApprovedOutcome {
  rule_id: string;
  final_outcome: FinalOutcome | null;
  reason: string | null;
  decided_at: string;
}

/**
 * Explicit allowlist of human-approved outcomes visible to dealers strictly after review_completed.
 * Never exposes advisory AI proposals, finding IDs, bounding regions, or internal notes.
 */
export function toDealerApprovedResultAllowlist(
  auditStatus: AuditStatus | string,
  decisions: readonly HumanDecisionDto[],
): DealerApprovedOutcome[] {
  if (auditStatus !== "review_completed") {
    return [];
  }
  return decisions
    .filter((d) => d.is_current && d.final_outcome !== null)
    .map((d) => ({
      rule_id: d.rule_id,
      final_outcome: d.final_outcome,
      reason: d.reason,
      decided_at: d.decided_at,
    }));
}

const DEALER_VISIBLE_EVENT_TYPES = new Set([
  "audit_assigned",
  "deadline_revised",
  "draft_saved",
  "submission_created",
  "retake_requested",
  "retake_submitted",
  "review_completed",
]);

export function filterDealerVisibleEvents(
  events: readonly AuditEventDto[],
): Array<{
  event_id: string;
  event_type: string;
  summary: string;
  created_at: string;
}> {
  return events
    .filter((e) => DEALER_VISIBLE_EVENT_TYPES.has(e.event_type))
    .map((e) => ({
      event_id: e.event_id,
      event_type: e.event_type,
      summary: e.summary ?? e.event_type.replace(/_/g, " "),
      created_at: e.created_at,
    }));
}
