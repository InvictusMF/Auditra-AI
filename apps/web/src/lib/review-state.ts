import {
  doesFindingMatchContext,
  type AssignedAudit,
  type AuditRule,
  type ProposedFinding,
} from "./audit-types";
import type { ApiResult } from "./api";

export type EvidenceImageState =
  | { status: "idle" }
  | { status: "loading"; evidenceId: string }
  | {
      status: "loaded";
      evidenceId: string;
      objectUrl: string;
      contentType: string;
    }
  | { status: "error"; evidenceId: string; message: string; detail: string | null };

export type FindingViewState =
  | { status: "idle" }
  | { status: "loading"; evidenceId: string }
  | { status: "ready"; evidenceId: string; finding: ProposedFinding }
  | { status: "not_yet_available"; evidenceId: string; message: string }
  | {
      status: "evidence_mismatch";
      expectedEvidenceId: string;
      receivedEvidenceId: string;
      message: string;
    }
  | { status: "error"; evidenceId: string; message: string; detail: string | null };

export interface AuditReviewState {
  phase: "initial_loading" | "audit_error" | "no_evidence" | "reviewing";
  activeGeneration: number;
  isRechecking: boolean;
  audit: AssignedAudit | null;
  rule: AuditRule | null;
  auditError: { message: string; detail: string | null } | null;
  evidenceId: string | null;
  image: EvidenceImageState;
  finding: FindingViewState;
  lastCheckedAt: string | null;
}

export function createInitialAuditReviewState(): AuditReviewState {
  return {
    phase: "initial_loading",
    activeGeneration: 0,
    isRechecking: false,
    audit: null,
    rule: null,
    auditError: null,
    evidenceId: null,
    image: { status: "idle" },
    finding: { status: "idle" },
    lastCheckedAt: null,
  };
}

export function beginReviewCheck(
  prev: AuditReviewState,
  nextGeneration: number,
): AuditReviewState {
  return {
    ...prev,
    phase: prev.audit ? prev.phase : "initial_loading",
    activeGeneration: nextGeneration,
    isRechecking: true,
    auditError: null,
  };
}

export function applyAuditFailure(
  prev: AuditReviewState,
  requestGeneration: number,
  error: { message: string; detail: string | null },
): AuditReviewState {
  if (requestGeneration !== prev.activeGeneration) {
    return prev;
  }
  return {
    ...prev,
    phase: prev.audit ? prev.phase : "audit_error",
    isRechecking: false,
    auditError: error,
  };
}

export function applyAuthoritativeAudit(
  prev: AuditReviewState,
  params: {
    requestGeneration: number;
    audit: AssignedAudit;
    rule: AuditRule;
    checkedAt: string;
  },
): {
  nextState: AuditReviewState;
  shouldFetchEvidence: boolean;
  revokedObjectUrl: string | null;
} {
  if (params.requestGeneration !== prev.activeGeneration) {
    return {
      nextState: prev,
      shouldFetchEvidence: false,
      revokedObjectUrl: null,
    };
  }

  const nextEvidenceId = params.rule.latest_evidence_id;
  const currentObjectUrl =
    prev.image.status === "loaded" ? prev.image.objectUrl : null;

  if (!nextEvidenceId) {
    return {
      nextState: {
        ...prev,
        phase: "no_evidence",
        isRechecking: false,
        audit: params.audit,
        rule: params.rule,
        auditError: null,
        evidenceId: null,
        image: { status: "idle" },
        finding: { status: "idle" },
        lastCheckedAt: params.checkedAt,
      },
      shouldFetchEvidence: false,
      revokedObjectUrl: currentObjectUrl,
    };
  }

  const evidenceChanged = prev.evidenceId !== nextEvidenceId;

  return {
    nextState: {
      ...prev,
      phase: "reviewing",
      audit: params.audit,
      rule: params.rule,
      auditError: null,
      evidenceId: nextEvidenceId,
      // When a new authoritative evidence ID is detected, immediately clear incompatible image & finding.
      image:
        evidenceChanged || prev.image.status !== "loaded"
          ? { status: "loading", evidenceId: nextEvidenceId }
          : prev.image,
      finding: evidenceChanged
        ? { status: "loading", evidenceId: nextEvidenceId }
        : prev.finding.status === "ready"
          ? prev.finding
          : { status: "loading", evidenceId: nextEvidenceId },
      lastCheckedAt: params.checkedAt,
    },
    shouldFetchEvidence: true,
    revokedObjectUrl: evidenceChanged ? currentObjectUrl : null,
  };
}

export function isResponseFreshForEvidence(
  state: AuditReviewState,
  requestGeneration: number,
  expectedEvidenceId: string,
): boolean {
  return (
    requestGeneration === state.activeGeneration &&
    state.evidenceId === expectedEvidenceId
  );
}

export function applyEvidenceImageOutcome(
  prev: AuditReviewState,
  params: {
    requestGeneration: number;
    expectedEvidenceId: string;
    result: ApiResult<{ objectUrl: string; contentType: string }>;
  },
): {
  nextState: AuditReviewState;
  discardedObjectUrl: string | null;
  replacedObjectUrl: string | null;
} {
  const newUrl =
    params.result.kind === "ok" ? params.result.payload.objectUrl : null;

  if (
    !isResponseFreshForEvidence(
      prev,
      params.requestGeneration,
      params.expectedEvidenceId,
    )
  ) {
    return {
      nextState: prev,
      discardedObjectUrl: newUrl,
      replacedObjectUrl: null,
    };
  }

  if (params.result.kind === "network_error" && params.result.aborted) {
    return {
      nextState: prev,
      discardedObjectUrl: newUrl,
      replacedObjectUrl: null,
    };
  }

  const previousUrl =
    prev.image.status === "loaded" ? prev.image.objectUrl : null;

  if (params.result.kind === "ok") {
    return {
      nextState: {
        ...prev,
        image: {
          status: "loaded",
          evidenceId: params.expectedEvidenceId,
          objectUrl: params.result.payload.objectUrl,
          contentType: params.result.payload.contentType,
        },
      },
      discardedObjectUrl: null,
      replacedObjectUrl:
        previousUrl && previousUrl !== params.result.payload.objectUrl
          ? previousUrl
          : null,
    };
  }

  return {
    nextState: {
      ...prev,
      image: {
        status: "error",
        evidenceId: params.expectedEvidenceId,
        message: params.result.message,
        detail:
          params.result.kind === "http_error" ? params.result.detail : null,
      },
    },
    discardedObjectUrl: null,
    replacedObjectUrl: previousUrl,
  };
}

export function applyFindingOutcome(
  prev: AuditReviewState,
  params: {
    requestGeneration: number;
    auditId: string;
    ruleId: string;
    expectedEvidenceId: string;
    result: ApiResult<ProposedFinding>;
  },
): AuditReviewState {
  if (
    !isResponseFreshForEvidence(
      prev,
      params.requestGeneration,
      params.expectedEvidenceId,
    )
  ) {
    return prev;
  }

  if (params.result.kind === "network_error" && params.result.aborted) {
    return prev;
  }

  if (params.result.kind === "ok") {
    const finding = params.result.payload;
    if (
      !doesFindingMatchContext(finding, {
        auditId: params.auditId,
        ruleId: params.ruleId,
        evidenceId: params.expectedEvidenceId,
      })
    ) {
      return {
        ...prev,
        isRechecking: false,
        finding: {
          status: "evidence_mismatch",
          expectedEvidenceId: params.expectedEvidenceId,
          receivedEvidenceId: finding.evidence_id,
          message:
            "The finding returned by the backend references a different evidence photograph than the latest submission. Recheck shortly for updated analysis.",
        },
      };
    }

    return {
      ...prev,
      isRechecking: false,
      finding: {
        status: "ready",
        evidenceId: params.expectedEvidenceId,
        finding,
      },
    };
  }

  if (params.result.kind === "http_error" && params.result.httpStatus === 404) {
    return {
      ...prev,
      isRechecking: false,
      finding: {
        status: "not_yet_available",
        evidenceId: params.expectedEvidenceId,
        message:
          "Analysis has not been initialized for this evidence photograph yet. Click Recheck analysis in a moment.",
      },
    };
  }

  return {
    ...prev,
    isRechecking: false,
    finding: {
      status: "error",
      evidenceId: params.expectedEvidenceId,
      message: params.result.message,
      detail: params.result.kind === "http_error" ? params.result.detail : null,
    },
  };
}
