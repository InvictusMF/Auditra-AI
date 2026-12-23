"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowRight, CheckSquareOffset } from "@phosphor-icons/react";
import { listCorrectiveTasks } from "@/lib/api-b3";
import { isTaskOverdue, sortCorrectiveTasks } from "@/lib/audit-b3-helpers";
import { useRoleGuard } from "@/lib/auth-context";
import type { CorrectiveTaskDto } from "@/lib/contracts-b3";
import { formatIstDateTime } from "@/lib/datetime";
import { AppShell } from "@/components/shell/AppShell";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  CorrectiveTaskStatusBadge,
  OverdueBadge,
  SeverityBadge,
} from "@/components/ui/StatusBadge";

const ALL_ROLES = ["ADMIN", "AUDITOR", "DEALER"] as const;

function TasksPageContent() {
  const { ready, account } = useRoleGuard(ALL_ROLES);
  const searchParams = useSearchParams();
  const auditFilter = searchParams.get("audit_id") ?? "";
  const [statusFilter, setStatusFilter] = useState(searchParams.get("status") ?? "");
  const [tasks, setTasks] = useState<CorrectiveTaskDto[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadTasks = useCallback(
    async (signal?: AbortSignal) => {
      const res = await listCorrectiveTasks(
        {
          audit_id: auditFilter || undefined,
          status: statusFilter || undefined,
        },
        { signal },
      );
      if (signal?.aborted) {
        return;
      }
      if (res.kind === "ok") {
        setTasks(sortCorrectiveTasks(res.payload));
        setError(null);
      } else if (!(res.kind === "network_error" && res.aborted)) {
        setError(res.message);
      }
    },
    [auditFilter, statusFilter],
  );

  useEffect(() => {
    if (!ready) {
      return;
    }
    const controller = new AbortController();
    void loadTasks(controller.signal);
    return () => controller.abort();
  }, [loadTasks, ready]);

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Loading corrective tasks" />
      </main>
    );
  }

  return (
    <AppShell
      title={
        account.role === "DEALER"
          ? "My Corrective Actions"
          : account.role === "AUDITOR"
            ? "Proof Verification Queue"
            : "Corrective Tasks (Read-Only Oversight)"
      }
      subtitle={
        account.role === "DEALER"
          ? "Upload fresh corrective proof photographs for failed baseline items and track auditor verification."
          : account.role === "AUDITOR"
            ? "Inspect dealer after-fix proofs side-by-side against original baseline failures and record accept/reject decisions."
            : "Read-only oversight across corrective tasks. Proof acceptance and rejection belong exclusively to assigned auditors."
      }
      breadcrumbs={[{ label: "Corrective Tasks" }]}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
            <span>Status</span>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="min-h-[38px] rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
            >
              <option value="">All statuses</option>
              <option value="awaiting_verification">Awaiting Verification</option>
              <option value="open">Open</option>
              <option value="in_progress">In Progress</option>
              <option value="resolved">Resolved</option>
            </select>
          </label>
        </div>
      }
    >
      {auditFilter && (
        <div className="flex items-center justify-between gap-2 rounded-md border border-slate-200 bg-slate-50 px-4 py-2 text-xs text-slate-700">
          <span>
            Filtered to audit <span className="font-mono font-semibold text-slate-900">{auditFilter}</span>
          </span>
          <Link href="/tasks" className="font-medium text-blue-700 hover:underline">
            Clear filter
          </Link>
        </div>
      )}

      {error && <ErrorAlert message={error} onRetry={() => void loadTasks()} />}

      {!tasks ? (
        <TableSkeleton rows={4} />
      ) : tasks.length === 0 ? (
        <EmptyState
          title="No corrective tasks match this view"
          description="Tasks appear automatically when an auditor approves a v3 audit baseline with one or more failed rules."
          icon={<CheckSquareOffset size={22} weight="bold" aria-hidden="true" />}
        />
      ) : (
        <div className="space-y-3">
          {tasks.map((task) => {
            const overdue = isTaskOverdue(task);
            return (
              <article
                key={task.task_id}
                className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <CorrectiveTaskStatusBadge status={task.status} />
                    <SeverityBadge
                      severity={
                        task.severity === "critical" || task.severity === "minor"
                          ? task.severity
                          : "major"
                      }
                    />
                    {overdue && <OverdueBadge />}
                    <span className="font-mono text-xs tabular-nums text-slate-500">
                      wt {task.weight_snapshot} · rev {task.revision}
                    </span>
                  </div>
                  <h2 className="text-sm font-semibold text-slate-900">
                    {task.instruction}
                  </h2>
                  <p className="text-xs text-slate-600">
                    Audit <span className="font-mono">{task.audit_id}</span> · Rule{" "}
                    <span className="font-mono">{task.rule_id}</span> · Outlet{" "}
                    <span className="font-mono">{task.outlet_id}</span>
                  </p>
                  <p className="font-mono text-xs tabular-nums text-slate-500">
                    Due: {formatIstDateTime(task.due_at)} · Attempts:{" "}
                    {task.proof_attempts.length}
                  </p>
                </div>

                <Link
                  href={`/tasks/${encodeURIComponent(task.task_id)}`}
                  className="inline-flex min-h-[40px] shrink-0 items-center justify-center gap-1.5 rounded-md bg-blue-600 px-4 py-2 text-xs font-medium text-white hover:bg-blue-700"
                >
                  <span>
                    {account.role === "AUDITOR" && task.status === "awaiting_verification"
                      ? "Verify Proof"
                      : account.role === "DEALER" && task.status !== "resolved"
                        ? "Open Task"
                        : "Inspect Task"}
                  </span>
                  <ArrowRight size={14} weight="bold" aria-hidden="true" />
                </Link>
              </article>
            );
          })}
        </div>
      )}
    </AppShell>
  );
}

export default function TasksPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-6xl px-4 py-10">
          <WorkspaceSkeleton label="Loading corrective tasks" />
        </main>
      }
    >
      <TasksPageContent />
    </Suspense>
  );
}
