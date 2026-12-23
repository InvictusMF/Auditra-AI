"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowClockwise, Cpu } from "@phosphor-icons/react";
import { listAuditJobs, retryAnalysisJob } from "@/lib/api-b3";
import {
  getPrivacyDispositionLabel,
  isJobRetryEligible,
} from "@/lib/audit-b3-helpers";
import type { AnalysisJobV3Dto } from "@/lib/contracts-b3";
import { formatIstDateTime } from "@/lib/datetime";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { StatusBadge, VerificationModeBadge } from "@/components/ui/StatusBadge";

export function AuditJobsPanel({
  auditId,
  refreshKey = 0,
}: {
  auditId: string;
  refreshKey?: number;
}) {
  const [jobs, setJobs] = useState<AnalysisJobV3Dto[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [retryingId, setRetryingId] = useState<string | null>(null);

  const loadJobs = useCallback(
    async (signal?: AbortSignal) => {
      const res = await listAuditJobs(auditId, { signal });
      if (signal?.aborted) {
        return;
      }
      if (res.kind === "ok") {
        setJobs(res.payload);
        setError(null);
      } else if (!(res.kind === "network_error" && res.aborted)) {
        setError(res.message);
      }
    },
    [auditId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadJobs(controller.signal);
    return () => controller.abort();
  }, [loadJobs, refreshKey]);

  const handleRetry = async (jobId: string) => {
    if (retryingId) {
      return;
    }
    setRetryingId(jobId);
    setError(null);
    setNotice(null);
    const res = await retryAnalysisJob(jobId);
    setRetryingId(null);
    if (res.kind === "ok") {
      setNotice(`Job ${jobId} reset to pending for worker pickup.`);
      await loadJobs();
      return;
    }
    setError(res.message);
  };

  return (
    <section
      aria-label="Advisory analysis jobs"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Cpu size={17} weight="bold" className="text-slate-600" aria-hidden="true" />
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Advisory Analysis Jobs
            </h2>
            <p className="text-xs text-slate-600">
              Internal worker status. Privacy-blocked and manual-only rules never call external providers.
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void loadJobs()}
          className="inline-flex min-h-[34px] items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          <ArrowClockwise size={13} weight="bold" aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      {error && <ErrorAlert message={error} />}
      {notice && (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
          {notice}
        </p>
      )}

      {!jobs ? (
        <TableSkeleton rows={2} />
      ) : jobs.length === 0 ? (
        <EmptyState
          title="No analysis jobs queued"
          description="Jobs are created when a dealer submits evidence or uploads corrective proof."
        />
      ) : (
        <div className="overflow-x-auto rounded-md border border-slate-200">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <caption className="sr-only">Analysis jobs for audit {auditId}</caption>
            <thead className="bg-slate-50 font-semibold text-slate-600">
              <tr>
                <th scope="col" className="px-3 py-2">Rule / Purpose</th>
                <th scope="col" className="px-3 py-2">Mode</th>
                <th scope="col" className="px-3 py-2">Status</th>
                <th scope="col" className="px-3 py-2">Privacy Gate</th>
                <th scope="col" className="px-3 py-2">Attempts</th>
                <th scope="col" className="px-3 py-2">Completed</th>
                <th scope="col" className="px-3 py-2 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 bg-white">
              {jobs.map((job) => {
                const canRetry = isJobRetryEligible(job);
                return (
                  <tr key={job.job_id}>
                    <td className="px-3 py-2.5">
                      <p className="font-mono font-medium text-slate-900">{job.rule_id}</p>
                      <p className="text-[11px] text-slate-500">
                        {job.job_purpose?.replace(/_/g, " ") ?? "initial review"}
                        {job.proof_id ? ` · ${job.proof_id}` : ""}
                      </p>
                    </td>
                    <td className="px-3 py-2.5">
                      <VerificationModeBadge mode={job.verification_mode} />
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusBadge
                        tone={
                          job.status === "completed"
                            ? "success"
                            : job.status === "failed" || job.status === "provider_unavailable"
                              ? "warning"
                              : "info"
                        }
                        label={job.status}
                      />
                      {job.error_code && (
                        <p className="mt-0.5 font-mono text-[11px] text-slate-500">
                          {job.error_code}
                        </p>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-slate-700">
                      {getPrivacyDispositionLabel(job.privacy_disposition)}
                    </td>
                    <td className="px-3 py-2.5 font-mono tabular-nums text-slate-700">
                      {job.attempt_count}/{job.max_attempts}
                    </td>
                    <td className="px-3 py-2.5 font-mono tabular-nums text-slate-600">
                      {job.completed_at ? formatIstDateTime(job.completed_at) : "—"}
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      {canRetry ? (
                        <button
                          type="button"
                          disabled={retryingId !== null}
                          onClick={() => void handleRetry(job.job_id)}
                          className="inline-flex min-h-[30px] items-center gap-1 rounded-md border border-slate-300 bg-white px-2 py-1 font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                        >
                          <ArrowClockwise size={12} weight="bold" aria-hidden="true" />
                          <span>{retryingId === job.job_id ? "Retrying..." : "Retry"}</span>
                        </button>
                      ) : (
                        <span className="text-slate-400">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
