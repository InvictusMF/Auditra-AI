"use client";

import { useEffect, useState } from "react";
import { FilePdf } from "@phosphor-icons/react";
import { listAudits } from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type { AuditSummaryDto } from "@/lib/contracts-b2";
import { AuditReportsPanel } from "@/components/shared/AuditReportsPanel";
import { AppShell } from "@/components/shell/AppShell";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";

const ALL_ROLES = ["ADMIN", "AUDITOR", "DEALER"] as const;

export default function ReportsPage() {
  const { ready, account } = useRoleGuard(ALL_ROLES);
  const [audits, setAudits] = useState<AuditSummaryDto[] | null>(null);
  const [selectedAuditId, setSelectedAuditId] = useState<string>("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready) {
      return;
    }
    const controller = new AbortController();
    void listAudits({ page: 1, page_size: 100 }, { signal: controller.signal }).then((res) => {
      if (controller.signal.aborted) {
        return;
      }
      if (res.kind === "ok") {
        setAudits(res.payload.items);
        if (res.payload.items.length > 0) {
          setSelectedAuditId((prev) => prev || res.payload.items[0].audit_id);
        }
      } else if (!(res.kind === "network_error" && res.aborted)) {
        setError(res.message);
      }
    });
    return () => controller.abort();
  }, [ready]);

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Loading reports workspace" />
      </main>
    );
  }

  const selectedAudit = audits?.find((a) => a.audit_id === selectedAuditId) ?? null;

  return (
    <AppShell
      title="Compliance Reports"
      subtitle="Generate, poll, retry, and download private server-generated Baseline, Interim, and Final PDF snapshots."
      breadcrumbs={[{ label: "Reports" }]}
    >
      {error && <ErrorAlert message={error} />}

      {!audits ? (
        <TableSkeleton rows={3} />
      ) : audits.length === 0 ? (
        <EmptyState
          title="No authorized audits found"
          description="Compliance PDF snapshots are available once an audit is assigned to your scope."
          icon={<FilePdf size={22} weight="bold" aria-hidden="true" />}
        />
      ) : (
        <div className="space-y-4">
          <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-xs">
            <label htmlFor="report-audit-select" className="block text-xs font-medium text-slate-700">
              Select Audit
            </label>
            <select
              id="report-audit-select"
              value={selectedAuditId}
              onChange={(e) => setSelectedAuditId(e.target.value)}
              className="mt-1.5 min-h-[40px] w-full max-w-xl rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
            >
              {audits.map((a) => (
                <option key={a.audit_id} value={a.audit_id}>
                  {a.audit_id} — {a.outlet_name} ({a.status})
                </option>
              ))}
            </select>
          </div>

          {selectedAudit && (
            <AuditReportsPanel
              auditId={selectedAudit.audit_id}
              role={account.role}
              auditStatus={selectedAudit.status}
            />
          )}
        </div>
      )}
    </AppShell>
  );
}
