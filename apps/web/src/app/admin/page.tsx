"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  ClipboardText,
  Clock,
  Storefront,
  Users,
  Warning,
} from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { getAdminOverview } from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type { AdminOverview } from "@/lib/contracts-b2";
import { formatIstDateTime } from "@/lib/datetime";

export default function AdminOverviewPage() {
  const { ready, account } = useRoleGuard(["ADMIN"]);
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<{
    message: string;
    detail?: string | null;
    requestId?: string | null;
  } | null>(null);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    const res = await getAdminOverview();
    setLoading(false);
    if (res.kind === "ok") {
      setOverview(res.payload);
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 401) {
      return;
    }
    setError({
      message: res.message,
      detail: res.kind === "http_error" ? res.detail : null,
      requestId: res.kind === "http_error" ? res.requestId : null,
    });
  }, []);

  useEffect(() => {
    if (ready) {
      void loadOverview();
    }
  }, [loadOverview, ready]);

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying administrator session" />
      </main>
    );
  }

  return (
    <AppShell
      title="Administrator Overview"
      subtitle="Live operational counts across outlets, assignments, pending submissions, reviews, and overdue deadlines."
      breadcrumbs={[{ label: "Overview" }]}
      actions={
        <Link
          href="/admin/audits"
          className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
        >
          <ClipboardText size={16} weight="bold" aria-hidden="true" />
          <span>Manage Audits</span>
        </Link>
      }
    >
      {loading && <WorkspaceSkeleton label="Loading admin overview" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load administrator overview"
          message={error.message}
          detail={error.detail}
          requestId={error.requestId}
          onRetry={() => void loadOverview()}
        />
      )}

      {!loading && !error && overview && (
        <div className="space-y-6">
          <section aria-label="Operational metrics">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Link
                href="/admin/outlets"
                className="group rounded-lg border border-slate-200 bg-white p-4 shadow-xs transition-colors hover:border-blue-300"
              >
                <div className="flex items-center justify-between text-xs font-medium text-slate-600">
                  <span>Active Outlets</span>
                  <Storefront size={16} weight="bold" aria-hidden="true" className="text-slate-400 group-hover:text-blue-600" />
                </div>
                <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">
                  {overview.total_outlets}
                </p>
                <p className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-blue-700">
                  <span>View outlets</span>
                  <ArrowRight size={12} weight="bold" aria-hidden="true" />
                </p>
              </Link>

              <Link
                href="/admin/audits"
                className="group rounded-lg border border-slate-200 bg-white p-4 shadow-xs transition-colors hover:border-blue-300"
              >
                <div className="flex items-center justify-between text-xs font-medium text-slate-600">
                  <span>Assigned Audits</span>
                  <ClipboardText size={16} weight="bold" aria-hidden="true" className="text-slate-400 group-hover:text-blue-600" />
                </div>
                <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">
                  {overview.total_assigned_audits}
                </p>
                <p className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-blue-700">
                  <span>All audits</span>
                  <ArrowRight size={12} weight="bold" aria-hidden="true" />
                </p>
              </Link>

              <Link
                href="/admin/audits?status=assigned"
                className="group rounded-lg border border-slate-200 bg-white p-4 shadow-xs transition-colors hover:border-blue-300"
              >
                <div className="flex items-center justify-between text-xs font-medium text-slate-600">
                  <span>Pending Submissions</span>
                  <Clock size={16} weight="bold" aria-hidden="true" className="text-slate-400 group-hover:text-blue-600" />
                </div>
                <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">
                  {overview.pending_submissions}
                </p>
                <p className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-blue-700">
                  <span>Filter assigned</span>
                  <ArrowRight size={12} weight="bold" aria-hidden="true" />
                </p>
              </Link>

              <Link
                href="/admin/audits?status=submitted"
                className="group rounded-lg border border-slate-200 bg-white p-4 shadow-xs transition-colors hover:border-blue-300"
              >
                <div className="flex items-center justify-between text-xs font-medium text-slate-600">
                  <span>Awaiting Review</span>
                  <Users size={16} weight="bold" aria-hidden="true" className="text-slate-400 group-hover:text-blue-600" />
                </div>
                <p className="mt-2 font-mono text-2xl font-semibold text-slate-900 tabular-nums">
                  {overview.awaiting_review}
                </p>
                <p className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-blue-700">
                  <span>Filter submitted</span>
                  <ArrowRight size={12} weight="bold" aria-hidden="true" />
                </p>
              </Link>

              <Link
                href="/admin/audits?overdue_only=true"
                className={`group rounded-lg border p-4 shadow-xs transition-colors ${
                  overview.overdue_audits > 0
                    ? "border-rose-200 bg-rose-50/40 hover:border-rose-300"
                    : "border-slate-200 bg-white hover:border-blue-300"
                }`}
              >
                <div className="flex items-center justify-between text-xs font-medium text-slate-700">
                  <span>Overdue Audits</span>
                  <Warning
                    size={16}
                    weight="bold"
                    aria-hidden="true"
                    className={
                      overview.overdue_audits > 0
                        ? "text-rose-700"
                        : "text-slate-400"
                    }
                  />
                </div>
                <p
                  className={`mt-2 font-mono text-2xl font-semibold tabular-nums ${
                    overview.overdue_audits > 0
                      ? "text-rose-800"
                      : "text-slate-900"
                  }`}
                >
                  {overview.overdue_audits}
                </p>
                <p className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-blue-700">
                  <span>Inspect overdue</span>
                  <ArrowRight size={12} weight="bold" aria-hidden="true" />
                </p>
              </Link>
            </div>
          </section>

          <section aria-labelledby="recent-activity-heading" className="space-y-3">
            <div className="flex items-center justify-between">
              <h2
                id="recent-activity-heading"
                className="text-base font-semibold text-slate-900"
              >
                Recent Activity
              </h2>
              <Link
                href="/admin/audits"
                className="text-xs font-medium text-blue-700 hover:underline"
              >
                View all audits
              </Link>
            </div>

            {overview.recent_activity.length === 0 ? (
              <EmptyState
                title="No audit activity recorded yet"
                description="Provision accounts, create an outlet, publish a checklist, and assign your first audit to see activity events here."
                action={
                  <Link
                    href="/admin/accounts"
                    className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
                  >
                    Provision Accounts
                  </Link>
                }
              />
            ) : (
              <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white shadow-xs">
                {overview.recent_activity.map((event) => (
                  <li
                    key={event.event_id}
                    className="flex flex-col gap-2 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0 space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge
                          tone="neutral"
                          label={event.event_type.replace(/_/g, " ")}
                        />
                        <Link
                          href={`/admin/audits/${encodeURIComponent(event.audit_id)}`}
                          className="font-mono text-xs font-semibold text-blue-700 hover:underline"
                        >
                          {event.audit_id}
                        </Link>
                      </div>
                      <p className="text-sm text-slate-700">
                        {event.summary ??
                          `${event.actor_name ?? event.actor_user_id ?? "System"} (${event.actor_role})`}
                      </p>
                    </div>
                    <time
                      dateTime={event.created_at}
                      className="shrink-0 font-mono text-xs text-slate-500 tabular-nums"
                    >
                      {formatIstDateTime(event.created_at)}
                    </time>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </AppShell>
  );
}
