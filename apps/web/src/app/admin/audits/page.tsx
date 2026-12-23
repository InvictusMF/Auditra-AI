"use client";

import { Suspense, useCallback, useEffect, useId, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ClipboardText, Plus } from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { AuditStatusBadge, OverdueBadge } from "@/components/ui/StatusBadge";
import {
  listAdminAccounts,
  listAdminChecklists,
  listAdminOutlets,
  listAudits,
} from "@/lib/api";
import { createAdminAuditV3 } from "@/lib/api-b3";
import { useRoleGuard } from "@/lib/auth-context";
import {
  AUDIT_STATUSES,
  type AuditStatus,
  type AuditSummaryDto,
  type AuthAccount,
  type ChecklistDto,
  type OutletDto,
  type PaginatedResponse,
} from "@/lib/contracts-b2";
import {
  defaultFutureIstInput,
  formatIstDateTime,
  isAuditOverdue,
  isFutureIstInput,
  parseIstInputToUtcIso,
} from "@/lib/datetime";

function AdminAuditsContent() {
  const { ready, account } = useRoleGuard(["ADMIN"]);
  const searchParams = useSearchParams();

  const initialStatus = (searchParams.get("status") ?? "") as AuditStatus | "";
  const initialOverdue = searchParams.get("overdue_only") === "true";

  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<AuditStatus | "">(
    AUDIT_STATUSES.includes(initialStatus as AuditStatus) ? initialStatus : "",
  );
  const [outletFilter, setOutletFilter] = useState("");
  const [auditorFilter, setAuditorFilter] = useState("");
  const [overdueOnly, setOverdueOnly] = useState(initialOverdue);
  const [dueAfterIst, setDueAfterIst] = useState("");
  const [dueBeforeIst, setDueBeforeIst] = useState("");

  const [data, setData] = useState<PaginatedResponse<AuditSummaryDto> | null>(
    null,
  );
  const [outlets, setOutlets] = useState<OutletDto[]>([]);
  const [auditors, setAuditors] = useState<AuthAccount[]>([]);
  const [checklists, setChecklists] = useState<ChecklistDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Assign audit dialog state
  const [assignOpen, setAssignOpen] = useState(false);
  const [selectorSearch, setSelectorSearch] = useState("");
  const [selectedOutletId, setSelectedOutletId] = useState("");
  const [selectedChecklistKey, setSelectedChecklistKey] = useState("");
  const [selectedAuditorId, setSelectedAuditorId] = useState("");
  const [dueIstInput, setDueIstInput] = useState(() =>
    defaultFutureIstInput(48),
  );
  const [lifecycleVersion, setLifecycleVersion] = useState<"v3" | "v2">("v3");
  const [assignError, setAssignError] = useState<string | null>(null);
  const [assigning, setAssigning] = useState(false);

  const statusSelectId = useId();
  const outletSelectId = useId();
  const auditorSelectId = useId();

  const loadAudits = useCallback(async () => {
    setLoading(true);
    setError(null);
    const dueAfterUtc = dueAfterIst
      ? parseIstInputToUtcIso(dueAfterIst) ?? undefined
      : undefined;
    const dueBeforeUtc = dueBeforeIst
      ? parseIstInputToUtcIso(dueBeforeIst) ?? undefined
      : undefined;

    const res = await listAudits({
      page,
      page_size: 15,
      status: statusFilter,
      outlet_id: outletFilter || undefined,
      auditor_id: auditorFilter || undefined,
      overdue_only: overdueOnly ? true : undefined,
      due_after: dueAfterUtc,
      due_before: dueBeforeUtc,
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
  }, [
    auditorFilter,
    dueAfterIst,
    dueBeforeIst,
    outletFilter,
    overdueOnly,
    page,
    statusFilter,
  ]);

  const loadReferenceLists = useCallback(async () => {
    const [outletsRes, auditorsRes, checklistsRes] = await Promise.all([
      listAdminOutlets({ page: 1, page_size: 100 }),
      listAdminAccounts({ page: 1, page_size: 100, role: "AUDITOR" }),
      listAdminChecklists({ page: 1, page_size: 100 }),
    ]);
    if (outletsRes.kind === "ok") {
      setOutlets(outletsRes.payload.items);
    }
    if (auditorsRes.kind === "ok") {
      setAuditors(auditorsRes.payload.items);
    }
    if (checklistsRes.kind === "ok") {
      setChecklists(checklistsRes.payload.items);
    }
  }, []);

  useEffect(() => {
    if (ready) {
      void loadAudits();
    }
  }, [loadAudits, ready]);

  useEffect(() => {
    if (ready) {
      void loadReferenceLists();
    }
  }, [loadReferenceLists, ready]);

  const activeOutlets = outlets.filter((o) => o.status === "active");
  const activeAuditors = auditors.filter((a) => a.status === "active");
  const publishedVersions = checklists.flatMap((c) =>
    c.versions
      .filter((v) => v.status === "published")
      .map((v) => ({
        key: `${v.checklist_id}::${v.version}`,
        checklist_id: v.checklist_id,
        version: v.version,
        label: `${v.title} (${v.checklist_id} v${v.version})`,
      })),
  );

  const selectedOutletObj = activeOutlets.find(
    (o) => o.outlet_id === selectedOutletId,
  );
  const eligibleAuditors = activeAuditors.filter(
    (a) =>
      !selectedOutletObj?.assigned_dealer_user_id ||
      a.user_id !== selectedOutletObj.assigned_dealer_user_id,
  );

  const filteredActiveOutlets = selectorSearch.trim()
    ? activeOutlets.filter((o) =>
        `${o.code} ${o.name} ${o.city ?? ""}`
          .toLowerCase()
          .includes(selectorSearch.trim().toLowerCase()),
      )
    : activeOutlets;

  const handleAssignAudit = async () => {
    if (assigning) {
      return;
    }
    if (!selectedOutletId) {
      setAssignError("Select an active outlet.");
      return;
    }
    if (!selectedChecklistKey) {
      setAssignError("Select a published checklist version.");
      return;
    }
    if (!selectedAuditorId) {
      setAssignError("Select an active auditor.");
      return;
    }
    if (
      selectedOutletObj?.assigned_dealer_user_id &&
      selectedAuditorId === selectedOutletObj.assigned_dealer_user_id
    ) {
      setAssignError(
        "The assigned auditor must be distinct from the outlet's assigned dealer.",
      );
      return;
    }
    const utcDue = parseIstInputToUtcIso(dueIstInput);
    if (!utcDue || !isFutureIstInput(dueIstInput)) {
      setAssignError("Deadline must be a valid future date and time in IST.");
      return;
    }

    const [checklist_id, checklist_version] = selectedChecklistKey.split("::");
    if (!checklist_id || !checklist_version) {
      setAssignError("Invalid checklist version selection.");
      return;
    }

    setAssigning(true);
    setAssignError(null);

    const res = await createAdminAuditV3({
      outlet_id: selectedOutletId,
      checklist_id,
      checklist_version,
      assigned_auditor_user_id: selectedAuditorId,
      due_at: utcDue,
      lifecycle_version: lifecycleVersion,
    });
    setAssigning(false);

    if (res.kind === "ok") {
      setAssignOpen(false);
      setSelectedOutletId("");
      setSelectedChecklistKey("");
      setSelectedAuditorId("");
      void loadAudits();
      return;
    }
    setAssignError(res.message);
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying administrator session" />
      </main>
    );
  }

  const columns: DataTableColumn<AuditSummaryDto>[] = [
    {
      key: "audit",
      header: "Audit & Outlet",
      render: (row) => (
        <div className="min-w-[200px]">
          <Link
            href={`/admin/audits/${encodeURIComponent(row.audit_id)}`}
            className="font-semibold text-slate-900 hover:text-blue-700"
          >
            {row.outlet_name}
          </Link>
          <p className="font-mono text-xs text-slate-500">{row.audit_id}</p>
        </div>
      ),
    },
    {
      key: "checklist",
      header: "Checklist Snapshot",
      render: (row) => (
        <span className="font-mono text-xs text-slate-700">
          {row.checklist_id} v{row.checklist_version}
        </span>
      ),
    },
    {
      key: "auditor",
      header: "Assigned Auditor",
      render: (row) => (
        <span className="text-xs text-slate-800">
          {row.assigned_auditor_name ?? row.assigned_auditor_user_id ?? "Unassigned"}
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
      key: "deadline",
      header: "Active Deadline",
      render: (row) => (
        <span className="font-mono text-xs text-slate-700 tabular-nums">
          {formatIstDateTime(row.active_retake_due_at ?? row.due_at)}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Inspect",
      className: "text-right",
      render: (row) => (
        <Link
          href={`/admin/audits/${encodeURIComponent(row.audit_id)}`}
          className="inline-flex min-h-[34px] items-center rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Oversight
        </Link>
      ),
    },
  ];

  return (
    <AppShell
      title="Audit Assignments"
      subtitle="Assign published checklists to active outlets, filter overdue work, revise deadlines, and review history read-only."
      breadcrumbs={[
        { label: "Overview", href: "/admin" },
        { label: "Audits" },
      ]}
      actions={
        <button
          type="button"
          onClick={() => {
            setAssignError(null);
            setDueIstInput(defaultFutureIstInput(48));
            setAssignOpen(true);
          }}
          className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
        >
          <Plus size={16} weight="bold" aria-hidden="true" />
          <span>Assign Audit</span>
        </button>
      }
    >
      <section
        aria-label="Filter audits"
        className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:grid-cols-2 lg:grid-cols-5"
      >
        <FormField id={statusSelectId} label="Status">
          <select
            id={statusSelectId}
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value as AuditStatus | "");
              setPage(1);
            }}
            className={INPUT_BASE_CLASS}
          >
            <option value="">All statuses</option>
            {AUDIT_STATUSES.map((st) => (
              <option key={st} value={st}>
                {st.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </FormField>

        <FormField id={outletSelectId} label="Outlet">
          <select
            id={outletSelectId}
            value={outletFilter}
            onChange={(e) => {
              setOutletFilter(e.target.value);
              setPage(1);
            }}
            className={INPUT_BASE_CLASS}
          >
            <option value="">All outlets</option>
            {outlets.map((o) => (
              <option key={o.outlet_id} value={o.outlet_id}>
                {o.code} — {o.name}
              </option>
            ))}
          </select>
        </FormField>

        <FormField id={auditorSelectId} label="Auditor">
          <select
            id={auditorSelectId}
            value={auditorFilter}
            onChange={(e) => {
              setAuditorFilter(e.target.value);
              setPage(1);
            }}
            className={INPUT_BASE_CLASS}
          >
            <option value="">All auditors</option>
            {auditors.map((a) => (
              <option key={a.user_id} value={a.user_id}>
                {a.full_name}
              </option>
            ))}
          </select>
        </FormField>

        <FormField id="due-after-ist" label="Deadline from (IST)">
          <input
            id="due-after-ist"
            type="datetime-local"
            value={dueAfterIst}
            onChange={(e) => {
              setDueAfterIst(e.target.value);
              setPage(1);
            }}
            className={INPUT_BASE_CLASS}
          />
        </FormField>

        <div className="flex flex-col justify-between gap-2">
          <FormField id="due-before-ist" label="Deadline to (IST)">
            <input
              id="due-before-ist"
              type="datetime-local"
              value={dueBeforeIst}
              onChange={(e) => {
                setDueBeforeIst(e.target.value);
                setPage(1);
              }}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <label className="inline-flex items-center gap-2 pt-1 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={overdueOnly}
              onChange={(e) => {
                setOverdueOnly(e.target.checked);
                setPage(1);
              }}
              className="h-4 w-4 rounded border-slate-300 text-blue-600"
            />
            <span>Overdue only</span>
          </label>
        </div>
      </section>

      {loading && <TableSkeleton rows={5} label="Loading audits" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load audits"
          message={error}
          onRetry={() => void loadAudits()}
        />
      )}

      {!loading && !error && data && data.items.length === 0 && (
        <EmptyState
          title="No audits match these filters"
          description="Clear filters or assign a published checklist version to an active outlet."
          icon={<ClipboardText size={22} weight="bold" aria-hidden="true" />}
          action={
            <button
              type="button"
              onClick={() => setAssignOpen(true)}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              <Plus size={16} weight="bold" aria-hidden="true" />
              <span>Assign Audit</span>
            </button>
          }
        />
      )}

      {!loading && !error && data && data.items.length > 0 && (
        <DataTable
          rows={data.items}
          columns={columns}
          rowKey={(r) => r.audit_id}
          caption="Audit assignments"
          page={data.page}
          totalPages={data.total_pages}
          totalItems={data.total}
          onPageChange={setPage}
        />
      )}

      <ConfirmDialog
        open={assignOpen}
        title="Assign new audit"
        description="Assignments snapshot the selected published checklist version immutably. Deadlines are interpreted in IST (Asia/Kolkata)."
        confirmLabel="Assign Audit"
        busy={assigning}
        onConfirm={() => void handleAssignAudit()}
        onCancel={() => {
          if (!assigning) {
            setAssignOpen(false);
          }
        }}
      >
        <div className="space-y-3">
          {assignError && (
            <ErrorAlert title="Unable to assign audit" message={assignError} />
          )}

          <FormField id="assign-outlet-filter" label="Filter active outlets">
            <input
              id="assign-outlet-filter"
              type="search"
              value={selectorSearch}
              onChange={(e) => setSelectorSearch(e.target.value)}
              placeholder="Filter outlet by code, name, or city..."
              disabled={assigning}
              className={INPUT_BASE_CLASS}
            />
          </FormField>

          <FormField id="assign-outlet" label="Active outlet" required>
            <select
              id="assign-outlet"
              value={selectedOutletId}
              onChange={(e) => {
                setSelectedOutletId(e.target.value);
                setSelectedAuditorId("");
              }}
              disabled={assigning}
              className={INPUT_BASE_CLASS}
            >
              <option value="">Select outlet...</option>
              {filteredActiveOutlets.map((o) => (
                <option key={o.outlet_id} value={o.outlet_id}>
                  {o.code} — {o.name}
                  {o.assigned_dealer_name
                    ? ` (Dealer: ${o.assigned_dealer_name})`
                    : ""}
                </option>
              ))}
            </select>
          </FormField>

          <FormField
            id="assign-checklist"
            label="Published checklist version"
            required
          >
            <select
              id="assign-checklist"
              value={selectedChecklistKey}
              onChange={(e) => setSelectedChecklistKey(e.target.value)}
              disabled={assigning}
              className={INPUT_BASE_CLASS}
            >
              <option value="">Select published version...</option>
              {publishedVersions.map((pv) => (
                <option key={pv.key} value={pv.key}>
                  {pv.label}
                </option>
              ))}
            </select>
          </FormField>

          <FormField
            id="assign-auditor"
            label="Active auditor"
            required
            helper="Cannot be the outlet's assigned dealer."
          >
            <select
              id="assign-auditor"
              value={selectedAuditorId}
              onChange={(e) => setSelectedAuditorId(e.target.value)}
              disabled={assigning}
              className={INPUT_BASE_CLASS}
            >
              <option value="">Select auditor...</option>
              {eligibleAuditors.map((a) => (
                <option key={a.user_id} value={a.user_id}>
                  {a.full_name} ({a.email})
                </option>
              ))}
            </select>
          </FormField>

          <FormField
            id="assign-due"
            label="Due date & time — IST (Asia/Kolkata)"
            required
            helper="Must be in the future; converted to UTC when submitted."
          >
            <input
              id="assign-due"
              type="datetime-local"
              value={dueIstInput}
              onChange={(e) => setDueIstInput(e.target.value)}
              disabled={assigning}
              className={INPUT_BASE_CLASS}
            />
          </FormField>

          <FormField
            id="assign-lifecycle"
            label="Workflow Lifecycle Version"
            helper="Use v3 for Batch 3 multi-batch capture, scoring baseline, and corrective tasks."
          >
            <select
              id="assign-lifecycle"
              value={lifecycleVersion}
              onChange={(e) => setLifecycleVersion(e.target.value === "v2" ? "v2" : "v3")}
              disabled={assigning}
              className={INPUT_BASE_CLASS}
            >
              <option value="v3">v3 — Dealership Lifecycle & Corrections</option>
              <option value="v2">v2 — Legacy Batch 2 Review</option>
            </select>
          </FormField>
        </div>
      </ConfirmDialog>
    </AppShell>
  );
}

export default function AdminAuditsPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-6xl px-4 py-10">
          <WorkspaceSkeleton label="Loading audits workspace" />
        </main>
      }
    >
      <AdminAuditsContent />
    </Suspense>
  );
}
