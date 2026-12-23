"use client";

import { useCallback, useEffect, useId, useState } from "react";
import Link from "next/link";
import { ArrowRight, ClipboardText, MagnifyingGlass } from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  AuditStatusBadge,
  OverdueBadge,
  StatusBadge,
} from "@/components/ui/StatusBadge";
import { listAudits } from "@/lib/api";
import { sortAuditorQueue } from "@/lib/audit-b3-helpers";
import { useRoleGuard } from "@/lib/auth-context";
import type {
  AuditStatus,
  AuditSummaryDto,
  PaginatedResponse,
} from "@/lib/contracts-b2";
import { formatIstDateTime, isAuditOverdue } from "@/lib/datetime";

export default function AuditorDashboardPage() {
  const { ready, account } = useRoleGuard(["AUDITOR"]);

  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<AuditStatus | "">("");
  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState<"deadline_asc" | "status">("deadline_asc");

  const [data, setData] = useState<PaginatedResponse<AuditSummaryDto> | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const searchId = useId();
  const statusId = useId();
  const sortId = useId();

  const loadAudits = useCallback(async () => {
    setLoading(true);
    setError(null);
    const res = await listAudits({
      page,
      page_size: 20,
      status: statusFilter,
      search: search.trim() || undefined,
    });
    setLoading(false);
    if (res.kind === "ok") {
      setData(res.payload);
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 401) {
      return;
    }
    setError(res.message);
  }, [page, search, statusFilter]);

  useEffect(() => {
    if (ready) {
      void loadAudits();
    }
  }, [loadAudits, ready]);

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying auditor session" />
      </main>
    );
  }

  const sortedItems =
    sortBy === "status"
      ? [...(data?.items ?? [])].sort((a, b) => a.status.localeCompare(b.status))
      : sortAuditorQueue(data?.items ?? []);

  const pendingReviews = sortedItems.filter(
    (a) =>
      a.status === "submitted" ||
      a.status === "in_review" ||
      a.status === "resubmitted",
  );
  const otherAssigned = sortedItems.filter(
    (a) =>
      a.status !== "submitted" &&
      a.status !== "in_review" &&
      a.status !== "resubmitted" &&
      a.status !== "review_completed" &&
      a.status !== "closed" &&
      a.status !== "superseded",
  );
  const completedReviews = sortedItems.filter(
    (a) =>
      a.status === "review_completed" ||
      a.status === "closed" ||
      a.status === "superseded",
  );

  const renderAuditRow = (audit: AuditSummaryDto) => {
    const overdue = isAuditOverdue(audit);
    const canReview =
      audit.status === "submitted" ||
      audit.status === "in_review" ||
      audit.status === "resubmitted";

    return (
      <article
        key={audit.audit_id}
        className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:flex-row sm:items-center sm:justify-between sm:p-5"
      >
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <AuditStatusBadge status={audit.status} />
            {overdue && <OverdueBadge />}
            {audit.status === "resubmitted" && (
              <StatusBadge
                tone="warning"
                label={`Retake Response · v${audit.latest_submission_version ?? 2}`}
              />
            )}
          </div>
          <h3 className="text-base font-semibold text-slate-900">
            {audit.outlet_name}
          </h3>
          <p className="text-xs text-slate-600">
            {audit.checklist_title ?? audit.checklist_id} v
            {audit.checklist_version} ·{" "}
            <span className="font-mono">{audit.audit_id}</span>
          </p>
          <p className="font-mono text-xs text-slate-500 tabular-nums">
            Deadline: {formatIstDateTime(audit.active_retake_due_at ?? audit.due_at)}
          </p>
        </div>

        <Link
          href={`/auditor/audits/${encodeURIComponent(audit.audit_id)}`}
          className={`inline-flex min-h-[42px] shrink-0 items-center justify-center gap-1.5 rounded-md px-4 py-2 text-sm font-medium transition-colors ${
            canReview
              ? "bg-blue-600 text-white hover:bg-blue-700"
              : "border border-slate-300 bg-white text-slate-800 hover:bg-slate-50"
          }`}
        >
          <span>
            {canReview
              ? "Open Review"
              : audit.status === "review_completed"
                ? "View Completed Review"
                : "Inspect Assignment"}
          </span>
          <ArrowRight size={15} weight="bold" aria-hidden="true" />
        </Link>
      </article>
    );
  };

  return (
    <AppShell
      title="Assigned Reviews"
      subtitle="Inspect submitted outlet evidence, advisory AI findings, and record independent human compliance decisions."
      breadcrumbs={[{ label: "Assigned Reviews" }]}
    >
      <section
        aria-label="Filter assigned audits"
        className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:grid-cols-12"
      >
        <div className="sm:col-span-6">
          <FormField id={searchId} label="Search outlet or audit ID">
            <div className="relative">
              <MagnifyingGlass
                size={16}
                weight="bold"
                aria-hidden="true"
                className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400"
              />
              <input
                id={searchId}
                type="search"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setPage(1);
                }}
                placeholder="Search by outlet or audit ID..."
                className={`${INPUT_BASE_CLASS} pl-9`}
              />
            </div>
          </FormField>
        </div>

        <div className="sm:col-span-3">
          <FormField id={statusId} label="Status">
            <select
              id={statusId}
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as AuditStatus | "");
                setPage(1);
              }}
              className={INPUT_BASE_CLASS}
            >
              <option value="">All statuses</option>
              <option value="submitted">Submitted</option>
              <option value="in_review">In Review</option>
              <option value="resubmitted">Resubmitted</option>
              <option value="retake_requested">Retake Requested</option>
              <option value="review_completed">Review Completed</option>
            </select>
          </FormField>
        </div>

        <div className="sm:col-span-3">
          <FormField id={sortId} label="Sort order">
            <select
              id={sortId}
              value={sortBy}
              onChange={(e) =>
                setSortBy(e.target.value as "deadline_asc" | "status")
              }
              className={INPUT_BASE_CLASS}
            >
              <option value="deadline_asc">Earliest deadline first</option>
              <option value="status">By status</option>
            </select>
          </FormField>
        </div>
      </section>

      {loading && <WorkspaceSkeleton label="Loading assigned reviews" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load assigned audits"
          message={error}
          onRetry={() => void loadAudits()}
        />
      )}

      {!loading && !error && data && sortedItems.length === 0 && (
        <EmptyState
          title="No assigned audits match"
          description="Either no audits are currently assigned to your auditor account, or your active filters returned no matches."
          icon={<ClipboardText size={22} weight="bold" aria-hidden="true" />}
        />
      )}

      {!loading && !error && data && sortedItems.length > 0 && (
        <div className="space-y-8">
          <section className="space-y-3">
            <h2 className="text-base font-semibold text-slate-900">
              Pending Reviews & Resubmissions ({pendingReviews.length})
            </h2>
            {pendingReviews.length === 0 ? (
              <p className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-600">
                No pending submissions awaiting your review right now.
              </p>
            ) : (
              <div className="space-y-3">
                {pendingReviews.map(renderAuditRow)}
              </div>
            )}
          </section>

          {otherAssigned.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-base font-semibold text-slate-900">
                Awaiting Dealer Submission / Retake ({otherAssigned.length})
              </h2>
              <div className="space-y-3">{otherAssigned.map(renderAuditRow)}</div>
            </section>
          )}

          {completedReviews.length > 0 && (
            <section className="space-y-3">
              <h2 className="text-base font-semibold text-slate-900">
                Completed Review History ({completedReviews.length})
              </h2>
              <div className="space-y-3">
                {completedReviews.map(renderAuditRow)}
              </div>
            </section>
          )}

          {data.total_pages > 1 && (
            <div className="flex items-center justify-between border-t border-slate-200 pt-4 text-xs text-slate-600">
              <span>
                Page {data.page} of {data.total_pages} · {data.total} total
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => p - 1)}
                  className="min-h-[38px] rounded-md border border-slate-300 bg-white px-3 py-1.5 disabled:opacity-50"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= data.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                  className="min-h-[38px] rounded-md border border-slate-300 bg-white px-3 py-1.5 disabled:opacity-50"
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
