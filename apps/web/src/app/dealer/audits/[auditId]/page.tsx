"use client";

import { use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  ArrowCounterClockwise,
  ArrowLeft,
  ArrowsLeftRight,
  Camera,
  CheckCircle,
  FloppyDisk,
  PaperPlaneTilt,
  SpinnerGap,
  Trash,
  UploadSimple,
  Warning,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { CaptureWizardV3 } from "@/components/dealer/CaptureWizardV3";
import { AppShell } from "@/components/shell/AppShell";
import { PrivateImage } from "@/components/shared/PrivateImage";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  AuditStatusBadge,
  FinalOutcomeBadge,
  OverdueBadge,
  SeverityBadge,
  StatusBadge,
} from "@/components/ui/StatusBadge";
import {
  getAuditDetail,
  getAuditHistory,
  getDealerDraft,
  saveDealerDraft,
  submitDealerAudit,
  uploadDealerEvidenceB2,
} from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type {
  AuditDetailDto,
  DraftNaRequestDto,
  QualityWarningDto,
  SubmissionReceiptDto,
  UploadedEvidenceB2Dto,
} from "@/lib/contracts-b2";
import { formatIstDateTime, isAuditOverdue } from "@/lib/datetime";
import {
  MAX_EVIDENCE_BYTES,
  MAX_SUBMISSION_IMAGES,
  formatByteSize,
  validateEvidenceFile,
} from "@/lib/evidence-validation";
import {
  applyReplacementSuccess,
  canAddOrReplaceImage,
  evaluateSubmissionPreflight,
  filterDealerVisibleEvents,
  isAuditEditableByDealer,
  isRuleEditableInAudit,
  toDealerApprovedResultAllowlist,
} from "@/lib/submission-draft";

interface PendingUploadItem {
  tempId: string;
  ruleId: string;
  replacingEvidenceId: string | null;
  file: File;
  previewUrl: string;
  status: "uploading" | "error";
  errorMessage?: string;
}

function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `sub_${crypto.randomUUID()}`;
  }
  return `sub_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
}

export default function DealerAuditDetailPage({
  params,
}: {
  params: Promise<{ auditId: string }>;
}) {
  const { auditId } = use(params);
  const { ready, account } = useRoleGuard(["DEALER"]);

  const [audit, setAudit] = useState<AuditDetailDto | null>(null);
  const [events, setEvents] = useState<
    Array<{
      event_id: string;
      event_type: string;
      summary: string;
      created_at: string;
    }>
  >([]);
  const [ruleEvidenceMap, setRuleEvidenceMap] = useState<
    Record<string, string[]>
  >({});
  const [evidenceMeta, setEvidenceMeta] = useState<
    Record<string, UploadedEvidenceB2Dto>
  >({});
  const [localPreviews, setLocalPreviews] = useState<Record<string, string>>({});
  const [naRequests, setNaRequests] = useState<DraftNaRequestDto[]>([]);
  const [pendingUploads, setPendingUploads] = useState<PendingUploadItem[]>([]);
  const [ruleValidationErrors, setRuleValidationErrors] = useState<
    Record<string, string>
  >({});

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [draftStatus, setDraftStatus] = useState<
    "clean" | "dirty" | "saving" | "saved" | "error"
  >("clean");
  const [draftError, setDraftError] = useState<string | null>(null);

  const [submitConfirmOpen, setSubmitConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [submitReceipt, setSubmitReceipt] =
    useState<SubmissionReceiptDto | null>(null);

  const isSubmittingRef = useRef(false);
  const idempotencyKeyRef = useRef<string>(createIdempotencyKey());
  const draftSaveGenRef = useRef(0);
  const uploadControllersRef = useRef<Map<string, AbortController>>(new Map());
  const localPreviewUrlsRef = useRef<Set<string>>(new Set());
  const ruleEvidenceRef = useRef<Record<string, string[]>>({});
  const naRequestsRef = useRef<DraftNaRequestDto[]>([]);
  const isMountedRef = useRef(true);

  useEffect(() => {
    ruleEvidenceRef.current = ruleEvidenceMap;
  }, [ruleEvidenceMap]);

  useEffect(() => {
    naRequestsRef.current = naRequests;
  }, [naRequests]);

  useEffect(() => {
    isMountedRef.current = true;
    const controllers = uploadControllersRef.current;
    const previewUrls = localPreviewUrlsRef.current;
    return () => {
      isMountedRef.current = false;
      for (const ctrl of controllers.values()) {
        ctrl.abort();
      }
      controllers.clear();
      for (const url of previewUrls) {
        URL.revokeObjectURL(url);
      }
      previewUrls.clear();
    };
  }, []);

  const trackObjectUrl = useCallback((url: string) => {
    localPreviewUrlsRef.current.add(url);
    return url;
  }, []);

  const releaseObjectUrl = useCallback((url: string | undefined | null) => {
    if (!url) {
      return;
    }
    if (localPreviewUrlsRef.current.has(url)) {
      URL.revokeObjectURL(url);
      localPreviewUrlsRef.current.delete(url);
    }
  }, []);

  const loadWorkspace = useCallback(async () => {
    setLoading(true);
    setLoadError(null);

    const [detailRes, historyRes] = await Promise.all([
      getAuditDetail(auditId),
      getAuditHistory(auditId),
    ]);

    if (!isMountedRef.current) {
      return;
    }

    if (detailRes.kind !== "ok") {
      setLoading(false);
      if (detailRes.kind === "http_error" && detailRes.httpStatus === 401) {
        return;
      }
      setLoadError(detailRes.message);
      return;
    }

    const detail = detailRes.payload;
    setAudit(detail);
    if (historyRes.kind === "ok") {
      setEvents(filterDealerVisibleEvents(historyRes.payload.events));
    }

    if (isAuditEditableByDealer(detail.status)) {
      const draftRes = await getDealerDraft(auditId);
      if (!isMountedRef.current) {
        return;
      }
      if (draftRes.kind === "ok") {
        setRuleEvidenceMap(draftRes.payload.rule_evidence_map);
        setNaRequests(draftRes.payload.na_requests);
        const metaMap: Record<string, UploadedEvidenceB2Dto> = {};
        for (const item of draftRes.payload.evidence_items) {
          metaMap[item.evidence_id] = item;
        }
        setEvidenceMeta(metaMap);
        setDraftStatus("clean");
      } else if (draftRes.kind === "http_error" && draftRes.httpStatus === 404) {
        setRuleEvidenceMap({});
        setNaRequests([]);
        setDraftStatus("clean");
      } else if (draftRes.kind !== "http_error" || draftRes.httpStatus !== 401) {
        setDraftError(draftRes.message);
      }
    }

    setLoading(false);
  }, [auditId]);

  useEffect(() => {
    if (ready) {
      void loadWorkspace();
    }
  }, [loadWorkspace, ready]);

  const openRetakes = useMemo(
    () => (audit?.retakes ?? []).filter((r) => r.status === "open"),
    [audit?.retakes],
  );
  const openRetakeRuleIds = useMemo(
    () => openRetakes.map((r) => r.rule_id),
    [openRetakes],
  );

  const persistDraft = useCallback(
    async (
      nextMap: Record<string, string[]>,
      nextNa: DraftNaRequestDto[],
    ): Promise<boolean> => {
      const gen = ++draftSaveGenRef.current;
      setDraftStatus("saving");
      setDraftError(null);

      const res = await saveDealerDraft(auditId, {
        rule_evidence_map: nextMap,
        na_requests: nextNa,
      });

      if (!isMountedRef.current || gen !== draftSaveGenRef.current) {
        return false;
      }

      if (res.kind === "ok") {
        setDraftStatus("saved");
        return true;
      }
      setDraftStatus("error");
      setDraftError(res.message);
      return false;
    },
    [auditId],
  );

  const startUploadForRule = useCallback(
    async (
      ruleId: string,
      file: File,
      replacingEvidenceId: string | null,
      existingPending?: PendingUploadItem,
    ) => {
      const validation = validateEvidenceFile(file);
      if (!validation.valid) {
        setRuleValidationErrors((prev) => ({
          ...prev,
          [ruleId]: validation.error,
        }));
        return;
      }

      if (!existingPending) {
        const capCheck = canAddOrReplaceImage({
          ruleEvidenceMap: ruleEvidenceRef.current,
          pendingNewCount: pendingUploads.filter(
            (p) => !p.replacingEvidenceId,
          ).length,
          replacingEvidenceId,
        });
        if (!capCheck.allowed) {
          setRuleValidationErrors((prev) => ({
            ...prev,
            [ruleId]: capCheck.reason,
          }));
          return;
        }
      }

      setRuleValidationErrors((prev) => {
        const next = { ...prev };
        delete next[ruleId];
        return next;
      });

      const tempId =
        existingPending?.tempId ??
        `pending_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      const previewUrl =
        existingPending?.previewUrl ?? trackObjectUrl(URL.createObjectURL(file));

      const controller = new AbortController();
      uploadControllersRef.current.set(tempId, controller);

      setPendingUploads((prev) => {
        const without = prev.filter((p) => p.tempId !== tempId);
        return [
          ...without,
          {
            tempId,
            ruleId,
            replacingEvidenceId,
            file,
            previewUrl,
            status: "uploading",
          },
        ];
      });

      const res = await uploadDealerEvidenceB2({
        auditId,
        ruleId,
        file,
        replaceEvidenceId: replacingEvidenceId,
        signal: controller.signal,
      });

      uploadControllersRef.current.delete(tempId);

      if (!isMountedRef.current) {
        return;
      }

      if (res.kind === "ok") {
        const uploaded = res.payload;
        setPendingUploads((prev) => prev.filter((p) => p.tempId !== tempId));

        setEvidenceMeta((prev) => ({
          ...prev,
          [uploaded.evidence_id]: uploaded,
        }));

        setLocalPreviews((prev) => {
          const next = { ...prev, [uploaded.evidence_id]: previewUrl };
          if (replacingEvidenceId && prev[replacingEvidenceId]) {
            releaseObjectUrl(prev[replacingEvidenceId]);
            delete next[replacingEvidenceId];
          }
          return next;
        });

        const nextMap = replacingEvidenceId
          ? applyReplacementSuccess(
              ruleEvidenceRef.current,
              ruleId,
              replacingEvidenceId,
              uploaded.evidence_id,
            )
          : {
              ...ruleEvidenceRef.current,
              [ruleId]: [
                ...(ruleEvidenceRef.current[ruleId] ?? []),
                uploaded.evidence_id,
              ],
            };

        setRuleEvidenceMap(nextMap);
        ruleEvidenceRef.current = nextMap;
        setDraftStatus("dirty");
        void persistDraft(nextMap, naRequestsRef.current);
        return;
      }

      if (res.kind === "network_error" && res.aborted) {
        // Cancelled: discard pending entry cleanly without losing prior valid image.
        setPendingUploads((prev) => prev.filter((p) => p.tempId !== tempId));
        releaseObjectUrl(previewUrl);
        return;
      }

      setPendingUploads((prev) =>
        prev.map((p) =>
          p.tempId === tempId
            ? { ...p, status: "error", errorMessage: res.message }
            : p,
        ),
      );
    },
    [
      auditId,
      pendingUploads,
      persistDraft,
      releaseObjectUrl,
      trackObjectUrl,
    ],
  );

  const handleCancelPending = (item: PendingUploadItem) => {
    const ctrl = uploadControllersRef.current.get(item.tempId);
    if (ctrl) {
      ctrl.abort();
      uploadControllersRef.current.delete(item.tempId);
    }
    setPendingUploads((prev) => prev.filter((p) => p.tempId !== item.tempId));
    releaseObjectUrl(item.previewUrl);
  };

  const handleRemoveEvidence = (ruleId: string, evidenceId: string) => {
    const nextList = (ruleEvidenceMap[ruleId] ?? []).filter(
      (id) => id !== evidenceId,
    );
    const nextMap = { ...ruleEvidenceMap, [ruleId]: nextList };
    setRuleEvidenceMap(nextMap);
    if (localPreviews[evidenceId]) {
      releaseObjectUrl(localPreviews[evidenceId]);
      setLocalPreviews((prev) => {
        const next = { ...prev };
        delete next[evidenceId];
        return next;
      });
    }
    setDraftStatus("dirty");
  };

  const handleToggleNa = (ruleId: string, checked: boolean) => {
    const currentEv = ruleEvidenceMap[ruleId] ?? [];
    if (checked && currentEv.length > 0) {
      setRuleValidationErrors((prev) => ({
        ...prev,
        [ruleId]:
          "Remove uploaded photographs for this rule before marking it N/A.",
      }));
      return;
    }
    setRuleValidationErrors((prev) => {
      const next = { ...prev };
      delete next[ruleId];
      return next;
    });
    setNaRequests((prev) => {
      if (checked) {
        if (prev.some((n) => n.rule_id === ruleId)) {
          return prev;
        }
        return [...prev, { rule_id: ruleId, reason: "" }];
      }
      return prev.filter((n) => n.rule_id !== ruleId);
    });
    setDraftStatus("dirty");
  };

  const handleNaReasonChange = (ruleId: string, reason: string) => {
    setNaRequests((prev) =>
      prev.map((n) => (n.rule_id === ruleId ? { ...n, reason } : n)),
    );
    setDraftStatus("dirty");
  };

  const preflight = useMemo(() => {
    if (!audit) {
      return null;
    }
    return evaluateSubmissionPreflight({
      auditStatus: audit.status,
      rules: audit.rules,
      ruleEvidenceMap,
      naRequests,
      openRetakeRuleIds,
      pendingUploadsCount: pendingUploads.filter((p) => p.status === "uploading")
        .length,
      isSavingDraft: draftStatus === "saving",
    });
  }, [
    audit,
    draftStatus,
    naRequests,
    openRetakeRuleIds,
    pendingUploads,
    ruleEvidenceMap,
  ]);

  const handleConfirmSubmit = async () => {
    if (!audit || !preflight || !preflight.ready || isSubmittingRef.current) {
      return;
    }
    isSubmittingRef.current = true;
    setSubmitting(true);
    setSubmitError(null);

    try {
      const savedOk = await persistDraft(ruleEvidenceMap, naRequests);
      if (!savedOk) {
        setSubmitError(
          "Could not save your latest draft changes before submitting. Review the draft error above and retry.",
        );
        setSubmitConfirmOpen(false);
        return;
      }

      const submissionType =
        audit.status === "retake_requested" ? "retake" : "initial";
      const res = await submitDealerAudit(audit.audit_id, {
        idempotency_key: idempotencyKeyRef.current,
        submission_type: submissionType,
      });

      if (res.kind === "ok") {
        setSubmitConfirmOpen(false);
        setSubmitReceipt(res.payload);
        // Generate a fresh key for any future retake submission
        idempotencyKeyRef.current = createIdempotencyKey();
        void loadWorkspace();
        return;
      }

      // On uncertain network/timeout, reconcile server audit state before allowing deliberate retry.
      if (res.kind === "network_error") {
        const reconciled = await getAuditDetail(audit.audit_id);
        if (
          reconciled.kind === "ok" &&
          !isAuditEditableByDealer(reconciled.payload.status)
        ) {
          setAudit(reconciled.payload);
          setSubmitConfirmOpen(false);
          setSubmitReceipt(reconciled.payload.latest_submission);
          return;
        }
      }

      setSubmitConfirmOpen(false);
      setSubmitError(res.message);
    } finally {
      isSubmittingRef.current = false;
      setSubmitting(false);
    }
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-5xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying dealer session" />
      </main>
    );
  }

  const editable = audit ? isAuditEditableByDealer(audit.status) : false;
  const approvedOutcomes = audit
    ? toDealerApprovedResultAllowlist(audit.status, audit.approved_outcomes)
    : [];

  return (
    <AppShell
      title={audit ? audit.outlet_name : "Audit Submission"}
      subtitle={
        audit
          ? `${audit.checklist_title ?? audit.checklist_id} v${audit.checklist_version} · ${audit.audit_id}`
          : undefined
      }
      breadcrumbs={[
        { label: "My Audits", href: "/dealer" },
        { label: auditId },
      ]}
      actions={
        <Link
          href="/dealer"
          className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          <ArrowLeft size={15} weight="bold" aria-hidden="true" />
          <span>Back to My Audits</span>
        </Link>
      }
    >
      {loading && <WorkspaceSkeleton label="Loading audit workspace" />}

      {!loading && loadError && (
        <ErrorAlert
          title="Unable to load audit"
          message={loadError}
          onRetry={() => void loadWorkspace()}
        />
      )}

      {!loading && !loadError && audit && audit.lifecycle_version === "v3" && (
        <CaptureWizardV3 audit={audit} onAuditUpdated={loadWorkspace} />
      )}

      {!loading && !loadError && audit && audit.lifecycle_version !== "v3" && (
        <div className="space-y-6">
          {/* Header status bar */}
          <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                <AuditStatusBadge status={audit.status} />
                {isAuditOverdue(audit) && <OverdueBadge />}
              </div>
              {preflight && editable && (
                <div className="flex flex-wrap items-center gap-3 text-xs font-mono tabular-nums text-slate-700">
                  <span>
                    {preflight.readyRulesCount}/
                    {preflight.totalRequiredRulesCount} rules ready
                  </span>
                  <span>
                    {preflight.totalImagesCount}/{MAX_SUBMISSION_IMAGES} images
                  </span>
                </div>
              )}
            </div>

            <dl className="mt-3 grid grid-cols-1 gap-3 border-t border-slate-100 pt-3 text-xs sm:grid-cols-3">
              <div>
                <dt className="font-medium text-slate-500">
                  {audit.status === "retake_requested"
                    ? "Retake Deadline"
                    : "Audit Deadline"}
                </dt>
                <dd className="mt-0.5 font-mono text-slate-800 tabular-nums">
                  {formatIstDateTime(
                    audit.active_retake_due_at ?? audit.due_at,
                  )}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Upload Limits</dt>
                <dd className="mt-0.5 text-slate-700">
                  JPEG/PNG only · max {formatByteSize(MAX_EVIDENCE_BYTES)} per
                  photo · {MAX_SUBMISSION_IMAGES} photos total
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Draft State</dt>
                <dd className="mt-0.5 font-medium text-slate-800">
                  {!editable
                    ? "Read-only (submitted)"
                    : draftStatus === "saving"
                      ? "Saving draft..."
                      : draftStatus === "saved"
                        ? "Saved to server"
                        : draftStatus === "dirty"
                          ? "Unsaved draft changes"
                          : draftStatus === "error"
                            ? "Draft save error"
                            : "Up to date"}
                </dd>
              </div>
            </dl>
          </section>

          {/* 202 Receipt */}
          {(submitReceipt || (!editable && audit.latest_submission)) && (
            <section
              role="status"
              aria-live="polite"
              className="rounded-lg border border-emerald-200 bg-emerald-50/70 p-5"
            >
              {(() => {
                const rec = submitReceipt ?? audit.latest_submission!;
                return (
                  <div className="space-y-3">
                    <div className="flex items-start gap-2.5">
                      <CheckCircle
                        size={20}
                        weight="bold"
                        aria-hidden="true"
                        className="mt-0.5 shrink-0 text-emerald-700"
                      />
                      <div className="space-y-1">
                        <h2 className="text-base font-semibold text-slate-900">
                          Submission v{rec.submission_version} received for
                          review
                        </h2>
                        <p className="text-sm text-slate-700">
                          Your photographs are queued for inspection and human
                          auditor review. Final compliance approval is decided
                          by the auditor after review completes.
                        </p>
                      </div>
                    </div>

                    <dl className="grid grid-cols-1 gap-3 border-t border-emerald-200 pt-3 text-xs sm:grid-cols-3">
                      <div>
                        <dt className="font-medium text-slate-600">
                          Submission ID
                        </dt>
                        <dd className="mt-0.5 font-mono font-semibold text-slate-900">
                          {rec.submission_id}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-medium text-slate-600">
                          Submitted At
                        </dt>
                        <dd className="mt-0.5 font-mono text-slate-800 tabular-nums">
                          {formatIstDateTime(rec.submitted_at)}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-medium text-slate-600">
                          Processing / Jobs
                        </dt>
                        <dd className="mt-0.5 font-mono text-slate-800">
                          {rec.processing_status ?? rec.status} (
                          {rec.analysis_job_ids.length} jobs)
                        </dd>
                      </div>
                    </dl>
                  </div>
                );
              })()}
            </section>
          )}

          {/* Retake instructions */}
          {audit.status === "retake_requested" && openRetakes.length > 0 && (
            <section
              aria-label="Retake instructions"
              className="space-y-2 rounded-lg border border-amber-300 bg-amber-50/70 p-4"
            >
              <div className="flex items-start gap-2.5">
                <Warning
                  size={20}
                  weight="bold"
                  aria-hidden="true"
                  className="mt-0.5 shrink-0 text-amber-800"
                />
                <div className="space-y-1">
                  <h2 className="text-sm font-semibold text-slate-900">
                    Retake requested for {openRetakes.length}{" "}
                    {openRetakes.length === 1 ? "rule" : "rules"}
                  </h2>
                  <p className="text-xs text-slate-700">
                    Unaffected rules remain locked and preserved. Replace or
                    upload new photographs only for the highlighted rule(s)
                    below.
                  </p>
                </div>
              </div>
              <ul className="space-y-2 pt-1">
                {openRetakes.map((rk) => (
                  <li
                    key={rk.retake_id}
                    className="rounded-md border border-amber-200 bg-white px-3.5 py-2.5 text-xs"
                  >
                    <p className="font-semibold text-slate-900">
                      Rule: <code className="font-mono">{rk.rule_id}</code> · Due{" "}
                      {formatIstDateTime(rk.retake_due_at)}
                    </p>
                    <p className="mt-1 text-slate-700">
                      Auditor reason: {rk.reason}
                    </p>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {draftError && (
            <ErrorAlert title="Draft save issue" message={draftError} />
          )}
          {submitError && (
            <ErrorAlert title="Submission failed" message={submitError} />
          )}

          {/* Approved results ONLY after review_completed */}
          {audit.status === "review_completed" && approvedOutcomes.length > 0 && (
            <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
              <h2 className="text-base font-semibold text-slate-900">
                Approved Human Audit Results
              </h2>
              <div className="divide-y divide-slate-200">
                {approvedOutcomes.map((out) => (
                  <div
                    key={out.rule_id}
                    className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="space-y-0.5">
                      <p className="font-mono text-xs font-semibold text-slate-900">
                        {out.rule_id}
                      </p>
                      {out.reason && (
                        <p className="text-sm text-slate-700">{out.reason}</p>
                      )}
                      <p className="font-mono text-[11px] text-slate-500">
                        Decided {formatIstDateTime(out.decided_at)}
                      </p>
                    </div>
                    <FinalOutcomeBadge outcome={out.final_outcome} />
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Rule capture cards */}
          <section aria-label="Inspection rules" className="space-y-4">
            {audit.rules.map((rule, idx) => {
              const ruleEditable = isRuleEditableInAudit(
                audit.status,
                rule.rule_id,
                openRetakeRuleIds,
              );
              const evidenceIds = ruleEvidenceMap[rule.rule_id] ?? [];
              const rulePending = pendingUploads.filter(
                (p) => p.ruleId === rule.rule_id,
              );
              const naEntry = naRequests.find(
                (n) => n.rule_id === rule.rule_id,
              );
              const ruleErr = ruleValidationErrors[rule.rule_id];
              const isRetakeTarget =
                audit.status === "retake_requested" &&
                openRetakeRuleIds.includes(rule.rule_id);

              return (
                <article
                  key={rule.rule_id}
                  id={`rule-${rule.rule_id}`}
                  className={`space-y-4 rounded-lg border bg-white p-4 shadow-xs sm:p-5 ${
                    isRetakeTarget ? "border-amber-300" : "border-slate-200"
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-500">
                          #{idx + 1}
                        </span>
                        <h2 className="text-base font-semibold text-slate-900">
                          {rule.title}
                        </h2>
                        <SeverityBadge severity={rule.severity} />
                        {isRetakeTarget && (
                          <StatusBadge tone="warning" label="Retake Target" />
                        )}
                      </div>
                      <p className="font-mono text-xs text-slate-500">
                        {rule.rule_id} · {rule.category}
                      </p>
                    </div>

                    {evidenceIds.length > 0 ? (
                      <StatusBadge
                        tone="success"
                        label={`${evidenceIds.length} ${
                          evidenceIds.length === 1 ? "photo" : "photos"
                        } attached`}
                      />
                    ) : naEntry ? (
                      <StatusBadge tone="info" label="N/A Requested" />
                    ) : (
                      <StatusBadge tone="neutral" label="Needs evidence" />
                    )}
                  </div>

                  <p className="text-sm leading-relaxed text-slate-700">
                    {rule.criterion}
                  </p>

                  <div className="flex items-start gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs text-slate-700">
                    <Camera
                      size={16}
                      weight="bold"
                      aria-hidden="true"
                      className="mt-0.5 shrink-0 text-blue-600"
                    />
                    <div>
                      <span className="font-semibold text-slate-900">
                        Required view:{" "}
                      </span>
                      <span>{rule.required_view}</span>
                    </div>
                  </div>

                  {rule.reference_image_id && (
                    <div className="space-y-1.5">
                      <p className="text-xs font-semibold text-slate-700">
                        Approved Reference Example
                      </p>
                      <div className="max-w-sm">
                        <PrivateImage
                          kind="reference"
                          id={rule.reference_image_id}
                          privateUrl={rule.reference_image_url}
                          alt={`Reference example for ${rule.title}`}
                          className="max-h-44 w-full rounded object-contain"
                        />
                      </div>
                    </div>
                  )}

                  {ruleErr && (
                    <div
                      role="alert"
                      className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-900"
                    >
                      <WarningCircle
                        size={16}
                        weight="bold"
                        aria-hidden="true"
                        className="mt-0.5 shrink-0 text-rose-700"
                      />
                      <span>{ruleErr}</span>
                    </div>
                  )}

                  {/* Uploaded photos for this rule */}
                  {evidenceIds.length > 0 && (
                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                      {evidenceIds.map((evId) => {
                        const meta = evidenceMeta[evId];
                        const localUrl = localPreviews[evId];
                        const warnings: QualityWarningDto[] =
                          meta?.quality_warnings ?? [];

                        return (
                          <div
                            key={evId}
                            className="space-y-2.5 rounded-md border border-slate-200 bg-slate-50/70 p-3"
                          >
                            {localUrl ? (
                              <div className="overflow-hidden rounded border border-slate-200 bg-slate-900/5 p-2">
                                {/* eslint-disable-next-line @next/next/no-img-element */}
                                <img
                                  src={localUrl}
                                  alt={`Uploaded evidence ${evId} for ${rule.title}`}
                                  className="max-h-56 w-full rounded object-contain"
                                />
                              </div>
                            ) : (
                              <PrivateImage
                                kind="evidence"
                                id={evId}
                                privateUrl={meta?.private_url}
                                alt={`Uploaded evidence ${evId} for ${rule.title}`}
                                className="max-h-56 w-full rounded object-contain"
                              />
                            )}

                            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                              <span className="truncate font-mono text-slate-600">
                                {meta?.original_filename ?? evId}
                              </span>
                              {meta && (
                                <span className="font-mono text-slate-500 tabular-nums">
                                  {formatByteSize(meta.byte_size)}
                                </span>
                              )}
                            </div>

                            {/* Non-blocking quality warnings beside the photo */}
                            {warnings.length > 0 && (
                              <div
                                role="status"
                                className="space-y-1 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950"
                              >
                                <p className="font-semibold">
                                  Photo quality warning (non-blocking)
                                </p>
                                {warnings.map((w, wIdx) => (
                                  <p key={`${w.code}-${wIdx}`}>
                                    <span className="font-mono text-[11px] uppercase">
                                      [{w.code}]
                                    </span>{" "}
                                    {w.guidance}
                                  </p>
                                ))}
                              </div>
                            )}

                            {ruleEditable && (
                              <div className="flex flex-wrap items-center gap-2 pt-1">
                                <label className="inline-flex min-h-[38px] cursor-pointer items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                                  <ArrowsLeftRight
                                    size={14}
                                    weight="bold"
                                    aria-hidden="true"
                                  />
                                  <span>Replace photo</span>
                                  <input
                                    type="file"
                                    accept="image/jpeg,image/png"
                                    className="sr-only"
                                    onChange={(e) => {
                                      const f = e.target.files?.[0];
                                      e.target.value = "";
                                      if (f) {
                                        void startUploadForRule(
                                          rule.rule_id,
                                          f,
                                          evId,
                                        );
                                      }
                                    }}
                                  />
                                </label>
                                <button
                                  type="button"
                                  onClick={() =>
                                    handleRemoveEvidence(rule.rule_id, evId)
                                  }
                                  className="inline-flex min-h-[38px] items-center gap-1 rounded-md border border-rose-200 bg-white px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-50"
                                >
                                  <Trash size={14} weight="bold" aria-hidden="true" />
                                  <span>Remove</span>
                                </button>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {/* Pending / failed uploads */}
                  {rulePending.length > 0 && (
                    <div className="space-y-3">
                      {rulePending.map((item) => (
                        <div
                          key={item.tempId}
                          className="space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3"
                        >
                          <div className="overflow-hidden rounded border border-slate-200 bg-slate-900/5 p-2">
                            {/* eslint-disable-next-line @next/next/no-img-element */}
                            <img
                              src={item.previewUrl}
                              alt={`Pending upload preview: ${item.file.name}`}
                              className="max-h-44 w-full rounded object-contain"
                            />
                          </div>

                          {item.status === "uploading" ? (
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-2 text-xs font-medium text-blue-800">
                                <SpinnerGap
                                  size={15}
                                  weight="bold"
                                  aria-hidden="true"
                                  className="animate-spin"
                                />
                                <span>
                                  Uploading {item.file.name} (
                                  {formatByteSize(item.file.size)})...
                                </span>
                              </div>
                              <button
                                type="button"
                                onClick={() => handleCancelPending(item)}
                                className="inline-flex min-h-[36px] items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                              >
                                <X size={13} weight="bold" aria-hidden="true" />
                                <span>Cancel upload</span>
                              </button>
                            </div>
                          ) : (
                            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-rose-800">
                              <span>
                                {item.errorMessage ?? "Upload failed."}
                              </span>
                              <div className="flex gap-2">
                                <button
                                  type="button"
                                  onClick={() =>
                                    void startUploadForRule(
                                      item.ruleId,
                                      item.file,
                                      item.replacingEvidenceId,
                                      item,
                                    )
                                  }
                                  className="inline-flex min-h-[36px] items-center gap-1 rounded-md border border-rose-300 bg-white px-2.5 py-1 font-semibold text-rose-800 hover:bg-rose-100"
                                >
                                  <ArrowCounterClockwise
                                    size={13}
                                    weight="bold"
                                    aria-hidden="true"
                                  />
                                  <span>Retry</span>
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleCancelPending(item)}
                                  className="inline-flex min-h-[36px] items-center rounded-md border border-slate-300 bg-white px-2.5 py-1 text-slate-700 hover:bg-slate-100"
                                >
                                  Discard
                                </button>
                              </div>
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Capture & File Picker Controls */}
                  {ruleEditable && !naEntry && (
                    <div className="flex flex-wrap items-center gap-2.5 pt-1">
                      <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700">
                        <Camera size={16} weight="bold" aria-hidden="true" />
                        <span>Take Photo</span>
                        <input
                          type="file"
                          accept="image/jpeg,image/png"
                          capture="environment"
                          className="sr-only"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            e.target.value = "";
                            if (f) {
                              void startUploadForRule(rule.rule_id, f, null);
                            }
                          }}
                        />
                      </label>

                      <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50">
                        <UploadSimple
                          size={16}
                          weight="bold"
                          aria-hidden="true"
                        />
                        <span>Choose JPEG / PNG</span>
                        <input
                          type="file"
                          accept="image/jpeg,image/png"
                          className="sr-only"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            e.target.value = "";
                            if (f) {
                              void startUploadForRule(rule.rule_id, f, null);
                            }
                          }}
                        />
                      </label>
                    </div>
                  )}

                  {/* Eligible N/A request section */}
                  {rule.na_eligible && ruleEditable && (
                    <div className="space-y-2 border-t border-slate-100 pt-3">
                      <label className="inline-flex items-center gap-2 text-sm font-medium text-slate-800">
                        <input
                          type="checkbox"
                          checked={Boolean(naEntry)}
                          onChange={(e) =>
                            handleToggleNa(rule.rule_id, e.target.checked)
                          }
                          className="h-4 w-4 rounded border-slate-300 text-blue-600"
                        />
                        <span>Request Not Applicable (N/A) for this rule</span>
                      </label>

                      {naEntry && (
                        <div className="space-y-1">
                          <label
                            htmlFor={`na-reason-${rule.rule_id}`}
                            className="block text-xs font-medium text-slate-700"
                          >
                            Explanation for N/A request (required)
                          </label>
                          <textarea
                            id={`na-reason-${rule.rule_id}`}
                            rows={2}
                            value={naEntry.reason}
                            onChange={(e) =>
                              handleNaReasonChange(rule.rule_id, e.target.value)
                            }
                            placeholder="Explain why this rule does not apply to your outlet layout..."
                            className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
                          />
                        </div>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </section>

          {/* Preflight & Submission Footer */}
          {editable && preflight && (
            <section
              aria-label="Submission preflight and actions"
              className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
            >
              {preflight.issues.length > 0 && (
                <div className="space-y-2 rounded-md border border-amber-200 bg-amber-50/70 p-3.5 text-xs">
                  <p className="font-semibold text-slate-900">
                    Complete {preflight.issues.length} remaining{" "}
                    {preflight.issues.length === 1 ? "item" : "items"} before
                    final submission:
                  </p>
                  <ul className="space-y-1">
                    {preflight.issues.map((issue, idx) => (
                      <li key={`${issue.ruleId}-${idx}`}>
                        {issue.ruleId !== "_submission" ? (
                          <a
                            href={`#rule-${encodeURIComponent(issue.ruleId)}`}
                            className="font-medium text-blue-700 hover:underline"
                          >
                            {issue.title}:
                          </a>
                        ) : (
                          <span className="font-medium text-slate-900">
                            {issue.title}:
                          </span>
                        )}{" "}
                        <span className="text-slate-700">{issue.message}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <button
                  type="button"
                  disabled={draftStatus === "saving" || submitting}
                  onClick={() =>
                    void persistDraft(ruleEvidenceMap, naRequests)
                  }
                  className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-60"
                >
                  <FloppyDisk size={16} weight="bold" aria-hidden="true" />
                  <span>
                    {draftStatus === "saving" ? "Saving draft..." : "Save Draft"}
                  </span>
                </button>

                <button
                  type="button"
                  disabled={!preflight.ready || submitting}
                  onClick={() => setSubmitConfirmOpen(true)}
                  className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-md bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <PaperPlaneTilt size={16} weight="bold" aria-hidden="true" />
                  <span>
                    {audit.status === "retake_requested"
                      ? "Submit Retake Evidence"
                      : "Submit Audit"}
                  </span>
                </button>
              </div>
            </section>
          )}

          {/* Dealer-visible timeline */}
          {events.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-base font-semibold text-slate-900">
                Submission & Audit Timeline
              </h2>
              <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white shadow-xs">
                {events.map((evt) => (
                  <li
                    key={evt.event_id}
                    className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <span className="text-sm text-slate-800">{evt.summary}</span>
                    <time
                      dateTime={evt.created_at}
                      className="font-mono text-xs text-slate-500 tabular-nums"
                    >
                      {formatIstDateTime(evt.created_at)}
                    </time>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}

      <ConfirmDialog
        open={submitConfirmOpen}
        title={
          audit?.status === "retake_requested"
            ? "Submit retake evidence?"
            : "Submit completed audit?"
        }
        description={
          preflight
            ? `You are submitting ${preflight.readyRulesCount} of ${preflight.totalRequiredRulesCount} rules (${preflight.totalImagesCount} unique images). Submitted versions become read-only while reviewed by the auditor.`
            : ""
        }
        confirmLabel="Confirm & Submit"
        busy={submitting}
        onConfirm={() => void handleConfirmSubmit()}
        onCancel={() => {
          if (!submitting) {
            setSubmitConfirmOpen(false);
          }
        }}
      />
    </AppShell>
  );
}
