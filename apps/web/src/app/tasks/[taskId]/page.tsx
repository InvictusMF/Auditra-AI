"use client";

import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  CheckCircle,
  Play,
  UploadSimple,
  XCircle,
} from "@phosphor-icons/react";
import { getAuditDetail } from "@/lib/api";
import {
  createIdempotencyKey,
  decideTaskProof,
  getCorrectiveTask,
  reassignTaskOwner,
  startCorrectiveTask,
  submitTaskProof,
  uploadTaskProofEvidence,
} from "@/lib/api-b3";
import { isTaskOverdue } from "@/lib/audit-b3-helpers";
import { useRoleGuard } from "@/lib/auth-context";
import type { AuditDetailDto, UploadedEvidenceB2Dto } from "@/lib/contracts-b2";
import type { CorrectiveTaskDto, RationalScoreDto } from "@/lib/contracts-b3";
import { formatIstDateTime } from "@/lib/datetime";
import { validateEvidenceFile } from "@/lib/evidence-validation";
import { AuditHistoryPanel } from "@/components/shared/AuditHistoryPanel";
import { AuditReportsPanel } from "@/components/shared/AuditReportsPanel";
import { PrivateImage } from "@/components/shared/PrivateImage";
import { AppShell } from "@/components/shell/AppShell";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  AuditStatusBadge,
  CorrectiveTaskStatusBadge,
  OverdueBadge,
  SeverityBadge,
  StatusBadge,
} from "@/components/ui/StatusBadge";

const ALL_ROLES = ["ADMIN", "AUDITOR", "DEALER"] as const;

export default function CorrectiveTaskDetailPage({
  params,
}: {
  params: Promise<{ taskId: string }>;
}) {
  const { taskId } = use(params);
  const { ready, account } = useRoleGuard(ALL_ROLES);

  const [task, setTask] = useState<CorrectiveTaskDto | null>(null);
  const [taskRev, setTaskRev] = useState<number>(1);
  const [audit, setAudit] = useState<AuditDetailDto | null>(null);
  const [scoreReceipt, setScoreReceipt] = useState<RationalScoreDto | null>(null);
  const [auditStatusOverride, setAuditStatusOverride] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  // Dealer proof upload state
  const [stagedProofs, setStagedProofs] = useState<UploadedEvidenceB2Dto[]>([]);
  const [proofNote, setProofNote] = useState("");
  const [uploadingProof, setUploadingProof] = useState(false);
  const [submittingProof, setSubmittingProof] = useState(false);
  const [startBusy, setStartBusy] = useState(false);
  const [proofIdemKey, setProofIdemKey] = useState(() => createIdempotencyKey("prf"));

  // Auditor verification decision state (NEVER shown to ADMIN)
  const [decisionReason, setDecisionReason] = useState("");
  const [deciding, setDeciding] = useState<"accept" | "reject" | null>(null);
  const [decisionIdemKey, setDecisionIdemKey] = useState(() => createIdempotencyKey("pvd"));

  // Admin stale-owner recovery state
  const [reassignReason, setReassignReason] = useState("");
  const [reassignBusy, setReassignBusy] = useState(false);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      const taskRes = await getCorrectiveTask(taskId, { signal });
      if (signal?.aborted) {
        return;
      }
      if (taskRes.kind !== "ok") {
        setLoading(false);
        if (!(taskRes.kind === "network_error" && taskRes.aborted)) {
          setError(taskRes.message);
        }
        return;
      }
      setTask(taskRes.payload);
      setTaskRev(taskRes.revision ?? taskRes.payload.revision);
      setError(null);

      const auditRes = await getAuditDetail(taskRes.payload.audit_id, { signal });
      if (!signal?.aborted && auditRes.kind === "ok") {
        setAudit(auditRes.payload);
      }
      setLoading(false);
    },
    [taskId],
  );

  useEffect(() => {
    if (!ready) {
      return;
    }
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData, ready]);

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Loading corrective task" />
      </main>
    );
  }

  const ruleDetail = audit?.rules.find((r) => r.rule_id === task?.rule_id) ?? null;
  const effectiveAuditStatus = auditStatusOverride ?? audit?.status ?? "correction_open";
  const isClosedAudit = effectiveAuditStatus === "closed";
  const isDealerOwner =
    account.role === "DEALER" && task?.owner_user_id === account.user_id;
  // Strictly enforce human auditor authority: ADMIN NEVER gets accept/reject controls.
  const isAssignedAuditor =
    account.role === "AUDITOR" &&
    (!audit?.assigned_auditor_user_id ||
      audit.assigned_auditor_user_id === account.user_id);

  const pendingAttempt = task
    ? [...task.proof_attempts]
        .reverse()
        .find((a) => a.status === "pending_verification") ?? null
    : null;
  const lastRejection = task
    ? [...task.decisions].reverse().find((d) => d.decision === "reject") ?? null
    : null;

  const handleStart = async () => {
    if (!task || startBusy) {
      return;
    }
    setStartBusy(true);
    setError(null);
    const res = await startCorrectiveTask({
      taskId: task.task_id,
      ifMatchRevision: taskRev,
      idempotencyKey: createIdempotencyKey("tstart"),
    });
    setStartBusy(false);
    if (res.kind === "ok") {
      setTask(res.payload);
      setTaskRev(res.revision ?? res.payload.revision);
      setNotice("Task started (in progress). Upload fresh corrective proof photographs when ready.");
      setRefreshKey((k) => k + 1);
      return;
    }
    setError(res.message);
    if (res.kind === "http_error" && res.category === "stale_revision") {
      await loadData();
    }
  };

  const handleUploadProofPhoto = async (file: File | null) => {
    if (!file || !task || uploadingProof) {
      return;
    }
    const check = validateEvidenceFile(file);
    if (!check.valid) {
      setError(check.error);
      return;
    }
    setUploadingProof(true);
    setError(null);
    const res = await uploadTaskProofEvidence(task.task_id, file);
    setUploadingProof(false);
    if (res.kind === "ok") {
      setStagedProofs((prev) => [...prev, res.payload]);
      setProofIdemKey(createIdempotencyKey("prf"));
      setNotice(`Uploaded fresh proof photo ${res.payload.evidence_id}. Submit proof below to notify the auditor.`);
      return;
    }
    setError(res.message);
  };

  const handleSubmitProof = async () => {
    if (!task || stagedProofs.length === 0 || submittingProof) {
      return;
    }
    setSubmittingProof(true);
    setError(null);
    const res = await submitTaskProof({
      taskId: task.task_id,
      evidenceIds: stagedProofs.map((e) => e.evidence_id),
      note: proofNote.trim() || undefined,
      ifMatchRevision: taskRev,
      idempotencyKey: proofIdemKey,
    });
    setSubmittingProof(false);
    if (res.kind === "ok") {
      setTask(res.payload);
      setTaskRev(res.revision ?? res.payload.revision);
      setStagedProofs([]);
      setProofNote("");
      setNotice("Proof submitted and awaiting auditor verification.");
      setRefreshKey((k) => k + 1);
      return;
    }
    setError(res.message);
    if (res.kind === "http_error" && res.category === "stale_revision") {
      await loadData();
    }
  };

  const handleAuditorDecision = async (decision: "accept" | "reject") => {
    if (!task || !pendingAttempt || deciding) {
      return;
    }
    if (decisionReason.trim().length < 3) {
      setError("Enter a clear verification reason (at least 3 characters).");
      return;
    }
    setDeciding(decision);
    setError(null);
    const res = await decideTaskProof({
      taskId: task.task_id,
      proofId: pendingAttempt.proof_id,
      decision,
      reason: decisionReason.trim(),
      ifMatchRevision: taskRev,
      idempotencyKey: decisionIdemKey,
    });
    setDeciding(null);
    if (res.kind === "ok") {
      setTask(res.payload.task);
      setTaskRev(res.revision ?? res.payload.task.revision);
      setScoreReceipt(res.payload.score);
      setAuditStatusOverride(res.payload.audit_status);
      setDecisionReason("");
      setDecisionIdemKey(createIdempotencyKey("pvd"));
      setNotice(
        decision === "accept"
          ? `Proof ${pendingAttempt.proof_id} accepted. Audit status: ${res.payload.audit_status}. Current score: ${res.payload.score.current_score_display ?? "—"}% (Original: ${res.payload.score.original_score_display ?? "—"}%).`
          : `Proof ${pendingAttempt.proof_id} rejected. Dealer may upload a replacement attempt. Current score remains unchanged.`,
      );
      setRefreshKey((k) => k + 1);
      return;
    }
    setError(res.message);
    if (
      res.kind === "http_error" &&
      (res.category === "stale_revision" || res.category === "conflict")
    ) {
      await loadData();
    }
  };

  return (
    <AppShell
      title={task ? `Task ${task.rule_id}` : "Corrective Task"}
      subtitle={
        task
          ? `Post-approval corrective action · Audit ${task.audit_id} · Task ${task.task_id}`
          : undefined
      }
      breadcrumbs={[
        { label: "Corrective Tasks", href: "/tasks" },
        { label: taskId },
      ]}
      actions={
        <Link
          href="/tasks"
          className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          <ArrowLeft size={15} weight="bold" aria-hidden="true" />
          <span>Back to Tasks</span>
        </Link>
      }
    >
      {loading && <WorkspaceSkeleton label="Loading task details" />}
      {!loading && error && <ErrorAlert message={error} onRetry={() => void loadData()} />}
      {notice && (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-900">
          {notice}
        </p>
      )}

      {!loading && task && (
        <div className="space-y-5">
          {/* Stale/invalid owner recovery banner */}
          {task.status !== "resolved" && task.owner_eligible === false && (
            <section
              role="alert"
              className="space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950"
            >
              <p className="font-semibold">
                Action Required: Task Owner No Longer Matches Active Outlet Dealer
              </p>
              <p>
                Recorded owner <span className="font-mono">{task.owner_user_id}</span> is inactive or no longer assigned to this outlet. Proof uploads are blocked until an active DEALER is assigned.
              </p>
              {account.role === "ADMIN" && task.eligible_dealer_user_id ? (
                <div className="flex flex-col gap-2 pt-1 sm:flex-row sm:items-center">
                  <input
                    type="text"
                    value={reassignReason}
                    onChange={(e) => setReassignReason(e.target.value)}
                    placeholder="Reason for reassigning task owner (min 3 chars)"
                    className="w-full rounded border border-amber-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 sm:max-w-sm"
                  />
                  <button
                    type="button"
                    disabled={reassignBusy || reassignReason.trim().length < 3}
                    onClick={async () => {
                      if (!task.eligible_dealer_user_id || reassignBusy) {
                        return;
                      }
                      setReassignBusy(true);
                      setError(null);
                      const res = await reassignTaskOwner({
                        taskId: task.task_id,
                        ownerUserId: task.eligible_dealer_user_id,
                        reason: reassignReason,
                        ifMatchRevision: taskRev,
                        idempotencyKey: createIdempotencyKey("rso"),
                      });
                      setReassignBusy(false);
                      if (res.kind === "ok") {
                        setTask(res.payload);
                        setTaskRev(res.revision ?? res.payload.revision);
                        setReassignReason("");
                        setNotice(
                          `Reassigned task owner to ${res.payload.eligible_dealer_name ?? res.payload.owner_user_id}. Historical proof attempts preserved.`,
                        );
                        setRefreshKey((k) => k + 1);
                      } else {
                        setError(res.message);
                      }
                    }}
                    className="inline-flex min-h-[36px] items-center rounded bg-amber-800 px-3 py-1.5 font-medium text-white hover:bg-amber-900 disabled:opacity-50"
                  >
                    Reassign to {task.eligible_dealer_name ?? task.eligible_dealer_user_id}
                  </button>
                </div>
              ) : account.role === "ADMIN" ? (
                <p className="font-medium">
                  Assign or activate a DEALER on outlet {task.outlet_id} before transferring ownership.
                </p>
              ) : null}
            </section>
          )}

          {/* Task header */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <CorrectiveTaskStatusBadge status={task.status} />
                <AuditStatusBadge status={effectiveAuditStatus} />
                <SeverityBadge
                  severity={
                    task.severity === "critical" || task.severity === "minor"
                      ? task.severity
                      : "major"
                  }
                />
                {isTaskOverdue(task) && <OverdueBadge />}
                <StatusBadge tone="neutral" label={`rev ${taskRev}`} />
              </div>
              <span className="font-mono text-xs tabular-nums text-slate-600">
                Weight: {task.weight_snapshot} · Credit granted:{" "}
                {task.verified_credit_granted ? "Yes" : "No"}
              </span>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-4 border-t border-slate-100 pt-4 text-sm md:grid-cols-2">
              <div>
                <p className="text-xs font-semibold text-slate-600">
                  Corrective Instruction
                </p>
                <p className="mt-1 text-slate-900">{task.instruction}</p>
              </div>
              <div>
                <p className="text-xs font-semibold text-slate-600">
                  Required Proof
                </p>
                <p className="mt-1 text-slate-900">{task.proof_requirement}</p>
                <p className="mt-1 font-mono text-xs tabular-nums text-slate-500">
                  Due: {formatIstDateTime(task.due_at)}
                </p>
              </div>
            </div>

            {scoreReceipt && !scoreReceipt.is_unscorable && (
              <div className="mt-4 rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-xs font-mono tabular-nums text-blue-950">
                Original Baseline: {scoreReceipt.original_score_display}% ({scoreReceipt.original_grade}) · Current Score: {scoreReceipt.current_score_display}% ({scoreReceipt.current_grade}) · Audit Status: {effectiveAuditStatus}
              </div>
            )}
          </section>

          {/* Rejection Feedback */}
          {lastRejection && task.status !== "resolved" && (
            <section className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-950">
              <p className="font-semibold">Previous proof attempt rejected</p>
              <p className="mt-1 text-xs">{lastRejection.reason}</p>
              <p className="mt-1 font-mono text-[11px] text-rose-800">
                Proof {lastRejection.proof_id} · {formatIstDateTime(lastRejection.decided_at)}
              </p>
            </section>
          )}

          {/* Side-by-Side Comparison: Baseline Failure vs Reference vs Pending Proof */}
          <section
            aria-label="Evidence comparison"
            className="grid grid-cols-1 gap-4 lg:grid-cols-3"
          >
            <article className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
              <h2 className="text-xs font-semibold text-slate-800">
                Original Baseline Evidence (Before)
              </h2>
              {ruleDetail?.latest_evidence_id ? (
                <PrivateImage
                  kind="evidence"
                  id={ruleDetail.latest_evidence_id}
                  privateUrl={null}
                  alt={`Original baseline failure photo for ${task.rule_id}`}
                  className="h-52 w-full rounded bg-slate-50 object-contain"
                />
              ) : (
                <p className="rounded bg-slate-50 p-6 text-center text-xs text-slate-500">
                  Baseline photo unavailable.
                </p>
              )}
            </article>

            <article className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
              <h2 className="text-xs font-semibold text-slate-800">
                Frozen Reference Standard
              </h2>
              {ruleDetail?.reference_image_id ? (
                <PrivateImage
                  kind="reference"
                  id={ruleDetail.reference_image_id}
                  privateUrl={ruleDetail.reference_image_url}
                  alt={`Approved reference for ${task.rule_id}`}
                  className="h-52 w-full rounded bg-slate-50 object-contain"
                />
              ) : (
                <p className="rounded bg-slate-50 p-6 text-center text-xs text-slate-500">
                  No reference image required for this rule.
                </p>
              )}
            </article>

            <article className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
              <h2 className="text-xs font-semibold text-slate-800">
                Latest Submitted Proof (After)
              </h2>
              {pendingAttempt?.evidence_ids[0] ? (
                <div className="space-y-2">
                  <PrivateImage
                    kind="evidence"
                    id={pendingAttempt.evidence_ids[0]}
                    privateUrl={null}
                    alt={`Pending corrective proof ${pendingAttempt.proof_id}`}
                    className="h-52 w-full rounded bg-slate-50 object-contain"
                  />
                  <p className="font-mono text-[11px] text-slate-600">
                    {pendingAttempt.proof_id} · Attempt #{pendingAttempt.attempt_number}
                  </p>
                </div>
              ) : task.proof_attempts.length > 0 ? (
                (() => {
                  const last = task.proof_attempts[task.proof_attempts.length - 1];
                  return last.evidence_ids[0] ? (
                    <div className="space-y-2">
                      <PrivateImage
                        kind="evidence"
                        id={last.evidence_ids[0]}
                        privateUrl={null}
                        alt={`Latest proof ${last.proof_id}`}
                        className="h-52 w-full rounded bg-slate-50 object-contain"
                      />
                      <p className="font-mono text-[11px] text-slate-600">
                        {last.proof_id} · {last.status}
                      </p>
                    </div>
                  ) : (
                    <p className="p-6 text-center text-xs text-slate-500">No image attached.</p>
                  );
                })()
              ) : (
                <p className="rounded bg-slate-50 p-6 text-center text-xs text-slate-500">
                  No corrective proof submitted yet.
                </p>
              )}
            </article>
          </section>

          {/* Dealer Actions */}
          {isDealerOwner && !isClosedAudit && task.status !== "resolved" && task.status !== "awaiting_verification" && (
            <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-base font-semibold text-slate-900">
                  Submit Fresh Corrective Proof
                </h2>
                {task.status === "open" && (
                  <button
                    type="button"
                    disabled={startBusy}
                    onClick={() => void handleStart()}
                    className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <Play size={14} weight="bold" aria-hidden="true" />
                    <span>{startBusy ? "Starting..." : "Mark In Progress"}</span>
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <label className="inline-flex min-h-[42px] cursor-pointer items-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-800 hover:bg-slate-50">
                  <UploadSimple size={16} weight="bold" aria-hidden="true" />
                  <span>{uploadingProof ? "Uploading..." : "Upload After-Fix Photo (JPEG/PNG)"}</span>
                  <input
                    type="file"
                    accept="image/jpeg,image/png"
                    className="sr-only"
                    disabled={uploadingProof}
                    onChange={(e) => {
                      const f = e.target.files?.[0] ?? null;
                      e.target.value = "";
                      void handleUploadProofPhoto(f);
                    }}
                  />
                </label>
                <span className="text-xs text-slate-600">
                  {stagedProofs.length} fresh photo(s) ready to submit.
                </span>
              </div>

              {stagedProofs.length > 0 && (
                <ul className="flex flex-wrap gap-2 text-xs font-mono">
                  {stagedProofs.map((ev) => (
                    <li
                      key={ev.evidence_id}
                      className="rounded border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-emerald-900"
                    >
                      {ev.evidence_id}
                    </li>
                  ))}
                </ul>
              )}

              <label className="block space-y-1 text-xs text-slate-700">
                <span className="font-medium">Note for auditor (optional)</span>
                <textarea
                  rows={2}
                  value={proofNote}
                  onChange={(e) => {
                    setProofNote(e.target.value);
                    setProofIdemKey(createIdempotencyKey("prf"));
                  }}
                  placeholder="Describe the corrective fix performed..."
                  className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900"
                />
              </label>

              <button
                type="button"
                disabled={stagedProofs.length === 0 || submittingProof}
                onClick={() => void handleSubmitProof()}
                className="inline-flex min-h-[42px] items-center rounded-md bg-blue-600 px-5 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {submittingProof ? "Submitting proof..." : "Submit Proof for Verification"}
              </button>
            </section>
          )}

          {/* Assigned Auditor Verification Controls (STRICTLY hidden from ADMIN and DEALER) */}
          {isAssignedAuditor && pendingAttempt && !isClosedAudit && (
            <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Auditor Proof Decision — {pendingAttempt.proof_id}
                </h2>
                <p className="text-xs text-slate-600">
                  Decision applies strictly to pending proof {pendingAttempt.proof_id} (Attempt #{pendingAttempt.attempt_number}).
                </p>
              </div>
              <label className="block space-y-1 text-xs text-slate-700">
                <span className="font-medium">Verification reason (required)</span>
                <textarea
                  rows={3}
                  value={decisionReason}
                  onChange={(e) => {
                    setDecisionReason(e.target.value);
                    setDecisionIdemKey(createIdempotencyKey("pvd"));
                  }}
                  placeholder="Explain why this corrective proof passes or needs replacement..."
                  className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900"
                />
              </label>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={deciding !== null || decisionReason.trim().length < 3}
                  onClick={() => void handleAuditorDecision("accept")}
                  className="inline-flex min-h-[42px] items-center gap-1.5 rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
                >
                  <CheckCircle size={17} weight="bold" aria-hidden="true" />
                  <span>{deciding === "accept" ? "Accepting..." : "Accept Proof"}</span>
                </button>
                <button
                  type="button"
                  disabled={deciding !== null || decisionReason.trim().length < 3}
                  onClick={() => void handleAuditorDecision("reject")}
                  className="inline-flex min-h-[42px] items-center gap-1.5 rounded-md bg-rose-700 px-4 py-2 text-sm font-medium text-white hover:bg-rose-800 disabled:opacity-50"
                >
                  <XCircle size={17} weight="bold" aria-hidden="true" />
                  <span>{deciding === "reject" ? "Rejecting..." : "Reject Proof"}</span>
                </button>
              </div>
            </section>
          )}

          {account.role === "ADMIN" && (
            <p className="rounded-md border border-slate-200 bg-slate-50 px-4 py-2.5 text-xs text-slate-700">
              Read-only Admin oversight: only the assigned human auditor can accept or reject corrective proofs.
            </p>
          )}

          {/* Proof Attempt History */}
          <section className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
            <h2 className="text-sm font-semibold text-slate-900">
              Proof Attempt History ({task.proof_attempts.length})
            </h2>
            {task.proof_attempts.length === 0 ? (
              <p className="mt-2 text-xs text-slate-500">No proof attempts uploaded yet.</p>
            ) : (
              <ol className="mt-3 divide-y divide-slate-200 text-xs">
                {task.proof_attempts.map((att) => {
                  const dec = task.decisions.find((d) => d.proof_id === att.proof_id);
                  return (
                    <li key={att.proof_id} className="space-y-1 py-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-slate-900">
                          Attempt #{att.attempt_number} · {att.proof_id} ({att.status})
                        </span>
                        <time className="font-mono tabular-nums text-slate-500">
                          {formatIstDateTime(att.submitted_at)}
                        </time>
                      </div>
                      {att.note && <p className="text-slate-700">{att.note}</p>}
                      <p className="font-mono text-[11px] text-slate-500">
                        Evidence: {att.evidence_ids.join(", ")}
                      </p>
                      {dec && (
                        <p className="rounded bg-slate-50 px-2 py-1 text-slate-800">
                          Decision: <strong className="capitalize">{dec.decision}ed</strong> — {dec.reason}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ol>
            )}
          </section>

          <AuditReportsPanel
            auditId={task.audit_id}
            role={account.role}
            auditStatus={effectiveAuditStatus}
            refreshKey={refreshKey}
          />
          <AuditHistoryPanel auditId={task.audit_id} refreshKey={refreshKey} />
        </div>
      )}
    </AppShell>
  );
}
