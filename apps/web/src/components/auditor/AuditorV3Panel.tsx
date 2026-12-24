"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  CheckCircle,
  CopySimple,
  ShieldCheck,
  Warning,
} from "@phosphor-icons/react";
import {
  completeReviewV3,
  createIdempotencyKey,
  getApprovalPreview,
  listReuseCandidates,
  resolveReuseCandidate,
} from "@/lib/api-b3";
import {
  GRADE_POLICY_NOTE,
  type ApprovalPreviewDto,
  type BaselineApprovalReceiptDto,
  type CorrectiveTaskSpecInput,
  type ReuseCandidateDto,
  type ReuseDisposition,
} from "@/lib/contracts-b3";
import { AuditJobsPanel } from "@/components/shared/AuditJobsPanel";
import { AuditReportsPanel } from "@/components/shared/AuditReportsPanel";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { StatusBadge } from "@/components/ui/StatusBadge";

interface TaskSpecDraft {
  owner_user_id: string;
  instruction: string;
  proof_requirement: string;
  severity: "critical" | "major" | "minor";
  due_ist_local: string; // YYYY-MM-DDTHH:mm in Asia/Kolkata (+05:30)
}

function defaultIstPlusDays(days: number): string {
  const targetUtcMs = Date.now() + days * 24 * 60 * 60 * 1000;
  const istMs = targetUtcMs + 330 * 60 * 1000;
  const d = new Date(istMs);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}T${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}

function istLocalToUtcIso(localVal: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(localVal.trim());
  if (!match) {
    return null;
  }
  const [, yy, mm, dd, hh, mi] = match;
  const ms =
    Date.UTC(Number(yy), Number(mm) - 1, Number(dd), Number(hh), Number(mi)) -
    330 * 60 * 1000;
  const d = new Date(ms);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

export function AuditorV3Panel({
  auditId,
  auditStatus,
  auditRevision,
  externalRefreshKey = 0,
  onApproved,
  onStaleReload,
}: {
  auditId: string;
  auditStatus: string;
  auditRevision: number;
  externalRefreshKey?: number;
  onApproved: () => Promise<void>;
  onStaleReload: () => Promise<void>;
}) {
  const [preview, setPreview] = useState<ApprovalPreviewDto | null>(null);
  const [previewRev, setPreviewRev] = useState<number>(auditRevision);
  const [reuseCandidates, setReuseCandidates] = useState<ReuseCandidateDto[]>([]);
  const [reuseNotes, setReuseNotes] = useState<Record<string, string>>({});
  const [reuseBusyId, setReuseBusyId] = useState<string | null>(null);

  const [approveOpen, setApproveOpen] = useState(false);
  const [summaryNote, setSummaryNote] = useState("");
  const [taskSpecs, setTaskSpecs] = useState<Record<string, TaskSpecDraft>>({});
  const [approveBusy, setApproveBusy] = useState(false);
  const [approveIdemKey, setApproveIdemKey] = useState(() => createIdempotencyKey("apr"));
  const [receipt, setReceipt] = useState<BaselineApprovalReceiptDto | null>(null);
  const [staleNotice, setStaleNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const canReviewOrApprove =
    auditStatus === "submitted" ||
    auditStatus === "in_review" ||
    auditStatus === "resubmitted";

  const loadV3 = useCallback(
    async (signal?: AbortSignal) => {
      const [prevRes, reuseRes] = await Promise.all([
        getApprovalPreview(auditId, { signal }),
        listReuseCandidates(auditId, { signal }),
      ]);
      if (signal?.aborted) {
        return;
      }
      if (prevRes.kind === "ok") {
        setPreview(prevRes.payload);
        setPreviewRev(prevRes.revision ?? prevRes.payload.revision);
      } else if (!(prevRes.kind === "network_error" && prevRes.aborted)) {
        setError(prevRes.message);
      }
      if (reuseRes.kind === "ok") {
        setReuseCandidates(reuseRes.payload);
      }
    },
    [auditId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadV3(controller.signal);
    return () => controller.abort();
  }, [auditRevision, externalRefreshKey, loadV3, refreshKey]);

  const failedItems = useMemo(
    () => (preview?.items ?? []).filter((it) => it.final_outcome === "fail"),
    [preview],
  );

  // Only an active DEALER assigned to this outlet can own corrective tasks.
  const eligibleDealer = useMemo(
    () => preview?.eligible_owners.find((o) => o.role === "DEALER") ?? null,
    [preview],
  );

  const updateTaskSpec = (ruleId: string, patch: Partial<TaskSpecDraft>) => {
    setTaskSpecs((prev) => {
      const existing = prev[ruleId] ?? {
        owner_user_id: eligibleDealer?.user_id ?? "",
        instruction: "",
        proof_requirement: "",
        severity: "major" as const,
        due_ist_local: defaultIstPlusDays(7),
      };
      return {
        ...prev,
        [ruleId]: { ...existing, ...patch },
      };
    });
    setApproveIdemKey(createIdempotencyKey("apr"));
  };

  const applySuggestedTaskSpecs = () => {
    const defaultOwner = eligibleDealer?.user_id ?? "";
    const suggestedDue = defaultIstPlusDays(7);
    setTaskSpecs((prev) => {
      const next = { ...prev };
      for (const item of failedItems) {
        if (!next[item.rule_id]) {
          const sev =
            item.severity === "critical" ||
            item.severity === "major" ||
            item.severity === "minor"
              ? item.severity
              : "major";
          next[item.rule_id] = {
            owner_user_id: defaultOwner,
            instruction: `Remediate non-compliance for ${item.title}.`,
            proof_requirement: `Upload fresh daylight proof photograph(s) confirming compliance for ${item.rule_id}.`,
            severity: sev,
            due_ist_local: suggestedDue,
          };
        }
      }
      return next;
    });
    setApproveIdemKey(createIdempotencyKey("apr"));
  };

  const validationErrors = useMemo(() => {
    const errs: string[] = [];
    const nowMs = Date.now();
    if (failedItems.length > 0 && !eligibleDealer) {
      errs.push(
        "No active DEALER is currently assigned to this outlet. Assign or activate an outlet dealer before approving failed rules.",
      );
      return errs;
    }
    for (const item of failedItems) {
      const sp = taskSpecs[item.rule_id];
      if (!sp) {
        errs.push(`Complete task specification for failed rule ${item.rule_id}.`);
        continue;
      }
      if (!sp.owner_user_id.trim()) {
        errs.push(`Select the active outlet dealer for ${item.rule_id}.`);
      } else if (eligibleDealer && sp.owner_user_id.trim() !== eligibleDealer.user_id) {
        errs.push(
          `Selected owner for ${item.rule_id} is no longer the active outlet dealer (${eligibleDealer.full_name}). Update the owner and reconfirm.`,
        );
      }
      if (sp.instruction.trim().length < 3) {
        errs.push(`Enter a corrective instruction (min 3 chars) for ${item.rule_id}.`);
      }
      if (sp.proof_requirement.trim().length < 3) {
        errs.push(`Enter a proof requirement (min 3 chars) for ${item.rule_id}.`);
      }
      const dueIso = istLocalToUtcIso(sp.due_ist_local);
      if (!dueIso || Date.parse(dueIso) <= nowMs) {
        errs.push(`Enter a future IST deadline for ${item.rule_id}.`);
      }
    }
    return errs;
  }, [eligibleDealer, failedItems, taskSpecs]);

  const handleReuseDisposition = async (
    candidateId: string,
    disposition: Exclude<ReuseDisposition, "pending_review">,
  ) => {
    if (reuseBusyId) {
      return;
    }
    setReuseBusyId(candidateId);
    setError(null);
    const res = await resolveReuseCandidate({
      auditId,
      candidateId,
      disposition,
      dispositionNote: reuseNotes[candidateId],
    });
    setReuseBusyId(null);
    if (res.kind === "ok") {
      setReuseCandidates((prev) =>
        prev.map((c) => (c.candidate_id === candidateId ? res.payload : c)),
      );
      setNotice(`Updated reuse disposition for ${candidateId} to ${disposition.replace(/_/g, " ")}.`);
      return;
    }
    setError(res.message);
  };

  const handleAtomicApprove = async () => {
    if (approveBusy) {
      return;
    }
    if (failedItems.length > 0 && validationErrors.length > 0) {
      setError(validationErrors[0]);
      return;
    }

    const builtSpecs: CorrectiveTaskSpecInput[] = [];
    for (const item of failedItems) {
      const sp = taskSpecs[item.rule_id];
      const dueIso = sp ? istLocalToUtcIso(sp.due_ist_local) : null;
      if (!sp || !dueIso) {
        setError(`Invalid task specification for ${item.rule_id}.`);
        return;
      }
      builtSpecs.push({
        rule_id: item.rule_id,
        owner_user_id: sp.owner_user_id.trim(),
        instruction: sp.instruction.trim(),
        proof_requirement: sp.proof_requirement.trim(),
        severity: sp.severity,
        due_at: dueIso,
      });
    }

    setApproveBusy(true);
    setError(null);
    setStaleNotice(null);
    const res = await completeReviewV3({
      auditId,
      summaryNote,
      taskSpecs: builtSpecs,
      ifMatchRevision: previewRev,
      idempotencyKey: approveIdemKey,
    });
    setApproveBusy(false);
    if (res.kind === "ok") {
      setApproveOpen(false);
      setReceipt(res.payload);
      setNotice(
        res.idempotentReplay
          ? `Idempotent replay returned baseline ${res.payload.baseline_id ?? ""} (rev ${res.payload.revision}).`
          : `Baseline approved atomically (rev ${res.payload.revision}). Status is now ${res.payload.status}.`,
      );
      setRefreshKey((k) => k + 1);
      await onApproved();
      return;
    }
    if (res.kind === "http_error" && res.category === "stale_revision") {
      // Preserve unsent summaryNote AND every rule's task specification strictly!
      setStaleNotice(
        "Audit revision changed in another tab or session (HTTP 412). Your summary note and all corrective task specifications are preserved — review the refreshed preview and explicitly confirm again.",
      );
      setApproveOpen(false);
      await onStaleReload();
      await loadV3();
      return;
    }
    setError(res.message);
  };

  return (
    <div className="space-y-5">
      {staleNotice && (
        <div
          role="alert"
          className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950"
        >
          <p className="font-semibold">Stale Revision Detected — Unsent Edits Preserved</p>
          <p className="mt-1 text-xs">{staleNotice}</p>
        </div>
      )}
      {error && <ErrorAlert message={error} />}
      {notice && (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-900">
          {notice}
        </p>
      )}

      {/* Baseline Approval Receipt */}
      {receipt && (
        <section className="rounded-lg border border-emerald-200 bg-emerald-50/70 p-4 text-sm text-emerald-950">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 font-semibold">
              <CheckCircle size={18} weight="fill" aria-hidden="true" />
              <span>Baseline Approved (rev {receipt.revision})</span>
            </h2>
            <Link
              href={`/tasks?audit_id=${encodeURIComponent(auditId)}`}
              className="inline-flex min-h-[34px] items-center rounded-md bg-emerald-700 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-800"
            >
              View {receipt.task_ids_created.length} Created Task(s)
            </Link>
          </div>
          {receipt.score && !receipt.score.is_unscorable && (
            <p className="mt-1.5 font-mono text-xs tabular-nums">
              Original: {receipt.score.original_score_display}% ({receipt.score.original_grade}) · Current: {receipt.score.current_score_display}% ({receipt.score.current_grade}) · Status: {receipt.status}
            </p>
          )}
        </section>
      )}

      {/* Approval Preview & Atomic Commit */}
      {preview && (
        <section
          aria-label="Baseline approval preview"
          className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
        >
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <ShieldCheck size={18} weight="bold" className="text-blue-700" aria-hidden="true" />
                <h2 className="text-base font-semibold text-slate-900">
                  Batch 3 Baseline Approval Preview
                </h2>
                <StatusBadge tone="info" label={`rev ${previewRev}`} />
              </div>
              <p className="text-xs text-slate-600">{GRADE_POLICY_NOTE}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Link
                href={`/tasks?audit_id=${encodeURIComponent(auditId)}`}
                className="inline-flex min-h-[38px] items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
              >
                Corrective Tasks
              </Link>
              {canReviewOrApprove && (
                <button
                  type="button"
                  disabled={
                    !preview.ready_for_approval ||
                    preview.has_undecided_items ||
                    (failedItems.length > 0 && !eligibleDealer) ||
                    approveBusy
                  }
                  onClick={() => {
                    setApproveIdemKey(createIdempotencyKey("apr"));
                    setApproveOpen(true);
                  }}
                  className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-4 py-2 text-xs font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Approve Baseline Atomically
                </button>
              )}
            </div>
          </div>

          {preview.has_undecided_items ? (
            <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
              <p className="flex items-center gap-1.5 font-semibold">
                <Warning size={15} weight="bold" aria-hidden="true" />
                <span>
                  Projected score suppressed while {preview.pending_weight} weight remains undecided
                </span>
              </p>
              <p className="mt-1">
                Complete a terminal human decision (Pass, Fail, or eligible N/A) for every pending rule before approving. Pending rules are never counted as passed.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-medium text-slate-600">Coverage</p>
                <p className="mt-0.5 font-mono text-lg font-semibold tabular-nums text-slate-900">
                  {preview.score_preview.is_unscorable
                    ? "T=0"
                    : `${preview.score_preview.coverage_score_display ?? "—"}%`}
                </p>
              </div>
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-medium text-slate-600">Projected Original</p>
                <p className="mt-0.5 font-mono text-lg font-semibold tabular-nums text-slate-900">
                  {preview.score_preview.is_unscorable
                    ? "Unscorable"
                    : `${preview.score_preview.original_score_display ?? "—"}%`}
                </p>
              </div>
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-medium text-slate-600">Projected Grade</p>
                <p className="mt-0.5 text-sm font-semibold text-slate-900">
                  {preview.score_preview.original_grade ?? "—"}
                </p>
              </div>
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-medium text-slate-600">Tasks to Open</p>
                <p className="mt-0.5 font-mono text-lg font-semibold tabular-nums text-slate-900">
                  {preview.open_task_count}
                </p>
              </div>
            </div>
          )}

          {preview.blocking_reasons.length > 0 && (
            <ul className="space-y-1 rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-900">
              {preview.blocking_reasons.map((b, i) => (
                <li key={i}>• {b}</li>
              ))}
            </ul>
          )}

          {/* Mandatory per-failure task specs editor */}
          {canReviewOrApprove && failedItems.length > 0 && (
            <div className="space-y-3 rounded-md border border-blue-200 bg-blue-50/40 p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="font-semibold text-slate-900">
                    Mandatory Corrective Task Specifications ({failedItems.length})
                  </h3>
                  <p className="text-[11px] text-slate-600">
                    Every confirmed failed rule requires an explicit owner, instruction, proof requirement, severity, and future IST deadline. All edits survive HTTP 412 conflicts.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={applySuggestedTaskSpecs}
                  className="inline-flex min-h-[34px] items-center rounded border border-blue-300 bg-white px-2.5 py-1 font-medium text-blue-800 hover:bg-blue-50"
                >
                  Apply Suggested Defaults
                </button>
              </div>

              {failedItems.map((item) => {
                const sp = taskSpecs[item.rule_id] ?? {
                  owner_user_id: "",
                  instruction: "",
                  proof_requirement: "",
                  severity:
                    item.severity === "critical" ||
                    item.severity === "major" ||
                    item.severity === "minor"
                      ? item.severity
                      : "major",
                  due_ist_local: defaultIstPlusDays(7),
                };
                return (
                  <fieldset
                    key={item.rule_id}
                    className="space-y-2 rounded border border-slate-200 bg-white p-3"
                  >
                    <legend className="px-1 font-mono text-xs font-semibold text-slate-900">
                      {item.rule_id} — {item.title} (weight {item.weight})
                    </legend>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                      <label className="space-y-1">
                        <span className="font-medium text-slate-700">Owner (Active Outlet Dealer) *</span>
                        <select
                          aria-invalid={
                            Boolean(sp.owner_user_id) &&
                            (!eligibleDealer || sp.owner_user_id !== eligibleDealer.user_id)
                          }
                          value={sp.owner_user_id}
                          onChange={(e) =>
                            updateTaskSpec(item.rule_id, { owner_user_id: e.target.value })
                          }
                          className="w-full min-w-0 rounded border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900"
                        >
                          <option value="">
                            {eligibleDealer ? "Select active outlet dealer…" : "No active dealer assigned"}
                          </option>
                          {sp.owner_user_id &&
                            (!eligibleDealer || sp.owner_user_id !== eligibleDealer.user_id) && (
                              <option value={sp.owner_user_id}>
                                {sp.owner_user_id} (Invalid / stale — change required)
                              </option>
                            )}
                          {eligibleDealer && (
                            <option value={eligibleDealer.user_id}>
                              {eligibleDealer.full_name} (DEALER)
                            </option>
                          )}
                        </select>
                      </label>
                      <label className="space-y-1">
                        <span className="font-medium text-slate-700">Severity *</span>
                        <select
                          value={sp.severity}
                          onChange={(e) =>
                            updateTaskSpec(item.rule_id, {
                              severity: e.target.value as "critical" | "major" | "minor",
                            })
                          }
                          className="w-full min-w-0 rounded border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900"
                        >
                          <option value="critical">critical</option>
                          <option value="major">major</option>
                          <option value="minor">minor</option>
                        </select>
                      </label>
                      <label className="space-y-1">
                        <span className="font-medium text-slate-700">Due (IST +05:30) *</span>
                        <input
                          type="datetime-local"
                          value={sp.due_ist_local}
                          onChange={(e) =>
                            updateTaskSpec(item.rule_id, { due_ist_local: e.target.value })
                          }
                          className="w-full min-w-0 rounded border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900"
                        />
                      </label>
                    </div>
                    <label className="block space-y-1">
                      <span className="font-medium text-slate-700">Corrective Instruction *</span>
                      <textarea
                        rows={2}
                        value={sp.instruction}
                        onChange={(e) =>
                          updateTaskSpec(item.rule_id, { instruction: e.target.value })
                        }
                        placeholder="Describe the exact remediation required."
                        className="w-full rounded border border-slate-300 px-2 py-1.5 text-xs text-slate-900"
                      />
                    </label>
                    <label className="block space-y-1">
                      <span className="font-medium text-slate-700">Proof Requirement *</span>
                      <input
                        type="text"
                        value={sp.proof_requirement}
                        onChange={(e) =>
                          updateTaskSpec(item.rule_id, { proof_requirement: e.target.value })
                        }
                        placeholder="e.g., Wide daylight exterior photograph showing full signage."
                        className="w-full rounded border border-slate-300 px-2 py-1.5 text-xs text-slate-900"
                      />
                    </label>
                  </fieldset>
                );
              })}

              {validationErrors.length > 0 && (
                <ul className="space-y-0.5 text-[11px] text-amber-900">
                  {validationErrors.map((e, i) => (
                    <li key={i}>• {e}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </section>
      )}

      {/* Image Reuse Review Candidates */}
      {reuseCandidates.length > 0 && (
        <section
          aria-label="Image reuse review signals"
          className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
        >
          <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <CopySimple size={17} weight="bold" className="text-amber-700" aria-hidden="true" />
            <span>Potential Duplicate / Reused Images ({reuseCandidates.length})</span>
          </h2>
          <p className="text-xs text-slate-600">
            Perceptual matches are advisory signals only and never automatically fail a dealer or accuse an outlet. Record your explicit disposition.
          </p>
          <div className="space-y-3">
            {reuseCandidates.map((cand) => (
              <div
                key={cand.candidate_id}
                className="flex flex-col gap-2 rounded-md border border-slate-200 bg-slate-50 p-3 text-xs sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="space-y-1">
                  <p className="font-mono font-semibold text-slate-900">
                    {cand.rule_id}: {cand.evidence_id} ≈ {cand.matched_evidence_id}
                  </p>
                  <p className="text-slate-600">
                    Method: {cand.method} (Hamming distance {cand.hamming_distance}) ·{" "}
                    {cand.same_outlet ? "Same outlet" : "Cross-outlet match"} · Current:{" "}
                    <span className="font-medium text-slate-900">
                      {cand.disposition.replace(/_/g, " ")}
                    </span>
                  </p>
                </div>
                {canReviewOrApprove && (
                  <div className="flex flex-col gap-2 sm:items-end">
                    <input
                      type="text"
                      value={reuseNotes[cand.candidate_id] ?? cand.disposition_note ?? ""}
                      onChange={(e) =>
                        setReuseNotes((prev) => ({
                          ...prev,
                          [cand.candidate_id]: e.target.value,
                        }))
                      }
                      placeholder="Optional note..."
                      className="w-full rounded border border-slate-300 bg-white px-2 py-1 text-xs sm:w-56"
                    />
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        disabled={reuseBusyId !== null}
                        onClick={() => void handleReuseDisposition(cand.candidate_id, "valid_shared_view")}
                        className="rounded border border-slate-300 bg-white px-2 py-1 font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                      >
                        Valid shared view
                      </button>
                      <button
                        type="button"
                        disabled={reuseBusyId !== null}
                        onClick={() => void handleReuseDisposition(cand.candidate_id, "valid_coincidental_similarity")}
                        className="rounded border border-slate-300 bg-white px-2 py-1 font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
                      >
                        Coincidental
                      </button>
                      <button
                        type="button"
                        disabled={reuseBusyId !== null}
                        onClick={() => void handleReuseDisposition(cand.candidate_id, "flag_reused_invalid")}
                        className="rounded border border-rose-300 bg-rose-50 px-2 py-1 font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
                      >
                        Flag invalid reuse
                      </button>
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      <AuditReportsPanel
        auditId={auditId}
        role="AUDITOR"
        auditStatus={auditStatus}
        refreshKey={refreshKey}
      />
      <AuditJobsPanel auditId={auditId} refreshKey={refreshKey} />

      <ConfirmDialog
        open={approveOpen}
        title="Commit atomic baseline approval?"
        description={`Freezes the immutable baseline at revision ${previewRev}, calculates authoritative scores, and opens ${preview?.open_task_count ?? 0} corrective task(s) with your explicit specifications in one transaction.`}
        confirmLabel="Confirm Baseline Approval"
        busy={approveBusy}
        onConfirm={() => void handleAtomicApprove()}
        onCancel={() => {
          if (!approveBusy) {
            setApproveOpen(false);
          }
        }}
      >
        <label className="block space-y-1 text-xs text-slate-700">
          <span className="font-medium">Summary note (preserved on HTTP 412 conflict)</span>
          <textarea
            rows={3}
            value={summaryNote}
            onChange={(e) => {
              setSummaryNote(e.target.value);
              setApproveIdemKey(createIdempotencyKey("apr"));
            }}
            placeholder="Baseline review complete; open tasks issued for failed signage rules."
            className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900"
          />
        </label>
        {validationErrors.length > 0 && (
          <p role="alert" className="mt-2 text-xs text-rose-700">
            {validationErrors[0]}
          </p>
        )}
      </ConfirmDialog>
    </div>
  );
}
