"use client";

import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Archive, FloppyDisk } from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  AuditStatusBadge,
  OutletStatusBadge,
  OverdueBadge,
} from "@/components/ui/StatusBadge";
import {
  archiveAdminOutlet,
  getAdminOutlet,
  listAdminAccounts,
  listAudits,
  updateAdminOutlet,
} from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type {
  AuditSummaryDto,
  AuthAccount,
  OutletDto,
} from "@/lib/contracts-b2";
import { formatIstDateTime, isAuditOverdue } from "@/lib/datetime";

export default function AdminOutletDetailPage({
  params,
}: {
  params: Promise<{ outletId: string }>;
}) {
  const { outletId } = use(params);
  const { ready, account } = useRoleGuard(["ADMIN"]);

  const [outlet, setOutlet] = useState<OutletDto | null>(null);
  const [audits, setAudits] = useState<AuditSummaryDto[]>([]);
  const [dealers, setDealers] = useState<AuthAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [city, setCity] = useState("");
  const [region, setRegion] = useState("");
  const [dealerId, setDealerId] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState(false);

  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiveReason, setArchiveReason] = useState("");
  const [archiving, setArchiving] = useState(false);
  const [archiveError, setArchiveError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    const [outletRes, auditsRes, dealersRes] = await Promise.all([
      getAdminOutlet(outletId),
      listAudits({ outlet_id: outletId, page: 1, page_size: 25 }),
      listAdminAccounts({ page: 1, page_size: 100, role: "DEALER" }),
    ]);
    setLoading(false);

    if (outletRes.kind !== "ok") {
      if (outletRes.kind === "http_error" && outletRes.httpStatus === 401) {
        return;
      }
      setLoadError(outletRes.message);
      return;
    }

    const o = outletRes.payload;
    setOutlet(o);
    setCode(o.code);
    setName(o.name);
    setCity(o.city ?? "");
    setRegion(o.region ?? "");
    setDealerId(o.assigned_dealer_user_id ?? "");

    if (auditsRes.kind === "ok") {
      setAudits(auditsRes.payload.items);
    }
    if (dealersRes.kind === "ok") {
      setDealers(dealersRes.payload.items.filter((d) => d.status !== "disabled"));
    }
  }, [outletId]);

  useEffect(() => {
    if (ready) {
      void loadData();
    }
  }, [loadData, ready]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!outlet || saving) {
      return;
    }
    setSaving(true);
    setSaveError(null);
    setSaveSuccess(false);

    const res = await updateAdminOutlet(outlet.outlet_id, {
      code: code.trim().toUpperCase(),
      name: name.trim(),
      city: city.trim() || null,
      region: region.trim() || null,
      assigned_dealer_user_id: dealerId || null,
    });
    setSaving(false);

    if (res.kind === "ok") {
      setOutlet(res.payload);
      setCode(res.payload.code);
      setSaveSuccess(true);
      return;
    }
    if (res.kind === "http_error" && res.code === "DUPLICATE_OUTLET_CODE") {
      setSaveError(
        `Outlet code ${code.trim().toUpperCase()} is already used (DUPLICATE_OUTLET_CODE).`,
      );
      return;
    }
    setSaveError(res.message);
  };

  const handleArchive = async () => {
    if (!outlet || archiving) {
      return;
    }
    setArchiving(true);
    setArchiveError(null);

    const res = await archiveAdminOutlet(outlet.outlet_id, archiveReason);
    setArchiving(false);

    if (res.kind === "ok") {
      setOutlet(res.payload);
      setArchiveOpen(false);
      return;
    }
    setArchiveOpen(false);
    if (res.kind === "http_error" && res.code === "OUTLET_HAS_ACTIVE_WORK") {
      setArchiveError(
        "Outlet cannot be archived while incomplete audits remain (OUTLET_HAS_ACTIVE_WORK). Complete or close active audits first.",
      );
      return;
    }
    setArchiveError(res.message);
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying administrator session" />
      </main>
    );
  }

  const auditColumns: DataTableColumn<AuditSummaryDto>[] = [
    {
      key: "id",
      header: "Audit ID",
      render: (row) => (
        <Link
          href={`/admin/audits/${encodeURIComponent(row.audit_id)}`}
          className="font-mono text-xs font-semibold text-blue-700 hover:underline"
        >
          {row.audit_id}
        </Link>
      ),
    },
    {
      key: "checklist",
      header: "Checklist",
      render: (row) => (
        <span className="font-mono text-xs text-slate-700">
          {row.checklist_id} v{row.checklist_version}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (row) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <AuditStatusBadge status={row.status} />
          {isAuditOverdue(row) && <OverdueBadge />}
        </div>
      ),
    },
    {
      key: "due",
      header: "Deadline",
      render: (row) => (
        <span className="font-mono text-xs text-slate-700 tabular-nums">
          {formatIstDateTime(row.active_retake_due_at ?? row.due_at)}
        </span>
      ),
    },
  ];

  return (
    <AppShell
      title={outlet ? outlet.name : "Outlet Detail"}
      subtitle={outlet ? `${outlet.code} · ${outlet.outlet_id}` : undefined}
      breadcrumbs={[
        { label: "Overview", href: "/admin" },
        { label: "Outlets", href: "/admin/outlets" },
        { label: outlet?.code ?? outletId },
      ]}
      actions={
        outlet && outlet.status === "active" ? (
          <button
            type="button"
            onClick={() => {
              setArchiveError(null);
              setArchiveOpen(true);
            }}
            className="inline-flex min-h-[40px] items-center gap-2 rounded-md border border-rose-300 bg-white px-4 py-2 text-sm font-medium text-rose-800 hover:bg-rose-50"
          >
            <Archive size={16} weight="bold" aria-hidden="true" />
            <span>Archive Outlet</span>
          </button>
        ) : undefined
      }
    >
      {loading && <WorkspaceSkeleton label="Loading outlet detail" />}

      {!loading && loadError && (
        <ErrorAlert
          title="Unable to load outlet"
          message={loadError}
          onRetry={() => void loadData()}
        />
      )}

      {!loading && !loadError && outlet && (
        <div className="space-y-6">
          {archiveError && (
            <ErrorAlert
              title="Outlet archive blocked"
              message={archiveError}
            />
          )}

          <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
              <h2 className="text-base font-semibold text-slate-900">
                Outlet Metadata & Dealer Assignment
              </h2>
              <OutletStatusBadge status={outlet.status} />
            </div>

            {saveError && (
              <div className="mb-4">
                <ErrorAlert title="Unable to save outlet" message={saveError} />
              </div>
            )}
            {saveSuccess && (
              <p
                role="status"
                className="mb-4 rounded-md border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-sm text-emerald-900"
              >
                Outlet updated.
              </p>
            )}

            <form onSubmit={(e) => void handleSave(e)} className="space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <FormField id="detail-code" label="Outlet code" required>
                  <input
                    id="detail-code"
                    type="text"
                    value={code}
                    onChange={(e) => setCode(e.target.value.toUpperCase())}
                    disabled={saving || outlet.status === "archived"}
                    className={`${INPUT_BASE_CLASS} font-mono uppercase`}
                  />
                </FormField>
                <FormField id="detail-name" label="Outlet name" required>
                  <input
                    id="detail-name"
                    type="text"
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    disabled={saving || outlet.status === "archived"}
                    className={INPUT_BASE_CLASS}
                  />
                </FormField>
                <FormField id="detail-city" label="City">
                  <input
                    id="detail-city"
                    type="text"
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    disabled={saving || outlet.status === "archived"}
                    className={INPUT_BASE_CLASS}
                  />
                </FormField>
                <FormField id="detail-region" label="Region">
                  <input
                    id="detail-region"
                    type="text"
                    value={region}
                    onChange={(e) => setRegion(e.target.value)}
                    disabled={saving || outlet.status === "archived"}
                    className={INPUT_BASE_CLASS}
                  />
                </FormField>
              </div>

              <FormField id="detail-dealer" label="Assigned dealer">
                <select
                  id="detail-dealer"
                  value={dealerId}
                  onChange={(e) => setDealerId(e.target.value)}
                  disabled={saving || outlet.status === "archived"}
                  className={INPUT_BASE_CLASS}
                >
                  <option value="">Unassigned</option>
                  {dealers.map((d) => (
                    <option key={d.user_id} value={d.user_id}>
                      {d.full_name} ({d.email})
                    </option>
                  ))}
                </select>
              </FormField>

              {outlet.status === "active" && (
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={saving}
                    className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-60"
                  >
                    <FloppyDisk size={16} weight="bold" aria-hidden="true" />
                    <span>{saving ? "Saving..." : "Save Outlet"}</span>
                  </button>
                </div>
              )}
            </form>
          </section>

          <section className="space-y-3">
            <h2 className="text-base font-semibold text-slate-900">
              Outlet Audit History
            </h2>
            {audits.length === 0 ? (
              <EmptyState
                title="No audits for this outlet yet"
                description="Assign a published checklist audit to this outlet from the Audits workspace."
                action={
                  <Link
                    href="/admin/audits"
                    className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
                  >
                    Go to Audits
                  </Link>
                }
              />
            ) : (
              <DataTable
                rows={audits}
                columns={auditColumns}
                rowKey={(r) => r.audit_id}
                caption="Audit history for outlet"
              />
            )}
          </section>
        </div>
      )}

      <ConfirmDialog
        open={archiveOpen}
        title="Archive outlet?"
        description="Archived outlets cannot receive new audit assignments. Outlets with incomplete audits cannot be archived."
        confirmLabel="Archive Outlet"
        tone="danger"
        busy={archiving}
        onConfirm={() => void handleArchive()}
        onCancel={() => {
          if (!archiving) {
            setArchiveOpen(false);
          }
        }}
      >
        <FormField id="archive-reason" label="Reason (optional)">
          <input
            id="archive-reason"
            type="text"
            value={archiveReason}
            onChange={(e) => setArchiveReason(e.target.value)}
            placeholder="Store closed or relocated"
            disabled={archiving}
            className={INPUT_BASE_CLASS}
          />
        </FormField>
      </ConfirmDialog>
    </AppShell>
  );
}
