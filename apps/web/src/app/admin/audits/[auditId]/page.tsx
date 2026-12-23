"use client";

import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Calendar, Eye, Lock, Swap, UserSwitch } from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { AuditJobsPanel } from "@/components/shared/AuditJobsPanel";
import { AuditReportsPanel } from "@/components/shared/AuditReportsPanel";
import { ChecklistRuleCard } from "@/components/shared/ChecklistRuleCard";
import { PrivateImage } from "@/components/shared/PrivateImage";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  AuditStatusBadge,
  FinalOutcomeBadge,
  OverdueBadge,
  StatusBadge,
} from "@/components/ui/StatusBadge";
import {
  getAuditDetail,
  getAuditHistory,
  getAuditorReviewWorkspace,
  listAdminAccounts,
  reassignAuditAuditor,
  reviseAuditDeadline,
} from "@/lib/api";
import { createIdempotencyKey, supersedeUnscorableAudit } from "@/lib/api-b3";
import { useRoleGuard } from "@/lib/auth-context";
import type {
  AuditDetailDto,
  AuditEventDto,
  AuditorReviewWorkspaceDto,
  AuthAccount,
} from "@/lib/contracts-b2";
import {
  defaultFutureIstInput,
  formatIstDateTime,
  formatIstInputValue,
  isAuditOverdue,
  isFutureIstInput,
  parseIstInputToUtcIso,
} from "@/lib/datetime";

export default function AdminAuditOversightPage({
  params,
}: {
  params: Promise<{ auditId: string }>;
}) {
  const { auditId } = use(params);
  const router = useRouter();
  const { ready, account } = useRoleGuard(["ADMIN"]);

  const [audit, setAudit] = useState<AuditDetailDto | null>(null);
  const [events, setEvents] = useState<AuditEventDto[]>([]);
  const [reviewWorkspace, setReviewWorkspace] =
    useState<AuditorReviewWorkspaceDto | null>(null);
  const [auditors, setAuditors] = useState<AuthAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  // Revise deadline dialog
  const [deadlineOpen, setDeadlineOpen] = useState(false);
  const [nextDueIst, setNextDueIst] = useState("");
  const [deadlineReason, setDeadlineReason] = useState("");
  const [deadlineBusy, setDeadlineBusy] = useState(false);
  const [deadlineFormError, setDeadlineFormError] = useState<string | null>(
    null,
  );

  // Reassign auditor dialog
  const [reassignOpen, setReassignOpen] = useState(false);
  const [nextAuditorId, setNextAuditorId] = useState("");
  const [reassignReason, setReassignReason] = useState("");
  const [reassignBusy, setReassignBusy] = useState(false);
  const [reassignFormError, setReassignFormError] = useState<string | null>(
    null,
  );

  // Supersede T=0 unscorable audit dialog
  const [supersedeOpen, setSupersedeOpen] = useState(false);
  const [supersedeReason, setSupersedeReason] = useState("");
  const [supersedeDueIst, setSupersedeDueIst] = useState(() => defaultFutureIstInput(72));
  const [supersedeBusy, setSupersedeBusy] = useState(false);
  const [supersedeError, setSupersedeError] = useState<string | null>(null);
  const [supersedeIdemKey, setSupersedeIdemKey] = useState(() => createIdempotencyKey("sup"));

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    const [detailRes, historyRes, reviewRes, accountsRes] = await Promise.all([
      getAuditDetail(auditId),
      getAuditHistory(auditId),
      getAuditorReviewWorkspace(auditId),
      listAdminAccounts({ page: 1, page_size: 100, role: "AUDITOR" }),
    ]);
    setLoading(false);

    if (detailRes.kind !== "ok") {
      if (detailRes.kind === "http_error" && detailRes.httpStatus === 401) {
        return;
      }
      setError(detailRes.message);
      return;
    }

    setAudit(detailRes.payload);
    setNextDueIst(formatIstInputValue(detailRes.payload.due_at));
    setNextAuditorId(detailRes.payload.assigned_auditor_user_id ?? "");

    if (historyRes.kind === "ok") {
      setEvents(historyRes.payload.events);
    }
    if (reviewRes.kind === "ok") {
      setReviewWorkspace(reviewRes.payload);
    } else {
      setReviewWorkspace(null);
    }
    if (accountsRes.kind === "ok") {
      setAuditors(
        accountsRes.payload.items.filter((a) => a.status === "active"),
      );
    }
  }, [auditId]);

  useEffect(() => {
    if (ready) {
      void loadAll();
    }
  }, [loadAll, ready]);

  const handleReviseDeadline = async () => {
    if (!audit || deadlineBusy) {
      return;
    }
    const utcIso = parseIstInputToUtcIso(nextDueIst);
    if (!utcIso || !isFutureIstInput(nextDueIst)) {
      setDeadlineFormError("Enter a valid future deadline in IST.");
      return;
    }
    if (!deadlineReason.trim()) {
      setDeadlineFormError("A non-empty reason is required to revise a deadline.");
      return;
    }
    setDeadlineBusy(true);
    setDeadlineFormError(null);
    setActionError(null);

    const res = await reviseAuditDeadline(audit.audit_id, {
      due_at: utcIso,
      reason: deadlineReason.trim(),
    });
    setDeadlineBusy(false);

    if (res.kind === "ok") {
      setDeadlineOpen(false);
      setDeadlineReason("");
      setActionNotice("Audit deadline revised.");
      void loadAll();
      return;
    }
    setDeadlineFormError(res.message);
  };

  const handleReassignAuditor = async () => {
    if (!audit || reassignBusy) {
      return;
    }
    if (!nextAuditorId) {
      setReassignFormError("Select an active auditor.");
      return;
    }
    if (
      audit.assigned_dealer_user_id &&
      nextAuditorId === audit.assigned_dealer_user_id
    ) {
      setReassignFormError(
        "The assigned auditor cannot be the outlet's dealer.",
      );
      return;
    }
    if (!reassignReason.trim()) {
      setReassignFormError("A non-empty reason is required to reassign an auditor.");
      return;
    }
    setReassignBusy(true);
    setReassignFormError(null);
    setActionError(null);

    const res = await reassignAuditAuditor(audit.audit_id, {
      assigned_auditor_user_id: nextAuditorId,
      reason: reassignReason.trim(),
    });
    setReassignBusy(false);

    if (res.kind === "ok") {
      setReassignOpen(false);
      setReassignReason("");
      setActionNotice("Auditor reassigned.");
      void loadAll();
      return;
    }
    setReassignFormError(res.message);
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying administrator session" />
      </main>
    );
  }

  const handleSupersedeAudit = async () => {
    if (!audit || supersedeBusy) {
      return;
    }
    const utcDue = parseIstInputToUtcIso(supersedeDueIst);
    if (!utcDue || !isFutureIstInput(supersedeDueIst)) {
      setSupersedeError("Enter a valid future replacement deadline in IST.");
      return;
    }
    if (supersedeReason.trim().length < 5) {
      setSupersedeError("Provide a reason of at least 5 characters.");
      return;
    }
    setSupersedeBusy(true);
    setSupersedeError(null);
    const res = await supersedeUnscorableAudit({
      auditId: audit.audit_id,
      reason: supersedeReason.trim(),
      newDueAtUtc: utcDue,
      ifMatchRevision: audit.revision ?? 1,
      idempotencyKey: supersedeIdemKey,
    });
    setSupersedeBusy(false);
    if (res.kind === "ok") {
      setSupersedeOpen(false);
      setActionNotice(
        `Audit superseded. Linked replacement audit ${res.payload.replacement_audit_id} created.`,
      );
      router.push(`/admin/audits/${encodeURIComponent(res.payload.replacement_audit_id)}`);
      return;
    }
    setSupersedeError(res.message);
    if (res.kind === "http_error" && (res.category === "stale_revision" || res.category === "idempotency_conflict")) {
      void loadAll();
    }
  };

  return (
    <AppShell
      title={audit ? `Audit Oversight — ${audit.outlet_name}` : "Audit Oversight"}
      subtitle={
        audit
          ? `${audit.audit_id} · Checklist ${audit.checklist_id} v${audit.checklist_version}`
          : undefined
      }
      breadcrumbs={[
        { label: "Overview", href: "/admin" },
        { label: "Audits", href: "/admin/audits" },
        { label: auditId },
      ]}
      actions={
        audit ? (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setDeadlineFormError(null);
                setNextDueIst(formatIstInputValue(audit.due_at));
                setDeadlineOpen(true);
              }}
              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <Calendar size={16} weight="bold" aria-hidden="true" />
              <span>Revise Deadline</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setReassignFormError(null);
                setNextAuditorId(audit.assigned_auditor_user_id ?? "");
                setReassignOpen(true);
              }}
              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <UserSwitch size={16} weight="bold" aria-hidden="true" />
              <span>Reassign Auditor</span>
            </button>
          </div>
        ) : undefined
      }
    >
      {loading && <WorkspaceSkeleton label="Loading audit oversight" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load audit"
          message={error}
          onRetry={() => void loadAll()}
        />
      )}

      {!loading && !error && audit && (
        <div className="space-y-6">
          {actionError && (
            <ErrorAlert title="Action failed" message={actionError} />
          )}
          {actionNotice && (
            <p
              role="status"
              className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-950"
            >
              {actionNotice}
            </p>
          )}

          {/* Status & Summary */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-4">
              <div className="flex flex-wrap items-center gap-2">
                <AuditStatusBadge status={audit.status} />
                {isAuditOverdue(audit) && <OverdueBadge />}
              </div>
              <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600">
                <Eye size={14} weight="bold" aria-hidden="true" />
                <span>Admin Read-Only Oversight</span>
              </span>
            </div>

            <dl className="mt-4 grid grid-cols-1 gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="font-medium text-slate-500">Assigned Auditor</dt>
                <dd className="mt-1 text-sm font-medium text-slate-900">
                  {audit.assigned_auditor_name ??
                    audit.assigned_auditor_user_id ??
                    "Unassigned"}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Dealer</dt>
                <dd className="mt-1 text-sm font-medium text-slate-900">
                  {audit.assigned_dealer_name ??
                    audit.assigned_dealer_user_id ??
                    "Unassigned"}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">Audit Deadline</dt>
                <dd className="mt-1 font-mono text-slate-800 tabular-nums">
                  {formatIstDateTime(audit.due_at)}
                </dd>
              </div>
              <div>
                <dt className="font-medium text-slate-500">
                  Active Retake Deadline
                </dt>
                <dd className="mt-1 font-mono text-slate-800 tabular-nums">
                  {audit.active_retake_due_at
                    ? formatIstDateTime(audit.active_retake_due_at)
                    : "No active retake"}
                </dd>
              </div>
            </dl>
          </section>

          {/* Read-only Review Oversight */}
          <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                Evidence & Findings Oversight
              </h2>
              <span className="inline-flex items-center gap-1 text-xs text-slate-500">
                <Lock size={13} weight="bold" aria-hidden="true" />
                <span>Only the assigned auditor records decisions or retakes</span>
              </span>
            </div>

            {!reviewWorkspace ||
            reviewWorkspace.rules.every(
              (r) =>
                r.current_evidence.length === 0 &&
                !r.na_request &&
                !r.current_decision,
            ) ? (
              <div className="rounded-lg border border-slate-200 bg-white p-5 text-sm text-slate-600">
                No evidence submissions have been finalized for review yet.
                Frozen checklist snapshot rules are shown below.
              </div>
            ) : (
              <div className="space-y-4">
                {reviewWorkspace.rules.map((entry) => (
                  <article
                    key={entry.rule.rule_id}
                    className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold text-slate-900">
                          {entry.rule.title}
                        </h3>
                        <p className="font-mono text-xs text-slate-500">
                          {entry.rule.rule_id}
                        </p>
                      </div>
                      <FinalOutcomeBadge
                        outcome={entry.current_decision?.final_outcome ?? null}
                      />
                    </div>

                    {entry.current_evidence.length > 0 && (
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                        {entry.current_evidence.map((ev) => (
                          <div key={ev.evidence_id} className="space-y-1">
                            <PrivateImage
                              kind="evidence"
                              id={ev.evidence_id}
                              privateUrl={ev.private_url}
                              alt={`Submitted evidence ${ev.evidence_id} for ${entry.rule.title}`}
                              className="max-h-44 w-full rounded object-contain"
                            />
                            <p className="font-mono text-[11px] text-slate-500">
                              {ev.evidence_id}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}

                    {entry.finding && (
                      <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-slate-800">
                            Advisory AI:
                          </span>
                          <StatusBadge
                            tone="info"
                            label={entry.finding.processing_status}
                          />
                          {entry.finding.proposed_outcome && (
                            <StatusBadge
                              tone="neutral"
                              label={`Proposed: ${entry.finding.proposed_outcome}`}
                            />
                          )}
                        </div>
                        <p className="mt-1 text-slate-700">
                          {entry.finding.observation}
                        </p>
                      </div>
                    )}

                    {entry.current_decision?.reason && (
                      <p className="text-xs text-slate-700">
                        <span className="font-semibold">Human decision note: </span>
                        {entry.current_decision.reason}
                      </p>
                    )}
                  </article>
                ))}
              </div>
            )}
          </section>

          {/* Frozen Checklist Snapshot */}
          <section className="space-y-3">
            <h2 className="text-base font-semibold text-slate-900">
              Frozen Checklist Snapshot ({audit.rules.length}{" "}
              {audit.rules.length === 1 ? "rule" : "rules"})
            </h2>
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {audit.rules.map((rule, idx) => (
                <ChecklistRuleCard key={rule.rule_id} rule={rule} index={idx} />
              ))}
            </div>
          </section>

          {/* Reports & Jobs (Read-Only Oversight) */}
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                Reports, Jobs & Replacement Controls
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <Link
                  href={`/tasks?audit_id=${encodeURIComponent(audit.audit_id)}`}
                  className="inline-flex min-h-[36px] items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  View Corrective Tasks
                </Link>
                {audit.lifecycle_version === "v3" &&
                  audit.status !== "closed" &&
                  audit.status !== "superseded" &&
                  audit.status !== "correction_open" &&
                  audit.status !== "review_completed" && (
                    <button
                      type="button"
                      onClick={() => {
                        setSupersedeError(null);
                        setSupersedeIdemKey(createIdempotencyKey("sup"));
                        setSupersedeOpen(true);
                      }}
                      className="inline-flex min-h-[36px] items-center gap-1.5 rounded-md border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-950 hover:bg-amber-100"
                    >
                      <Swap size={14} weight="bold" aria-hidden="true" />
                      <span>Replace Unscorable (T=0)</span>
                    </button>
                  )}
              </div>
            </div>
            <AuditReportsPanel
              auditId={audit.audit_id}
              role="ADMIN"
              auditStatus={audit.status}
            />
            <AuditJobsPanel auditId={audit.audit_id} />
          </div>

          {/* Chronological Audit History */}
          <section className="space-y-3">
            <h2 className="text-base font-semibold text-slate-900">
              Chronological Audit History
            </h2>
            {events.length === 0 ? (
              <p className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-600">
                No audit history events recorded yet.
              </p>
            ) : (
              <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white shadow-xs">
                {events.map((evt) => (
                  <li
                    key={evt.event_id}
                    className="flex flex-col gap-1.5 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge
                          tone="neutral"
                          label={evt.event_type.replace(/_/g, " ")}
                        />
                        <span className="text-xs font-medium text-slate-700">
                          {evt.actor_name ?? evt.actor_user_id ?? "System"} (
                          {evt.actor_role})
                        </span>
                      </div>
                      {evt.summary && (
                        <p className="text-sm text-slate-700">{evt.summary}</p>
                      )}
                    </div>
                    <time
                      dateTime={evt.created_at}
                      className="shrink-0 font-mono text-xs text-slate-500 tabular-nums"
                    >
                      {formatIstDateTime(evt.created_at)}
                    </time>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}

      {/* Revise Deadline Dialog */}
      <ConfirmDialog
        open={deadlineOpen}
        title="Revise audit deadline"
        description="Enter a new future deadline in IST (Asia/Kolkata) and provide an audit-trail reason."
        confirmLabel="Save Deadline"
        busy={deadlineBusy}
        onConfirm={() => void handleReviseDeadline()}
        onCancel={() => {
          if (!deadlineBusy) {
            setDeadlineOpen(false);
          }
        }}
      >
        <div className="space-y-3">
          {deadlineFormError && (
            <ErrorAlert
              title="Invalid deadline revision"
              message={deadlineFormError}
            />
          )}
          <FormField
            id="revise-due-ist"
            label="New deadline — IST (Asia/Kolkata)"
            required
          >
            <input
              id="revise-due-ist"
              type="datetime-local"
              value={nextDueIst}
              onChange={(e) => setNextDueIst(e.target.value)}
              disabled={deadlineBusy}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <FormField id="revise-due-reason" label="Reason" required>
            <textarea
              id="revise-due-reason"
              rows={2}
              value={deadlineReason}
              onChange={(e) => setDeadlineReason(e.target.value)}
              placeholder="Holiday store closure extension"
              disabled={deadlineBusy}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
        </div>
      </ConfirmDialog>

      {/* Reassign Auditor Dialog */}
      <ConfirmDialog
        open={reassignOpen}
        title="Reassign auditor"
        description="Reassigning immediately revokes the previous auditor's access to this audit."
        confirmLabel="Reassign Auditor"
        busy={reassignBusy}
        onConfirm={() => void handleReassignAuditor()}
        onCancel={() => {
          if (!reassignBusy) {
            setReassignOpen(false);
          }
        }}
      >
        <div className="space-y-3">
          {reassignFormError && (
            <ErrorAlert
              title="Invalid auditor reassignment"
              message={reassignFormError}
            />
          )}
          <FormField id="reassign-auditor-select" label="New auditor" required>
            <select
              id="reassign-auditor-select"
              value={nextAuditorId}
              onChange={(e) => setNextAuditorId(e.target.value)}
              disabled={reassignBusy}
              className={INPUT_BASE_CLASS}
            >
              <option value="">Select active auditor...</option>
              {auditors
                .filter(
                  (a) =>
                    !audit?.assigned_dealer_user_id ||
                    a.user_id !== audit.assigned_dealer_user_id,
                )
                .map((a) => (
                  <option key={a.user_id} value={a.user_id}>
                    {a.full_name} ({a.email})
                  </option>
                ))}
            </select>
          </FormField>
          <FormField id="reassign-reason" label="Reason" required>
            <textarea
              id="reassign-reason"
              rows={2}
              value={reassignReason}
              onChange={(e) => setReassignReason(e.target.value)}
              placeholder="Regional auditor coverage rebalancing"
              disabled={reassignBusy}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
        </div>
      </ConfirmDialog>

      {/* Replace Unscorable (T=0) Audit Dialog */}
      <ConfirmDialog
        open={supersedeOpen}
        title="Replace unscorable (T=0) audit"
        description="Marks this audit as superseded and atomically creates a linked replacement v3 audit. Scorable audits (T > 0) are rejected by the server."
        confirmLabel="Supersede & Replace"
        tone="danger"
        busy={supersedeBusy}
        onConfirm={() => void handleSupersedeAudit()}
        onCancel={() => {
          if (!supersedeBusy) {
            setSupersedeOpen(false);
          }
        }}
      >
        <div className="space-y-3">
          {supersedeError && (
            <ErrorAlert title="Unable to supersede audit" message={supersedeError} />
          )}
          <FormField
            id="supersede-due-ist"
            label="Replacement deadline — IST (Asia/Kolkata)"
            required
          >
            <input
              id="supersede-due-ist"
              type="datetime-local"
              value={supersedeDueIst}
              onChange={(e) => {
                setSupersedeDueIst(e.target.value);
                setSupersedeIdemKey(createIdempotencyKey("sup"));
              }}
              disabled={supersedeBusy}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <FormField id="supersede-reason" label="Replacement reason" required>
            <textarea
              id="supersede-reason"
              rows={2}
              value={supersedeReason}
              onChange={(e) => {
                setSupersedeReason(e.target.value);
                setSupersedeIdemKey(createIdempotencyKey("sup"));
              }}
              placeholder="All checklist items approved N/A (T=0 unscorable)"
              disabled={supersedeBusy}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
        </div>
      </ConfirmDialog>
    </AppShell>
  );
}
