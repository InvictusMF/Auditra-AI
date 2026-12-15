"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  Camera,
  CheckCircle,
  ClipboardText,
  Warning,
} from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { AuditStatusBadge, OverdueBadge } from "@/components/ui/StatusBadge";
import { listAudits } from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type { AuditSummaryDto, PaginatedResponse } from "@/lib/contracts-b2";
import { formatIstDateTime, isAuditOverdue } from "@/lib/datetime";

function getDealerCtaLabel(status: AuditSummaryDto["status"]): string {
  if (status === "retake_requested") {
    return "Respond to Retake";
  }
  if (status === "assigned") {
    return "Start Audit";
  }
  if (status === "in_progress") {
    return "Continue Draft";
  }
  if (status === "review_completed") {
    return "View Approved Results";
  }
  return "View Submission";
}

function AuditCard({ audit }: { audit: AuditSummaryDto }) {
  const overdue = isAuditOverdue(audit);
  const activeDeadline = audit.active_retake_due_at ?? audit.due_at;
  const isRetake = audit.status === "retake_requested";

  return (
    <article
      className={`rounded-lg border bg-white p-4 shadow-xs transition-colors sm:p-5 ${
        isRetake ? "border-amber-300" : "border-slate-200"
      }`}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <AuditStatusBadge status={audit.status} />
            {overdue && <OverdueBadge />}
            {isRetake && (
              <span className="text-xs font-semibold text-amber-900">
                Action required
              </span>
            )}
          </div>
          <h3 className="text-base font-semibold text-slate-900">
            {audit.outlet_name}
          </h3>
          <p className="text-xs text-slate-600">
            {audit.checklist_title ?? audit.checklist_id} · v
            {audit.checklist_version} ·{" "}
            <span className="font-mono">{audit.audit_id}</span>
          </p>
        </div>

        <Link
          href={`/dealer/audits/${encodeURIComponent(audit.audit_id)}`}
          className={`inline-flex min-h-[42px] shrink-0 items-center justify-center gap-1.5 rounded-md px-4 py-2 text-sm font-medium transition-colors ${
            isRetake || audit.status === "assigned" || audit.status === "in_progress"
              ? "bg-blue-600 text-white hover:bg-blue-700"
              : "border border-slate-300 bg-white text-slate-800 hover:bg-slate-50"
          }`}
        >
          <span>{getDealerCtaLabel(audit.status)}</span>
          <ArrowRight size={15} weight="bold" aria-hidden="true" />
        </Link>
      </div>

      <dl className="mt-4 grid grid-cols-1 gap-2 border-t border-slate-100 pt-3 text-xs sm:grid-cols-3">
        <div>
          <dt className="font-medium text-slate-500">
            {isRetake ? "Retake Deadline" : "Due Deadline"}
          </dt>
          <dd
            className={`mt-0.5 font-mono tabular-nums ${
              overdue ? "font-semibold text-rose-700" : "text-slate-800"
            }`}
          >
            {formatIstDateTime(activeDeadline)}
          </dd>
        </div>
        <div>
          <dt className="font-medium text-slate-500">Progress</dt>
          <dd className="mt-0.5 font-mono text-slate-800 tabular-nums">
            {audit.ready_rules !== null && audit.total_rules !== null
              ? `${audit.ready_rules}/${audit.total_rules} rules ready`
              : "Open audit to inspect rules"}
          </dd>
        </div>
        <div>
          <dt className="font-medium text-slate-500">Submission Version</dt>
          <dd className="mt-0.5 font-mono text-slate-800 tabular-nums">
            {audit.latest_submission_version
              ? `v${audit.latest_submission_version}`
              : "Not submitted"}
          </dd>
        </div>
      </dl>
    </article>
  );
}

export default function DealerDashboardPage() {
  const { ready, account } = useRoleGuard(["DEALER"]);

  const [page, setPage] = useState(1);
  const [data, setData] = useState<PaginatedResponse<AuditSummaryDto> | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAudits = useCallback(async () => {
    setLoading(true);
    setError(null);
    const res = await listAudits({ page, page_size: 20 });
    setLoading(false);
    if (res.kind === "ok") {
      setData(res.payload);
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 401) {
      return;
    }
    setError(res.message);
  }, [page]);

  useEffect(() => {
    if (ready) {
      void loadAudits();
    }
  }, [loadAudits, ready]);

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-5xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying dealer session" />
      </main>
    );
  }

  const items = data?.items ?? [];
  const openRetakes = items.filter((a) => a.status === "retake_requested");
  const activeWork = items.filter(
    (a) => a.status === "assigned" || a.status === "in_progress",
  );
  const submittedWork = items.filter(
    (a) =>
      a.status === "submitted" ||
      a.status === "in_review" ||
      a.status === "resubmitted",
  );
  const completedHistory = items.filter((a) => a.status === "review_completed");

  return (
    <AppShell
      title="My Audits"
      subtitle={
        account.outlet_name
          ? `${account.outlet_name} — Upload rule photographs, save drafts, and respond to auditor retakes.`
          : "Assigned compliance audits for your outlet."
      }
      breadcrumbs={[{ label: "My Audits" }]}
    >
      {loading && <WorkspaceSkeleton label="Loading assigned audits" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load your audits"
          message={error}
          onRetry={() => void loadAudits()}
        />
      )}

      {!loading && !error && data && items.length === 0 && (
        <EmptyState
          title="No audits assigned yet"
          description="When an administrator assigns a compliance audit to your outlet, it will appear here with its deadline and required views."
          icon={<Camera size={22} weight="bold" aria-hidden="true" />}
        />
      )}

      {!loading && !error && data && items.length > 0 && (
        <div className="space-y-8">
          {openRetakes.length > 0 && (
            <section aria-labelledby="retakes-heading" className="space-y-3">
              <div className="flex items-center gap-2">
                <Warning
                  size={18}
                  weight="bold"
                  aria-hidden="true"
                  className="text-amber-700"
                />
                <h2
                  id="retakes-heading"
                  className="text-base font-semibold text-slate-900"
                >
                  Open Retake Requests ({openRetakes.length})
                </h2>
              </div>
              <div className="space-y-3">
                {openRetakes.map((audit) => (
                  <AuditCard key={audit.audit_id} audit={audit} />
                ))}
              </div>
            </section>
          )}

          <section aria-labelledby="active-audits-heading" className="space-y-3">
            <div className="flex items-center gap-2">
              <Camera
                size={18}
                weight="bold"
                aria-hidden="true"
                className="text-blue-600"
              />
              <h2
                id="active-audits-heading"
                className="text-base font-semibold text-slate-900"
              >
                Active Assignments ({activeWork.length})
              </h2>
            </div>
            {activeWork.length === 0 ? (
              <p className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-600">
                No pending active assignments right now.
              </p>
            ) : (
              <div className="space-y-3">
                {activeWork.map((audit) => (
                  <AuditCard key={audit.audit_id} audit={audit} />
                ))}
              </div>
            )}
          </section>

          {submittedWork.length > 0 && (
            <section aria-labelledby="submitted-heading" className="space-y-3">
              <div className="flex items-center gap-2">
                <ClipboardText
                  size={18}
                  weight="bold"
                  aria-hidden="true"
                  className="text-indigo-700"
                />
                <h2
                  id="submitted-heading"
                  className="text-base font-semibold text-slate-900"
                >
                  Submitted & In Review ({submittedWork.length})
                </h2>
              </div>
              <div className="space-y-3">
                {submittedWork.map((audit) => (
                  <AuditCard key={audit.audit_id} audit={audit} />
                ))}
              </div>
            </section>
          )}

          {completedHistory.length > 0 && (
            <section aria-labelledby="completed-heading" className="space-y-3">
              <div className="flex items-center gap-2">
                <CheckCircle
                  size={18}
                  weight="bold"
                  aria-hidden="true"
                  className="text-emerald-700"
                />
                <h2
                  id="completed-heading"
                  className="text-base font-semibold text-slate-900"
                >
                  Completed Audits ({completedHistory.length})
                </h2>
              </div>
              <div className="space-y-3">
                {completedHistory.map((audit) => (
                  <AuditCard key={audit.audit_id} audit={audit} />
                ))}
              </div>
            </section>
          )}

          {data.total_pages > 1 && (
            <div className="flex items-center justify-between border-t border-slate-200 pt-4 text-xs text-slate-600">
              <span>
                Page {data.page} of {data.total_pages} · {data.total} total audits
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => p - 1)}
                  className="min-h-[38px] rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium disabled:opacity-50"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= data.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                  className="min-h-[38px] rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium disabled:opacity-50"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </AppShell>
  );
}
