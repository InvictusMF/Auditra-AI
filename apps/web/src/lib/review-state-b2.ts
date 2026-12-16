import type {
  AuditStatus,
  FinalOutcome,
  ProposedFindingB2Dto,
} from "./contracts-b2";

export interface FindingContextB2 {
  auditId: string;
  ruleId: string;
  submissionId: string | null;
  submissionVersion: number | null;
  jobId: string | null;
  evidenceIds: readonly string[];
}

export function doesFindingB2MatchContext(
  finding: ProposedFindingB2Dto,
  context: FindingContextB2,
): boolean {
  if (
    finding.audit_id !== context.auditId ||
    finding.rule_id !== context.ruleId
  ) {
    return false;
  }
  if (
    context.submissionId !== null &&
    finding.submission_id !== context.submissionId
  ) {
    return false;
  }
  if (
    context.submissionVersion !== null &&
    finding.submission_version !== context.submissionVersion
  ) {
    return false;
  }
  if (context.jobId !== null && finding.job_id !== context.jobId) {
    return false;
  }
  if (context.evidenceIds.length > 0 && finding.evidence_ids.length > 0) {
    const allowedSet = new Set(context.evidenceIds);
    for (const id of finding.evidence_ids) {
      if (!allowedSet.has(id)) {
        return false;
      }
    }
  }
  return true;
}

export function canAuditorMutateAudit(status: AuditStatus | string): boolean {
  return (
    status === "submitted" ||
    status === "in_review" ||
    status === "resubmitted"
  );
}

export interface AllowedDecisionModes {
  canMutate: boolean;
  canConfirmAi: boolean;
  confirmOutcome: "pass" | "fail" | null;
  canOverrideAi: boolean;
  overrideTargetOutcome: "pass" | "fail" | null;
  canManualDecision: boolean;
  canAcceptNa: boolean;
  canRejectNa: boolean;
  canRequestRetake: boolean;
}

export function getAllowedDecisionModes(params: {
  auditStatus: AuditStatus | string;
  finding: ProposedFindingB2Dto | null;
  hasCurrentEvidence: boolean;
  hasPendingNa: boolean;
  hasRejectedNa?: boolean;
}): AllowedDecisionModes {
  const canMutate = canAuditorMutateAudit(params.auditStatus);
  const f = params.finding;
  const hasCompletedPassFail =
    f !== null &&
    f.processing_status === "completed" &&
    (f.proposed_outcome === "pass" || f.proposed_outcome === "fail");

  if (!canMutate) {
    return {
      canMutate: false,
      canConfirmAi: false,
      confirmOutcome: null,
      canOverrideAi: false,
      overrideTargetOutcome: null,
      canManualDecision: false,
      canAcceptNa: false,
      canRejectNa: false,
      canRequestRetake: false,
    };
  }

  const confirmOutcome =
    hasCompletedPassFail && f && (f.proposed_outcome === "pass" || f.proposed_outcome === "fail")
      ? f.proposed_outcome
      : null;

  const overrideTargetOutcome =
    confirmOutcome === "pass"
      ? "fail"
      : confirmOutcome === "fail"
        ? "pass"
        : null;

  return {
    canMutate: true,
    canConfirmAi: hasCompletedPassFail && params.hasCurrentEvidence,
    confirmOutcome,
    canOverrideAi: hasCompletedPassFail && params.hasCurrentEvidence,
    overrideTargetOutcome,
    canManualDecision: !hasCompletedPassFail && params.hasCurrentEvidence,
    canAcceptNa: params.hasPendingNa,
    canRejectNa: params.hasPendingNa,
    canRequestRetake:
      params.hasCurrentEvidence ||
      params.hasPendingNa ||
      Boolean(params.hasRejectedNa),
  };
}

export function canCompleteAuditReview(
  rules: readonly {
    ruleId: string;
    ruleTitle?: string;
    finalOutcome: FinalOutcome | null;
    hasOpenRetake: boolean;
  }[],
): { allowed: boolean; reasons: string[] } {
  if (rules.length === 0) {
    return { allowed: false, reasons: ["No rules found in audit."] };
  }
  const reasons: string[] = [];
  for (const r of rules) {
    const label = r.ruleTitle ?? r.ruleId;
    if (r.hasOpenRetake) {
      reasons.push(`${label} still has an open retake request.`);
    } else if (r.finalOutcome === null) {
      reasons.push(`${label} does not have a final human decision yet.`);
    }
  }
  return {
    allowed: reasons.length === 0,
    reasons,
  };
}

export function isTerminalFindingStatus(status: string | null | undefined): boolean {
  return (
    status === "completed" ||
    status === "failed" ||
    status === "provider_unavailable" ||
    status === "invalid_evidence"
  );
}

export function shouldContinueFindingPoll(params: {
  hasActiveRule: boolean;
  accessRevoked: boolean;
  effectiveStatus: string | null;
  pollTick: number;
  maxPollCycles: number;
}): boolean {
  if (!params.hasActiveRule || params.accessRevoked) {
    return false;
  }
  if (params.pollTick >= params.maxPollCycles) {
    return false;
  }
  return (
    params.effectiveStatus === "pending" ||
    params.effectiveStatus === "processing"
  );
}
