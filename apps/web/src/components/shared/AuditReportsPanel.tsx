"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowClockwise, DownloadSimple, FilePdf } from "@phosphor-icons/react";
import {
  downloadReportPdf,
  generateAuditReport,
  listAuditReports,
  retryAuditReport,
} from "@/lib/api-b3";
import type { AccountRole } from "@/lib/contracts-b2";
import type { ReportSnapshotDto, ReportStage } from "@/lib/contracts-b3";
import { formatIstDateTime } from "@/lib/datetime";
import { formatByteSize } from "@/lib/evidence-validation";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { StatusBadge } from "@/components/ui/StatusBadge";

const MAX_POLL_CYCLES = 8;

export function AuditReportsPanel({
  auditId,
  role,
  auditStatus,
  refreshKey = 0,
}: {
  auditId: string;
  role: AccountRole;
  auditStatus: string;
  refreshKey?: number;
}) {
  const [reports, setReports] = useState<ReportSnapshotDto[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [audience, setAudience] = useState<"dealer" | "internal_auditor">(
    role === "DEALER" ? "dealer" : "internal_auditor",
  );
  const pollCountRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadReports = useCallback(
    async (signal?: AbortSignal) => {
      const res = await listAuditReports(auditId, { signal });
      if (!mountedRef.current || signal?.aborted) {
        return null;
      }
      if (res.kind === "ok") {
        setReports(res.payload);
        setError(null);
        return res.payload;
      }
      if (!(res.kind === "network_error" && res.aborted)) {
        setError(res.message);
      }
      return null;
    },
    [auditId],
  );

  useEffect(() => {
    const controller = new AbortController();
    pollCountRef.current = 0;
    void loadReports(controller.signal);
    return () => controller.abort();
  }, [loadReports, refreshKey]);

  // Bounded polling via GET /audits/{id}/reports (runtime has no GET /reports/{id}).
  useEffect(() => {
    const hasInFlight = reports?.some(
      (r) => r.status === "queued" || r.status === "generating",
    );
    if (!hasInFlight || pollCountRef.current >= MAX_POLL_CYCLES) {
      return;
    }
    const timer = window.setTimeout(() => {
      pollCountRef.current += 1;
      void loadReports();
    }, Math.min(2000 * Math.pow(1.4, pollCountRef.current), 6000));
    return () => window.clearTimeout(timer);
  }, [loadReports, reports]);

  const handleGenerate = async (stage: ReportStage) => {
    if (busyKey) {
      return;
    }
    setBusyKey(`gen:${stage}`);
    setError(null);
    setActionMessage(null);
    const chosenAudience = role === "DEALER" ? "dealer" : audience;
    const res = await generateAuditReport({
      auditId,
      stage,
      audience: chosenAudience,
    });
    setBusyKey(null);
    if (res.kind === "ok") {
      setActionMessage(
        `Snapshot ${res.payload.report_id} (${stage}, ${res.payload.status}).`,
      );
      pollCountRef.current = 0;
      await loadReports();
      return;
    }
    setError(res.message);
  };

  const handleRetry = async (reportId: string) => {
    if (busyKey) {
      return;
    }
    setBusyKey(`retry:${reportId}`);
    setError(null);
    setActionMessage(null);
    const res = await retryAuditReport(reportId);
    setBusyKey(null);
    if (res.kind === "ok") {
      setActionMessage(`Retried snapshot ${reportId}.`);
      pollCountRef.current = 0;
      await loadReports();
      return;
    }
    setError(res.message);
  };

  const handleDownload = async (report: ReportSnapshotDto) => {
    if (busyKey) {
      return;
    }
    setBusyKey(`dl:${report.report_id}`);
    setError(null);
    const res = await downloadReportPdf(report.report_id);
    setBusyKey(null);
    if (res.kind !== "ok") {
      setError(res.message);
      return;
    }
    const objUrl = URL.createObjectURL(res.blob);
    try {
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = res.filename;
      a.rel = "noopener";
      document.body.appendChild(a);
      a.click();
      a.remove();
    } finally {
      window.setTimeout(() => URL.revokeObjectURL(objUrl), 1000);
    }
  };

  const hasBaseline =
    auditStatus === "correction_open" ||
    auditStatus === "closed" ||
    auditStatus === "review_completed";
  const isClosed =
    auditStatus === "closed" || auditStatus === "review_completed";

  return (
    <section
      aria-label="Immutable PDF compliance reports"
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
    >
      <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
        <div className="flex items-center gap-2">
          <FilePdf size={18} weight="bold" className="shrink-0 text-slate-600" aria-hidden="true" />
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Compliance PDF Snapshots
            </h2>
            <p className="text-xs text-slate-600">
              Server-generated immutable PDFs downloaded with private, no-store headers.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {role !== "DEALER" && (
            <label className="inline-flex items-center gap-1.5 text-xs text-slate-700 whitespace-nowrap">
              <span>Audience</span>
              <select
                value={audience}
                onChange={(e) =>
                  setAudience(e.target.value as "dealer" | "internal_auditor")
                }
                className="min-h-[34px] rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-900"
              >
                <option value="internal_auditor">Internal Auditor</option>
                <option value="dealer">Dealer (Redacted)</option>
              </select>
            </label>
          )}
          <button
            type="button"
            disabled={!hasBaseline || busyKey !== null}
            onClick={() => void handleGenerate("baseline")}
            className="inline-flex min-h-[36px] whitespace-nowrap items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busyKey === "gen:baseline" ? "Generating..." : "Baseline PDF"}
          </button>
          <button
            type="button"
            disabled={busyKey !== null}
            onClick={() => void handleGenerate("interim")}
            className="inline-flex min-h-[36px] whitespace-nowrap items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busyKey === "gen:interim" ? "Generating..." : "Interim PDF"}
          </button>
          <button
            type="button"
            disabled={!isClosed || busyKey !== null}
            onClick={() => void handleGenerate("final")}
            className="inline-flex min-h-[36px] whitespace-nowrap items-center rounded-md bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busyKey === "gen:final" ? "Generating..." : "Final PDF"}
          </button>
        </div>
      </div>

      {!hasBaseline && (
        <p className="text-xs text-slate-600">
          Baseline PDF becomes available after auditor baseline approval. Final PDF requires audit closure.
        </p>
      )}
      {error && <ErrorAlert message={error} />}
      {actionMessage && (
        <p role="status" className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
          {actionMessage}
        </p>
      )}

      {!reports ? (
        <TableSkeleton rows={2} />
      ) : reports.length === 0 ? (
        <EmptyState
          title="No PDF snapshots generated yet"
          description="Request a Baseline, Interim, or Final snapshot to create a checksummed server-side report."
        />
      ) : (
        <div className="overflow-x-auto rounded-md border border-slate-200">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <caption className="sr-only">Report snapshots for audit {auditId}</caption>
            <thead className="bg-slate-50 font-semibold text-slate-600">
              <tr>
                <th scope="col" className="px-3 py-2">Stage</th>
                <th scope="col" className="px-3 py-2">Audience</th>
                <th scope="col" className="px-3 py-2">Revision</th>
                <th scope="col" className="px-3 py-2">Status</th>
                <th scope="col" className="px-3 py-2">Size</th>
                <th scope="col" className="px-3 py-2">Created (IST)</th>
                <th scope="col" className="px-3 py-2 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200 bg-white">
              {reports.map((rpt) => (
                <tr key={rpt.report_id}>
                  <td className="px-3 py-2.5 font-medium capitalize text-slate-900">
                    {rpt.stage}
                  </td>
                  <td className="px-3 py-2.5 text-slate-700">
                    {rpt.audience === "dealer" ? "Dealer" : "Internal"}
                  </td>
                  <td className="px-3 py-2.5 font-mono tabular-nums text-slate-700">
                    r{rpt.audit_revision}
                  </td>
                  <td className="px-3 py-2.5">
                    <StatusBadge
                      tone={
                        rpt.status === "ready"
                          ? "success"
                          : rpt.status === "failed"
                            ? "danger"
                            : "warning"
                      }
                      label={rpt.status}
                    />
                  </td>
                  <td className="px-3 py-2.5 font-mono tabular-nums text-slate-700">
                    {rpt.byte_size ? formatByteSize(rpt.byte_size) : "—"}
                  </td>
                  <td className="px-3 py-2.5 font-mono tabular-nums text-slate-600">
                    {formatIstDateTime(rpt.created_at)}
                  </td>
                  <td className="px-3 py-2.5 text-right">
                    {rpt.status === "ready" ? (
                      <button
                        type="button"
                        disabled={busyKey !== null}
                        onClick={() => void handleDownload(rpt)}
                        className="inline-flex min-h-[32px] items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                      >
                        <DownloadSimple size={13} weight="bold" aria-hidden="true" />
                        <span>Download PDF</span>
                      </button>
                    ) : rpt.status === "failed" ? (
                      <button
                        type="button"
                        disabled={busyKey !== null}
                        onClick={() => void handleRetry(rpt.report_id)}
                        className="inline-flex min-h-[32px] items-center gap-1 rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1 font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                      >
                        <ArrowClockwise size={13} weight="bold" aria-hidden="true" />
                        <span>Retry</span>
                      </button>
                    ) : (
                      <span className="text-slate-500">Preparing...</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
