"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BATCH_1_AUDIT_ID,
  BATCH_1_DEV_AUDITOR_USER_ID,
  BATCH_1_OUTLET_ID,
  BATCH_1_RULE_ID,
  validateBatch1AuditScope,
} from "@/lib/audit-types";
import { getAudit, getEvidenceFile, getFinding } from "@/lib/api";
import {
  applyAuditFailure,
  applyAuthoritativeAudit,
  applyEvidenceImageOutcome,
  applyFindingOutcome,
  beginReviewCheck,
  createInitialAuditReviewState,
  type AuditReviewState,
} from "@/lib/review-state";

function formatTimestamp(): string {
  return new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function useAuditReview(
  auditId: string = BATCH_1_AUDIT_ID,
  outletId: string = BATCH_1_OUTLET_ID,
  ruleId: string = BATCH_1_RULE_ID,
) {
  const [state, setState] = useState<AuditReviewState>(() =>
    createInitialAuditReviewState(),
  );

  const generationRef = useRef(0);
  const activeAbortRef = useRef<AbortController | null>(null);
  const activeObjectUrlRef = useRef<string | null>(null);
  const currentEvidenceIdRef = useRef<string | null>(null);
  const lastRecheckMsRef = useRef<number>(0);
  const isMountedRef = useRef(true);

  const revokeActiveObjectUrl = useCallback(() => {
    if (activeObjectUrlRef.current) {
      URL.revokeObjectURL(activeObjectUrlRef.current);
      activeObjectUrlRef.current = null;
    }
  }, []);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      activeAbortRef.current?.abort();
      activeAbortRef.current = null;
      revokeActiveObjectUrl();
    };
  }, [revokeActiveObjectUrl]);

  const loadReview = useCallback(async () => {
    activeAbortRef.current?.abort();
    const controller = new AbortController();
    activeAbortRef.current = controller;

    const requestGeneration = ++generationRef.current;
    setState((prev) => beginReviewCheck(prev, requestGeneration));

    const auditResult = await getAudit(auditId, {
      signal: controller.signal,
      userId: BATCH_1_DEV_AUDITOR_USER_ID,
    });
    if (
      !isMountedRef.current ||
      controller.signal.aborted ||
      requestGeneration !== generationRef.current
    ) {
      return;
    }

    if (auditResult.kind !== "ok") {
      if (auditResult.kind === "network_error" && auditResult.aborted) {
        return;
      }
      setState((prev) =>
        applyAuditFailure(prev, requestGeneration, {
          message: auditResult.message,
          detail: auditResult.kind === "http_error" ? auditResult.detail : null,
        }),
      );
      return;
    }

    const scope = validateBatch1AuditScope(
      auditResult.payload,
      auditId,
      outletId,
      ruleId,
    );
    if (!scope.ok) {
      setState((prev) =>
        applyAuditFailure(prev, requestGeneration, {
          message: scope.reason,
          detail: null,
        }),
      );
      return;
    }

    const authoritativeEvidenceId = scope.rule.latest_evidence_id;
    const previousEvidenceId = currentEvidenceIdRef.current;
    const evidenceChanged = previousEvidenceId !== authoritativeEvidenceId;
    currentEvidenceIdRef.current = authoritativeEvidenceId;

    if (!authoritativeEvidenceId || evidenceChanged) {
      revokeActiveObjectUrl();
    }

    const checkedAt = formatTimestamp();
    setState(
      (prev) =>
        applyAuthoritativeAudit(prev, {
          requestGeneration,
          audit: auditResult.payload,
          rule: scope.rule,
          checkedAt,
        }).nextState,
    );

    if (!authoritativeEvidenceId) {
      return;
    }

    const imagePromise = getEvidenceFile({
      evidenceId: authoritativeEvidenceId,
      userId: BATCH_1_DEV_AUDITOR_USER_ID,
      signal: controller.signal,
    }).then((imgResult) => {
      if (
        !isMountedRef.current ||
        controller.signal.aborted ||
        requestGeneration !== generationRef.current ||
        currentEvidenceIdRef.current !== authoritativeEvidenceId
      ) {
        return;
      }

      if (imgResult.kind === "ok") {
        const objectUrl = URL.createObjectURL(imgResult.payload.blob);
        revokeActiveObjectUrl();
        activeObjectUrlRef.current = objectUrl;
        setState(
          (prev) =>
            applyEvidenceImageOutcome(prev, {
              requestGeneration,
              expectedEvidenceId: authoritativeEvidenceId,
              result: {
                kind: "ok",
                httpStatus: imgResult.httpStatus,
                payload: {
                  objectUrl,
                  contentType: imgResult.payload.contentType,
                },
              },
            }).nextState,
        );
        return;
      }

      revokeActiveObjectUrl();
      setState(
        (prev) =>
          applyEvidenceImageOutcome(prev, {
            requestGeneration,
            expectedEvidenceId: authoritativeEvidenceId,
            result: imgResult,
          }).nextState,
      );
    });

    const findingPromise = getFinding({
      auditId,
      ruleId,
      userId: BATCH_1_DEV_AUDITOR_USER_ID,
      signal: controller.signal,
    }).then((findingResult) => {
      if (
        !isMountedRef.current ||
        controller.signal.aborted ||
        requestGeneration !== generationRef.current ||
        currentEvidenceIdRef.current !== authoritativeEvidenceId
      ) {
        return;
      }
      setState((prev) =>
        applyFindingOutcome(prev, {
          requestGeneration,
          auditId,
          ruleId,
          expectedEvidenceId: authoritativeEvidenceId,
          result: findingResult,
        }),
      );
    });

    await Promise.allSettled([imagePromise, findingPromise]);
    if (
      isMountedRef.current &&
      requestGeneration === generationRef.current
    ) {
      setState((prev) =>
        prev.isRechecking ? { ...prev, isRechecking: false } : prev,
      );
    }
  }, [auditId, outletId, revokeActiveObjectUrl, ruleId]);

  useEffect(() => {
    void loadReview();
  }, [loadReview]);

  const recheck = useCallback(() => {
    const now = Date.now();
    // Guard against accidental double-clicks while allowing manual recheck to supersede slow requests.
    if (now - lastRecheckMsRef.current < 350) {
      return;
    }
    lastRecheckMsRef.current = now;
    void loadReview();
  }, [loadReview]);

  return {
    state,
    recheck,
  };
}
