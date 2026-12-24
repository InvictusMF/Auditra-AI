"use client";

import { use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  ArrowCounterClockwise,
  ArrowLeft,
  CheckCircle,
  Clock,
  CloudSlash,
  Info,
  ShieldWarning,
  SpinnerGap,
  Warning,
  XCircle,
} from "@phosphor-icons/react";
import { AnnotatedEvidenceCanvas } from "@/components/auditor/AnnotatedEvidenceCanvas";
import { AuditorV3Panel } from "@/components/auditor/AuditorV3Panel";
import { ProcessingStatusBadge } from "@/components/AnalysisStatus";
import { AppShell } from "@/components/shell/AppShell";
import { PrivateImage } from "@/components/shared/PrivateImage";
import { PrivacyClearancePanel } from "@/components/shared/PrivacyClearancePanel";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  AuditStatusBadge,
  FinalOutcomeBadge,
  OverdueBadge,
  SeverityBadge,
  StatusBadge,
} from "@/components/ui/StatusBadge";
import {
  completeAuditReview,
  getAuditHistory,
  getAuditorReviewWorkspace,
  getRuleFindingB2,
  submitHumanRuleDecision,
} from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type {
  AuditEventDto,
  AuditorReviewRuleDto,
  AuditorReviewWorkspaceDto,
  ProposedFindingB2Dto,
} from "@/lib/contracts-b2";
import {
  defaultFutureIstInput,
  formatIstDateTime,
  isAuditOverdue,
  isFutureIstInput,
  parseIstInputToUtcIso,
} from "@/lib/datetime";
import {
  canCompleteAuditReview,
  doesFindingB2MatchContext,
  getAllowedDecisionModes,
  isTerminalFindingStatus,
  shouldContinueFindingPoll,
} from "@/lib/review-state-b2";

const POLL_INTERVAL_MS = 3500;
const MAX_POLL_CYCLES = 20;

export default function AuditorReviewDetailPage({
  params,
}: {
  params: Promise<{ auditId: string }>;
}) {
  const { auditId } = use(params);
  const { ready, account } = useRoleGuard(["AUDITOR"]);

  const [workspace, setWorkspace] = useState<AuditorReviewWorkspaceDto | null>(
    null,
  );
  const [events, setEvents] = useState<AuditEventDto[]>([]);
  const [selectedRuleId, setSelectedRuleId] = useState<string | null>(null);
  const [selectedEvidenceIndex, setSelectedEvidenceIndex] = useState(0);
  const [showHistorical, setShowHistorical] = useState(false);
  const [showOverlay, setShowOverlay] = useState(true);

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [accessRevokedMsg, setAccessRevokedMsg] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  // Per-rule polled latest findings keyed by rule_id (only stored if context matches!)
  const [polledFindings, setPolledFindings] = useState<
    Record<string, ProposedFindingB2Dto>
  >({});

  // Independent Human Decision Form State
  const [manualOutcome, setManualOutcome] = useState<"pass" | "fail" | "">("");
  const [linkedEvidenceIds, setLinkedEvidenceIds] = useState<string[]>([]);
  const [decisionReason, setDecisionReason] = useState("");
  const [naDecisionReason, setNaDecisionReason] = useState("");
  const [retakeReason, setRetakeReason] = useState("");
  const [v3RefreshTick, setV3RefreshTick] = useState(0);
  const [retakeDueIst, setRetakeDueIst] = useState(() =>
    defaultFutureIstInput(48),
  );
  const [retakeTargetRuleIds, setRetakeTargetRuleIds] = useState<string[]>([]);
  const [decisionBusy, setDecisionBusy] = useState(false);
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [decisionNotice, setDecisionNotice] = useState<string | null>(null);

  // Complete Review Dialog
  const [completeOpen, setCompleteOpen] = useState(false);
  const [summaryNote, setSummaryNote] = useState("");
  const [completing, setCompleting] = useState(false);

  const workspaceGenRef = useRef(0);
  const findingGenRef = useRef(0);
  const activeAbortRef = useRef<AbortController | null>(null);
  const findingAbortRef = useRef<AbortController | null>(null);
  const isMountedRef = useRef(true);
  const [pollTick, setPollTick] = useState(0);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      activeAbortRef.current?.abort();
      findingAbortRef.current?.abort();
    };
  }, []);

  const handleAccessDenied = useCallback((status: number, message: string) => {
    if (status === 403 || status === 404) {
      activeAbortRef.current?.abort();
      findingAbortRef.current?.abort();
      setWorkspace(null);
      setPolledFindings({});
      setAccessRevokedMsg(
        message ||
          "You no longer have access to this audit (it may have been reassigned or disabled).",
      );
    }
  }, []);

  const loadWorkspace = useCallback(
    async (opts: { silent?: boolean } = {}) => {
      activeAbortRef.current?.abort();
      const ctrl = new AbortController();
      activeAbortRef.current = ctrl;
      const gen = ++workspaceGenRef.current;

      if (!opts.silent) {
        setLoading(true);
      } else {
        setRefreshing(true);
      }
      setLoadError(null);

      const [wsRes, histRes] = await Promise.all([
        getAuditorReviewWorkspace(auditId, { signal: ctrl.signal }),
        getAuditHistory(auditId, { signal: ctrl.signal }),
      ]);

      if (!isMountedRef.current || ctrl.signal.aborted || gen !== workspaceGenRef.current) {
        return;
      }

      setLoading(false);
      setRefreshing(false);

      if (wsRes.kind !== "ok") {
        if (wsRes.kind === "network_error" && wsRes.aborted) {
          return;
        }
        if (wsRes.kind === "http_error") {
          if (wsRes.httpStatus === 401) {
            return;
          }
          if (wsRes.httpStatus === 403 || wsRes.httpStatus === 404) {
            handleAccessDenied(wsRes.httpStatus, wsRes.message);
            return;
          }
        }
        setLoadError(wsRes.message);
        return;
      }

      setAccessRevokedMsg(null);
      setWorkspace(wsRes.payload);
      setSelectedRuleId((prev) => {
        if (prev && wsRes.payload.rules.some((r) => r.rule.rule_id === prev)) {
          return prev;
        }
        return wsRes.payload.rules[0]?.rule.rule_id ?? null;
      });

      if (histRes.kind === "ok") {
        setEvents(histRes.payload.events);
      }
    },
    [auditId, handleAccessDenied],
  );

  useEffect(() => {
    if (ready) {
      void loadWorkspace();
    }
  }, [loadWorkspace, ready]);

  const activeRuleEntry: AuditorReviewRuleDto | null = useMemo(() => {
    if (!workspace || !selectedRuleId) {
      return null;
    }
    return (
      workspace.rules.find((r) => r.rule.rule_id === selectedRuleId) ??
      workspace.rules[0] ??
      null
    );
  }, [selectedRuleId, workspace]);

  const activeRuleId = activeRuleEntry?.rule.rule_id ?? null;
  const activeEvidenceIdsKey = activeRuleEntry
    ? activeRuleEntry.current_evidence.map((e) => e.evidence_id).join(",")
    : "";

  // Reset per-rule form controls cleanly only when switching rules (never wipe typed input on background refresh!)
  useEffect(() => {
    if (!activeRuleId) {
      return;
    }
    setSelectedEvidenceIndex(0);
    setShowHistorical(false);
    setManualOutcome("");
    setDecisionReason("");
    setNaDecisionReason("");
    setDecisionError(null);
    setRetakeTargetRuleIds([activeRuleId]);
    setPollTick(0);
  }, [activeRuleId]);

  useEffect(() => {
    if (!activeRuleEntry) {
      return;
    }
    setLinkedEvidenceIds(
      activeRuleEntry.current_evidence.map((e) => e.evidence_id),
    );
  }, [activeEvidenceIdsKey, activeRuleEntry]);

  // Fetch latest finding for active rule with strict generation + context checks + bounded polling
  const activeRuleFinding = useMemo(() => {
    if (!activeRuleEntry) {
      return null;
    }
    const rId = activeRuleEntry.rule.rule_id;
    const polled = polledFindings[rId];
    const base = polled ?? activeRuleEntry.finding;
    if (!base) {
      return null;
    }
    const matches = doesFindingB2MatchContext(base, {
      auditId,
      ruleId: rId,
      submissionId: activeRuleEntry.current_submission_id,
      submissionVersion: activeRuleEntry.current_submission_version,
      jobId: activeRuleEntry.analysis_job?.job_id ?? null,
      evidenceIds: activeRuleEntry.current_evidence.map((e) => e.evidence_id),
    });
    return matches ? base : null;
  }, [activeRuleEntry, auditId, polledFindings]);

  const refreshActiveFinding = useCallback(async () => {
    if (!activeRuleEntry || accessRevokedMsg) {
      return;
    }
    const rId = activeRuleEntry.rule.rule_id;
    findingAbortRef.current?.abort();
    const ctrl = new AbortController();
    findingAbortRef.current = ctrl;
    const gen = ++findingGenRef.current;

    const expectedSubId = activeRuleEntry.current_submission_id;
    const expectedSubVer = activeRuleEntry.current_submission_version;
    const expectedJobId = activeRuleEntry.analysis_job?.job_id ?? null;
    const expectedEvidenceIds = activeRuleEntry.current_evidence.map(
      (e) => e.evidence_id,
    );

    const res = await getRuleFindingB2(auditId, rId, { signal: ctrl.signal });
    if (
      !isMountedRef.current ||
      ctrl.signal.aborted ||
      gen !== findingGenRef.current
    ) {
      return;
    }

    if (res.kind === "ok") {
      const f = res.payload;
      if (
        doesFindingB2MatchContext(f, {
          auditId,
          ruleId: rId,
          submissionId: expectedSubId,
          submissionVersion: expectedSubVer,
          jobId: expectedJobId,
          evidenceIds: expectedEvidenceIds,
        })
      ) {
        setPolledFindings((prev) => ({ ...prev, [rId]: f }));
        const prevStatus =
          activeRuleEntry.finding?.processing_status ??
          activeRuleEntry.analysis_job?.status ??
          null;
        if (
          isTerminalFindingStatus(f.processing_status) &&
          prevStatus !== f.processing_status
        ) {
          void loadWorkspace({ silent: true });
        }
      }
      return;
    }

    if (
      res.kind === "http_error" &&
      (res.httpStatus === 403 || res.httpStatus === 404)
    ) {
      if (res.httpStatus === 403) {
        handleAccessDenied(res.httpStatus, res.message);
      }
    }
  }, [accessRevokedMsg, activeRuleEntry, auditId, handleAccessDenied, loadWorkspace]);

  useEffect(() => {
    const status =
      activeRuleFinding?.processing_status ??
      activeRuleEntry?.analysis_job?.status ??
      null;
    if (
      !shouldContinueFindingPoll({
        hasActiveRule: activeRuleEntry !== null,
        accessRevoked: Boolean(accessRevokedMsg),
        effectiveStatus: status,
        pollTick,
        maxPollCycles: MAX_POLL_CYCLES,
      })
    ) {
      return;
    }

    const timer = window.setTimeout(() => {
      void refreshActiveFinding().finally(() => {
        if (isMountedRef.current) {
          setPollTick((prev) => prev + 1);
        }
      });
    }, POLL_INTERVAL_MS);

    return () => {
      window.clearTimeout(timer);
    };
  }, [
    accessRevokedMsg,
    activeRuleEntry,
    activeRuleFinding?.processing_status,
    pollTick,
    refreshActiveFinding,
  ]);

  const displayedEvidenceList = useMemo(() => {
    if (!activeRuleEntry) {
      return [];
    }
    return showHistorical
      ? activeRuleEntry.historical_evidence
      : activeRuleEntry.current_evidence;
  }, [activeRuleEntry, showHistorical]);

  const allowedModes = useMemo(() => {
    if (!workspace || !activeRuleEntry) {
      return null;
    }
    return getAllowedDecisionModes({
      auditStatus: workspace.audit.status,
      finding: activeRuleFinding,
      hasCurrentEvidence: activeRuleEntry.current_evidence.length > 0,
      hasPendingNa:
        activeRuleEntry.na_request !== null &&
        (activeRuleEntry.na_request.status ?? "pending") === "pending",
      hasRejectedNa:
        activeRuleEntry.na_request !== null &&
        activeRuleEntry.na_request.status === "rejected",
    });
  }, [activeRuleEntry, activeRuleFinding, workspace]);

  const reviewCompletionCheck = useMemo(() => {
    if (!workspace) {
      return { allowed: false, reasons: [] as string[] };
    }
    const localCheck = canCompleteAuditReview(
      workspace.rules.map((r) => ({
        ruleId: r.rule.rule_id,
        ruleTitle: r.rule.title,
        finalOutcome: r.current_decision?.final_outcome ?? null,
        hasOpenRetake: r.retakes.some((rk) => rk.status === "open"),
      })),
    );
    const combinedReasons =
      workspace.incomplete_reasons.length > 0
        ? workspace.incomplete_reasons
        : localCheck.reasons;
    return {
      allowed: workspace.can_complete_review && localCheck.allowed,
      reasons: combinedReasons,
    };
  }, [workspace]);

  const toggleLinkedEvidence = (evId: string) => {
    setLinkedEvidenceIds((prev) =>
      prev.includes(evId) ? prev.filter((id) => id !== evId) : [...prev, evId],
    );
  };

  const submitRuleDecision = async (params: {
    decisionType:
      | "confirm_ai"
      | "override_ai"
      | "manual_decision"
      | "accept_na"
      | "reject_na";
    finalOutcome: "pass" | "fail" | "not_applicable" | null;
    reason: string;
    evidenceIds: string[];
  }) => {
    if (!workspace || !activeRuleEntry || decisionBusy) {
      return;
    }
    setDecisionBusy(true);
    setDecisionError(null);
    setDecisionNotice(null);

    const res = await submitHumanRuleDecision(
      workspace.audit.audit_id,
      activeRuleEntry.rule.rule_id,
      {
        decision_type: params.decisionType,
        final_outcome: params.finalOutcome,
        reason: params.reason,
        linked_evidence_ids: params.evidenceIds,
      },
    );
    setDecisionBusy(false);

    if (res.kind === "ok") {
      setDecisionNotice(
        `Decision recorded for ${activeRuleEntry.rule.title}.`,
      );
      setDecisionReason("");
      setNaDecisionReason("");
      setV3RefreshTick((t) => t + 1);
      void loadWorkspace({ silent: true });
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 403) {
      handleAccessDenied(res.httpStatus, res.message);
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 409) {
      setDecisionError(`${res.message} Refreshing latest workspace state.`);
      void loadWorkspace({ silent: true });
      return;
    }
    setDecisionError(res.message);
  };

  const handleRequestRetake = async () => {
    if (!workspace || !activeRuleEntry || decisionBusy) {
      return;
    }
    if (retakeTargetRuleIds.length === 0) {
      setDecisionError("Select at least one rule for retake.");
      return;
    }
    if (!retakeReason.trim()) {
      setDecisionError("Enter a clear retake reason for the dealer.");
      return;
    }
    const utcDue = parseIstInputToUtcIso(retakeDueIst);
    if (!utcDue || !isFutureIstInput(retakeDueIst)) {
      setDecisionError("Retake deadline must be a valid future time in IST.");
      return;
    }

    setDecisionBusy(true);
    setDecisionError(null);
    setDecisionNotice(null);

    const succeeded: string[] = [];
    const failed: Array<{ ruleId: string; message: string }> = [];

    for (const rId of retakeTargetRuleIds) {
      const targetEntry = workspace.rules.find((r) => r.rule.rule_id === rId);
      const res = await submitHumanRuleDecision(workspace.audit.audit_id, rId, {
        decision_type: "request_retake",
        final_outcome: null,
        reason: retakeReason.trim(),
        linked_evidence_ids:
          targetEntry?.current_evidence.map((e) => e.evidence_id) ?? [],
        retake_due_at: utcDue,
      });

      if (res.kind === "ok") {
        succeeded.push(rId);
      } else if (res.kind === "http_error" && res.httpStatus === 403) {
        setDecisionBusy(false);
        handleAccessDenied(res.httpStatus, res.message);
        return;
      } else {
        failed.push({ ruleId: rId, message: res.message });
      }
    }

    setDecisionBusy(false);
    if (failed.length === 0) {
      setRetakeReason("");
      setDecisionNotice(
        `Retake requested for ${succeeded.join(", ")} (due ${formatIstDateTime(utcDue)}).`,
      );
      setV3RefreshTick((t) => t + 1);
      void loadWorkspace({ silent: true });
      return;
    }

    setDecisionError(
      `Retake succeeded for [${succeeded.join(", ") || "none"}] but failed for: ${failed
        .map((f) => `${f.ruleId} (${f.message})`)
        .join("; ")}`,
    );
    void loadWorkspace({ silent: true });
  };

  const handleCompleteReview = async () => {
    if (!workspace || completing || !reviewCompletionCheck.allowed) {
      return;
    }
    setCompleting(true);
    setDecisionError(null);

    const res = await completeAuditReview(
      workspace.audit.audit_id,
      summaryNote,
    );
    setCompleting(false);
    setCompleteOpen(false);

    if (res.kind === "ok") {
      setDecisionNotice("Audit review completed.");
      void loadWorkspace({ silent: true });
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 403) {
      handleAccessDenied(res.httpStatus, res.message);
      return;
    }
    setDecisionError(res.message);
    if (res.kind === "http_error" && res.httpStatus === 409) {
      void loadWorkspace({ silent: true });
    }
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-7xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying auditor session" />
      </main>
    );
  }

  return (
    <AppShell
      title={
        workspace
          ? `Review — ${workspace.audit.outlet_name}`
          : "Auditor Review Workspace"
      }
      subtitle={
        workspace
          ? `${workspace.audit.checklist_title ?? workspace.audit.checklist_id} v${workspace.audit.checklist_version} · ${workspace.audit.audit_id}`
          : undefined
      }
      breadcrumbs={[
        { label: "Assigned Reviews", href: "/auditor" },
        { label: auditId },
      ]}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/auditor"
            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            <ArrowLeft size={15} weight="bold" aria-hidden="true" />
            <span>Back</span>
          </Link>
          {workspace && !accessRevokedMsg && (
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void loadWorkspace({ silent: true })}
              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
            >
              <ArrowCounterClockwise
                size={15}
                weight="bold"
                aria-hidden="true"
                className={refreshing ? "animate-spin" : ""}
              />
              <span>{refreshing ? "Refreshing..." : "Refresh review"}</span>
            </button>
          )}
        </div>
      }
    >
      {accessRevokedMsg && (
        <ErrorAlert
          title="Audit access unavailable"
          message={accessRevokedMsg}
        />
      )}

      {!accessRevokedMsg && loading && (
        <WorkspaceSkeleton label="Loading review workspace" />
      )}

      {!accessRevokedMsg && !loading && loadError && (
        <ErrorAlert
          title="Unable to load review workspace"
          message={loadError}
          onRetry={() => void loadWorkspace()}
        />
      )}

      {!accessRevokedMsg && !loading && !loadError && workspace && (
        <div className="space-y-6">
          {/* Top audit strip */}
          <section className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <AuditStatusBadge status={workspace.audit.status} />
              {isAuditOverdue(workspace.audit) && <OverdueBadge />}
              <span className="font-mono text-xs text-slate-600 tabular-nums">
                Deadline:{" "}
                {formatIstDateTime(
                  workspace.audit.active_retake_due_at ?? workspace.audit.due_at,
                )}
              </span>
            </div>

            {workspace.audit.lifecycle_version !== "v3" &&
              workspace.audit.status !== "review_completed" && (
              <div className="flex flex-wrap items-center gap-3">
                {!reviewCompletionCheck.allowed &&
                  reviewCompletionCheck.reasons[0] && (
                    <span className="text-xs text-slate-600">
                      {reviewCompletionCheck.reasons[0]}
                    </span>
                  )}
                <button
                  type="button"
                  disabled={!reviewCompletionCheck.allowed || completing}
                  onClick={() => setCompleteOpen(true)}
                  className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <CheckCircle size={16} weight="bold" aria-hidden="true" />
                  <span>Complete Review</span>
                </button>
              </div>
            )}
            {workspace.audit.lifecycle_version === "v3" && (
              <StatusBadge tone="info" label={`v3 · rev ${workspace.audit.revision ?? 1}`} />
            )}
          </section>

          {workspace.audit.lifecycle_version === "v3" && (
            <AuditorV3Panel
              auditId={workspace.audit.audit_id}
              auditStatus={workspace.audit.status}
              auditRevision={workspace.audit.revision ?? 1}
              externalRefreshKey={v3RefreshTick}
              onApproved={async () => {
                await loadWorkspace({ silent: true });
              }}
              onStaleReload={async () => {
                await loadWorkspace({ silent: true });
              }}
            />
          )}

          {decisionError && (
            <ErrorAlert title="Decision error" message={decisionError} />
          )}
          {decisionNotice && (
            <p
              role="status"
              className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-950"
            >
              {decisionNotice}
            </p>
          )}

          {/* Desktop 3-column split workspace */}
          <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
            {/* Left: Rule Navigator */}
            <aside
              aria-label="Rule navigator"
              className="space-y-2 rounded-lg border border-slate-200 bg-white p-3 shadow-xs lg:col-span-3"
            >
              <h2 className="px-2 py-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
                Checklist Rules ({workspace.rules.length})
              </h2>
              <ul className="space-y-1.5">
                {workspace.rules.map((entry, idx) => {
                  const selected =
                    activeRuleEntry?.rule.rule_id === entry.rule.rule_id;
                  const openRetake = entry.retakes.some(
                    (rk) => rk.status === "open",
                  );
                  const aiStatus =
                    polledFindings[entry.rule.rule_id]?.processing_status ??
                    entry.finding?.processing_status ??
                    entry.analysis_job?.status;

                  return (
                    <li key={entry.rule.rule_id}>
                      <button
                        type="button"
                        onClick={() => setSelectedRuleId(entry.rule.rule_id)}
                        className={`w-full rounded-md border p-2.5 text-left transition-colors ${
                          selected
                            ? "border-blue-500 bg-blue-50/70"
                            : "border-slate-200 bg-white hover:bg-slate-50"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <span className="text-xs font-semibold text-slate-900">
                            {idx + 1}. {entry.rule.title}
                          </span>
                        </div>
                        <div className="mt-1.5 flex flex-wrap items-center gap-1">
                          <FinalOutcomeBadge
                            outcome={
                              entry.current_decision?.final_outcome ?? null
                            }
                          />
                          {aiStatus && (
                            <ProcessingStatusBadge status={aiStatus} />
                          )}
                          {entry.na_request && (
                            <StatusBadge tone="info" label="N/A Req" />
                          )}
                          {openRetake && (
                            <StatusBadge tone="warning" label="Open Retake" />
                          )}
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </aside>

            {/* Center: Evidence & Reference Comparison */}
            <div className="space-y-4 lg:col-span-5">
              {activeRuleEntry && (
                <>
                  <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-base font-semibold text-slate-900">
                        {activeRuleEntry.rule.title}
                      </h2>
                      <SeverityBadge severity={activeRuleEntry.rule.severity} />
                    </div>
                    <p className="font-mono text-xs text-slate-500">
                      {activeRuleEntry.rule.rule_id} ·{" "}
                      {activeRuleEntry.rule.category}
                    </p>
                    <p className="text-sm leading-relaxed text-slate-700">
                      {activeRuleEntry.rule.criterion}
                    </p>
                    <p className="text-xs text-slate-600">
                      <span className="font-semibold text-slate-800">
                        Required view:{" "}
                      </span>
                      {activeRuleEntry.rule.required_view}
                    </p>
                  </section>

                  {/* Current vs Historical Version Tabs */}
                  {activeRuleEntry.historical_evidence.length > 0 && (
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setShowHistorical(false);
                          setSelectedEvidenceIndex(0);
                        }}
                        className={`min-h-[36px] rounded-md border px-3 py-1.5 text-xs font-medium ${
                          !showHistorical
                            ? "border-blue-600 bg-blue-50 text-blue-800"
                            : "border-slate-300 bg-white text-slate-700"
                        }`}
                      >
                        Current Submission (
                        {activeRuleEntry.current_evidence.length})
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setShowHistorical(true);
                          setSelectedEvidenceIndex(0);
                        }}
                        className={`min-h-[36px] rounded-md border px-3 py-1.5 text-xs font-medium ${
                          showHistorical
                            ? "border-blue-600 bg-blue-50 text-blue-800"
                            : "border-slate-300 bg-white text-slate-700"
                        }`}
                      >
                        Historical Versions (
                        {activeRuleEntry.historical_evidence.length})
                      </button>
                    </div>
                  )}

                  <AnnotatedEvidenceCanvas
                    auditId={workspace.audit.audit_id}
                    ruleId={activeRuleEntry.rule.rule_id}
                    evidenceList={displayedEvidenceList}
                    selectedIndex={selectedEvidenceIndex}
                    onSelectIndex={setSelectedEvidenceIndex}
                    boundingRegions={activeRuleFinding?.bounding_regions ?? []}
                    showOverlay={showOverlay}
                    onToggleOverlay={() => setShowOverlay((v) => !v)}
                    isHistorical={showHistorical}
                    onAccessDenied={handleAccessDenied}
                  />

                  {workspace.audit.lifecycle_version === "v3" &&
                    displayedEvidenceList[selectedEvidenceIndex] && (
                      <PrivacyClearancePanel
                        mode="evidence"
                        auditId={workspace.audit.audit_id}
                        evidenceId={displayedEvidenceList[selectedEvidenceIndex].evidence_id}
                        readOnly={
                          account?.role !== "AUDITOR" ||
                          workspace.audit.status === "closed" ||
                          workspace.audit.status === "superseded" ||
                          workspace.audit.status === "review_completed"
                        }
                      />
                    )}

                  {activeRuleEntry.rule.reference_image_id && (
                    <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
                      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                        Approved Reference Image
                      </h3>
                      <PrivateImage
                        kind="reference"
                        id={activeRuleEntry.rule.reference_image_id}
                        privateUrl={activeRuleEntry.rule.reference_image_url}
                        alt={`Reference standard for ${activeRuleEntry.rule.title}`}
                        className="max-h-56 w-full rounded object-contain"
                      />
                    </section>
                  )}
                </>
              )}
            </div>

            {/* Right: Advisory AI & Human Auditor Decision Controls */}
            <div className="space-y-4 lg:col-span-4">
              {activeRuleEntry && (
                <>
                  {/* Advisory AI Panel */}
                  <section
                    aria-labelledby="advisory-ai-heading"
                    className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
                      <h2
                        id="advisory-ai-heading"
                        className="text-sm font-semibold text-slate-900"
                      >
                        Advisory AI Proposal — Human Auditor Owns Final
                        Decision
                      </h2>
                      <ProcessingStatusBadge
                        status={
                          activeRuleFinding?.processing_status ??
                          activeRuleEntry.analysis_job?.status ??
                          "pending"
                        }
                      />
                    </div>

                    {activeRuleFinding ? (
                      <div className="space-y-3">
                        {activeRuleFinding.processing_status === "completed" &&
                          activeRuleFinding.proposed_outcome && (
                            <div className="flex items-center justify-between rounded-md border border-slate-200 bg-slate-50 px-3 py-2">
                              <span className="text-xs font-medium text-slate-600">
                                Proposed Outcome
                              </span>
                              <StatusBadge
                                tone={
                                  activeRuleFinding.proposed_outcome === "pass"
                                    ? "success"
                                    : activeRuleFinding.proposed_outcome ===
                                        "fail"
                                      ? "danger"
                                      : "warning"
                                }
                                label={activeRuleFinding.proposed_outcome.replace(
                                  /_/g,
                                  " ",
                                )}
                              />
                            </div>
                          )}

                        <p className="text-sm leading-relaxed text-slate-800">
                          {activeRuleFinding.observation}
                        </p>

                        {(activeRuleFinding.model_name ||
                          activeRuleFinding.prompt_version) && (
                          <p className="font-mono text-[11px] text-slate-500">
                            {[
                              activeRuleFinding.model_name,
                              activeRuleFinding.prompt_version,
                            ]
                              .filter(Boolean)
                              .join(" · ")}
                          </p>
                        )}
                      </div>
                    ) : (
                      <div className="flex items-start gap-2 text-xs text-slate-600">
                        {activeRuleEntry.analysis_job?.status ===
                        "provider_unavailable" ? (
                          <CloudSlash
                            size={16}
                            weight="bold"
                            aria-hidden="true"
                            className="mt-0.5 shrink-0 text-amber-700"
                          />
                        ) : activeRuleEntry.analysis_job?.status ===
                          "processing" ? (
                          <SpinnerGap
                            size={16}
                            weight="bold"
                            aria-hidden="true"
                            className="mt-0.5 shrink-0 animate-spin text-blue-600"
                          />
                        ) : (
                          <Clock
                            size={16}
                            weight="bold"
                            aria-hidden="true"
                            className="mt-0.5 shrink-0 text-slate-500"
                          />
                        )}
                        <p>
                          Advisory finding is{" "}
                          {activeRuleEntry.analysis_job?.status ?? "pending"}.
                          You can proceed directly with manual human review at
                          any time.
                        </p>
                      </div>
                    )}

                    <div className="flex items-center justify-between border-t border-slate-100 pt-2.5">
                      <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                        <Info size={13} weight="bold" aria-hidden="true" />
                        <span>Advisory only · never auto-decided</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => void refreshActiveFinding()}
                        className="text-xs font-medium text-blue-700 hover:underline"
                      >
                        Check finding
                      </button>
                    </div>
                  </section>

                  {/* Current Human Decision Summary */}
                  {activeRuleEntry.current_decision && (
                    <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
                      <div className="flex items-center justify-between gap-2">
                        <h3 className="text-sm font-semibold text-slate-900">
                          Current Human Decision
                        </h3>
                        <FinalOutcomeBadge
                          outcome={
                            activeRuleEntry.current_decision.final_outcome
                          }
                        />
                      </div>
                      <p className="text-xs text-slate-600">
                        Type:{" "}
                        <code className="font-mono">
                          {activeRuleEntry.current_decision.decision_type}
                        </code>{" "}
                        ·{" "}
                        {formatIstDateTime(
                          activeRuleEntry.current_decision.decided_at,
                        )}
                      </p>
                      {activeRuleEntry.current_decision.reason && (
                        <p className="text-sm text-slate-800">
                          {activeRuleEntry.current_decision.reason}
                        </p>
                      )}
                    </section>
                  )}

                  {/* Dealer N/A Request Card */}
                  {activeRuleEntry.na_request && (
                    <section className="space-y-3 rounded-lg border border-blue-200 bg-blue-50/40 p-4 shadow-xs">
                      <div className="flex items-center justify-between gap-2">
                        <h3 className="text-sm font-semibold text-slate-900">
                          Dealer N/A Request
                        </h3>
                        <StatusBadge
                          tone="info"
                          label={
                            activeRuleEntry.na_request.status ?? "pending"
                          }
                        />
                      </div>
                      <p className="text-sm text-slate-800">
                        {activeRuleEntry.na_request.reason}
                      </p>

                      {allowedModes?.canAcceptNa && (
                        <div className="space-y-3 border-t border-blue-200 pt-3">
                          <FormField
                            id="na-decision-reason"
                            label="Decision reason (required to accept or reject N/A)"
                            required
                          >
                            <textarea
                              id="na-decision-reason"
                              rows={2}
                              value={naDecisionReason}
                              onChange={(e) =>
                                setNaDecisionReason(e.target.value)
                              }
                              disabled={decisionBusy}
                              placeholder="Confirm layout exemption or explain why evidence is required..."
                              className={INPUT_BASE_CLASS}
                            />
                          </FormField>
                          <div className="flex flex-wrap gap-2">
                            <button
                              type="button"
                              disabled={
                                decisionBusy || !naDecisionReason.trim()
                              }
                              onClick={() =>
                                void submitRuleDecision({
                                  decisionType: "accept_na",
                                  finalOutcome: "not_applicable",
                                  reason: naDecisionReason.trim(),
                                  evidenceIds: [],
                                })
                              }
                              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                            >
                              <CheckCircle
                                size={14}
                                weight="bold"
                                aria-hidden="true"
                              />
                              <span>Accept N/A</span>
                            </button>
                            <button
                              type="button"
                              disabled={
                                decisionBusy || !naDecisionReason.trim()
                              }
                              onClick={() =>
                                void submitRuleDecision({
                                  decisionType: "reject_na",
                                  finalOutcome: null,
                                  reason: naDecisionReason.trim(),
                                  evidenceIds: [],
                                })
                              }
                              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-800 hover:bg-rose-50 disabled:opacity-50"
                            >
                              <XCircle
                                size={14}
                                weight="bold"
                                aria-hidden="true"
                              />
                              <span>Reject N/A</span>
                            </button>
                          </div>
                        </div>
                      )}
                    </section>
                  )}

                  {/* Independent Decision Controls */}
                  {allowedModes?.canMutate && !showHistorical && (
                    <section
                      aria-label="Human auditor decision controls"
                      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
                    >
                      <h3 className="text-sm font-semibold text-slate-900">
                        Record Human Decision
                      </h3>

                      {activeRuleEntry.current_evidence.length > 0 && (
                        <div className="space-y-1.5">
                          <p className="text-xs font-medium text-slate-700">
                            Linked current evidence IDs
                          </p>
                          <div className="space-y-1">
                            {activeRuleEntry.current_evidence.map((ev) => (
                              <label
                                key={ev.evidence_id}
                                className="flex items-center gap-2 text-xs text-slate-700"
                              >
                                <input
                                  type="checkbox"
                                  checked={linkedEvidenceIds.includes(
                                    ev.evidence_id,
                                  )}
                                  onChange={() =>
                                    toggleLinkedEvidence(ev.evidence_id)
                                  }
                                  className="h-4 w-4 rounded border-slate-300 text-blue-600"
                                />
                                <span className="font-mono">
                                  {ev.evidence_id}
                                </span>
                              </label>
                            ))}
                          </div>
                        </div>
                      )}

                      {allowedModes.canConfirmAi &&
                        allowedModes.confirmOutcome &&
                        allowedModes.overrideTargetOutcome && (
                          <div className="space-y-3 border-t border-slate-100 pt-3">
                            <button
                              type="button"
                              disabled={
                                decisionBusy || linkedEvidenceIds.length === 0
                              }
                              onClick={() =>
                                void submitRuleDecision({
                                  decisionType: "confirm_ai",
                                  finalOutcome: allowedModes.confirmOutcome!,
                                  reason:
                                    decisionReason.trim() ||
                                    `Confirmed advisory ${allowedModes.confirmOutcome}.`,
                                  evidenceIds: linkedEvidenceIds,
                                })
                              }
                              className="inline-flex min-h-[40px] w-full items-center justify-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                            >
                              <CheckCircle
                                size={16}
                                weight="bold"
                                aria-hidden="true"
                              />
                              <span>
                                Confirm AI Proposal (
                                {allowedModes.confirmOutcome.toUpperCase()})
                              </span>
                            </button>

                            <div className="space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3">
                              <FormField
                                id="override-reason"
                                label={`Override to ${allowedModes.overrideTargetOutcome.toUpperCase()} (reason required)`}
                                required
                              >
                                <textarea
                                  id="override-reason"
                                  rows={2}
                                  value={decisionReason}
                                  onChange={(e) =>
                                    setDecisionReason(e.target.value)
                                  }
                                  disabled={decisionBusy}
                                  placeholder="Explain why your human inspection overrides the AI proposal..."
                                  className={INPUT_BASE_CLASS}
                                />
                              </FormField>
                              <button
                                type="button"
                                disabled={
                                  decisionBusy ||
                                  !decisionReason.trim() ||
                                  linkedEvidenceIds.length === 0
                                }
                                onClick={() =>
                                  void submitRuleDecision({
                                    decisionType: "override_ai",
                                    finalOutcome:
                                      allowedModes.overrideTargetOutcome!,
                                    reason: decisionReason.trim(),
                                    evidenceIds: linkedEvidenceIds,
                                  })
                                }
                                className="inline-flex min-h-[38px] w-full items-center justify-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                              >
                                <ShieldWarning
                                  size={14}
                                  weight="bold"
                                  aria-hidden="true"
                                />
                                <span>
                                  Override AI →{" "}
                                  {allowedModes.overrideTargetOutcome.toUpperCase()}
                                </span>
                              </button>
                            </div>
                          </div>
                        )}

                      {allowedModes.canManualDecision && (
                        <div className="space-y-3 border-t border-slate-100 pt-3">
                          <p className="text-xs text-slate-600">
                            Explicit manual assessment (no AI proposal
                            pre-selected):
                          </p>
                          <div className="grid grid-cols-2 gap-2">
                            <button
                              type="button"
                              onClick={() => setManualOutcome("pass")}
                              className={`min-h-[38px] rounded-md border px-3 py-1.5 text-xs font-semibold ${
                                manualOutcome === "pass"
                                  ? "border-emerald-600 bg-emerald-50 text-emerald-900"
                                  : "border-slate-300 bg-white text-slate-700"
                              }`}
                            >
                              Pass
                            </button>
                            <button
                              type="button"
                              onClick={() => setManualOutcome("fail")}
                              className={`min-h-[38px] rounded-md border px-3 py-1.5 text-xs font-semibold ${
                                manualOutcome === "fail"
                                  ? "border-rose-600 bg-rose-50 text-rose-900"
                                  : "border-slate-300 bg-white text-slate-700"
                              }`}
                            >
                              Fail
                            </button>
                          </div>

                          <FormField
                            id="manual-reason"
                            label="Inspection note (required for Fail)"
                          >
                            <textarea
                              id="manual-reason"
                              rows={2}
                              value={decisionReason}
                              onChange={(e) =>
                                setDecisionReason(e.target.value)
                              }
                              disabled={decisionBusy}
                              placeholder="Document what you observed in the submitted photo..."
                              className={INPUT_BASE_CLASS}
                            />
                          </FormField>

                          <button
                            type="button"
                            disabled={
                              decisionBusy ||
                              !manualOutcome ||
                              linkedEvidenceIds.length === 0 ||
                              (manualOutcome === "fail" &&
                                !decisionReason.trim())
                            }
                            onClick={() =>
                              void submitRuleDecision({
                                decisionType: "manual_decision",
                                finalOutcome: manualOutcome as "pass" | "fail",
                                reason:
                                  decisionReason.trim() ||
                                  "Verified manually by auditor.",
                                evidenceIds: linkedEvidenceIds,
                              })
                            }
                            className="inline-flex min-h-[40px] w-full items-center justify-center rounded-md bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                          >
                            Save Manual Decision
                          </button>
                        </div>
                      )}

                      {/* Request Retake */}
                      {allowedModes.canRequestRetake && (
                        <div className="space-y-3 border-t border-slate-200 pt-3">
                          <h4 className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-amber-900">
                            <Warning size={14} weight="bold" aria-hidden="true" />
                            <span>Request Dealer Retake</span>
                          </h4>

                          <div className="space-y-1">
                            <p className="text-xs font-medium text-slate-700">
                              Target rule(s)
                            </p>
                            <div className="max-h-28 space-y-1 overflow-y-auto rounded border border-slate-200 bg-slate-50 p-2">
                              {workspace.rules.map((r) => (
                                <label
                                  key={r.rule.rule_id}
                                  className="flex items-center gap-2 text-xs text-slate-700"
                                >
                                  <input
                                    type="checkbox"
                                    checked={retakeTargetRuleIds.includes(
                                      r.rule.rule_id,
                                    )}
                                    onChange={(e) => {
                                      setRetakeTargetRuleIds((prev) =>
                                        e.target.checked
                                          ? [...prev, r.rule.rule_id]
                                          : prev.filter(
                                              (id) => id !== r.rule.rule_id,
                                            ),
                                      );
                                    }}
                                    className="h-4 w-4 rounded border-slate-300 text-blue-600"
                                  />
                                  <span className="truncate">
                                    {r.rule.title}
                                  </span>
                                </label>
                              ))}
                            </div>
                          </div>

                          <FormField
                            id="retake-due-ist"
                            label="Retake deadline — IST (Asia/Kolkata)"
                            required
                          >
                            <input
                              id="retake-due-ist"
                              type="datetime-local"
                              value={retakeDueIst}
                              onChange={(e) => setRetakeDueIst(e.target.value)}
                              disabled={decisionBusy}
                              className={INPUT_BASE_CLASS}
                            />
                          </FormField>

                          <FormField
                            id="retake-reason-input"
                            label="Retake reason"
                            required
                          >
                            <textarea
                              id="retake-reason-input"
                              rows={2}
                              value={retakeReason}
                              onChange={(e) => setRetakeReason(e.target.value)}
                              disabled={decisionBusy}
                              placeholder="Explain what needs to be recaptured..."
                              className={INPUT_BASE_CLASS}
                            />
                          </FormField>

                          <button
                            type="button"
                            disabled={
                              decisionBusy ||
                              !retakeReason.trim() ||
                              retakeTargetRuleIds.length === 0
                            }
                            onClick={() => void handleRequestRetake()}
                            className="inline-flex min-h-[40px] w-full items-center justify-center gap-1.5 rounded-md border border-amber-400 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-950 hover:bg-amber-100 disabled:opacity-50"
                          >
                            <Warning size={14} weight="bold" aria-hidden="true" />
                            <span>Request Retake</span>
                          </button>
                        </div>
                      )}
                    </section>
                  )}

                  {/* Retake & Decision History for Selected Rule */}
                  {(activeRuleEntry.retakes.length > 0 ||
                    activeRuleEntry.decision_history.length > 0) && (
                    <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
                      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                        Rule Retake & Decision History
                      </h3>
                      <ul className="space-y-2 text-xs">
                        {activeRuleEntry.retakes.map((rk) => (
                          <li
                            key={rk.retake_id}
                            className="rounded border border-amber-200 bg-amber-50/50 p-2.5"
                          >
                            <p className="font-semibold text-slate-900">
                              Retake ({rk.status}) · Due{" "}
                              {formatIstDateTime(rk.retake_due_at)}
                            </p>
                            <p className="mt-0.5 text-slate-700">{rk.reason}</p>
                          </li>
                        ))}
                        {activeRuleEntry.decision_history.map((dh) => (
                          <li
                            key={dh.decision_id}
                            className="rounded border border-slate-200 bg-slate-50 p-2.5"
                          >
                            <p className="font-semibold text-slate-900">
                              {dh.decision_type} →{" "}
                              {dh.final_outcome ?? "no terminal outcome"}
                            </p>
                            {dh.reason && (
                              <p className="mt-0.5 text-slate-700">
                                {dh.reason}
                              </p>
                            )}
                            <p className="mt-0.5 font-mono text-[11px] text-slate-500">
                              {formatIstDateTime(dh.decided_at)}
                            </p>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}
                </>
              )}
            </div>
          </div>

          {/* Audit Timeline */}
          {events.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-base font-semibold text-slate-900">
                Audit Timeline
              </h2>
              <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white shadow-xs">
                {events.map((evt) => (
                  <li
                    key={evt.event_id}
                    className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <span className="text-sm text-slate-800">
                      {evt.summary ?? evt.event_type.replace(/_/g, " ")}
                    </span>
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
        open={completeOpen}
        title="Complete audit review?"
        description="Completing review publishes your final human outcomes to the dealer and marks this audit review_completed."
        confirmLabel="Complete Review"
        busy={completing}
        onConfirm={() => void handleCompleteReview()}
        onCancel={() => {
          if (!completing) {
            setCompleteOpen(false);
          }
        }}
      >
        <FormField
          id="complete-summary-note"
          label="Summary note (optional)"
          helper="Optional closing summary recorded with the completed audit."
        >
          <textarea
            id="complete-summary-note"
            rows={2}
            value={summaryNote}
            onChange={(e) => setSummaryNote(e.target.value)}
            disabled={completing}
            className={INPUT_BASE_CLASS}
          />
        </FormField>
      </ConfirmDialog>
    </AppShell>
  );
}
