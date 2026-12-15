"use client";

import { useCallback, useEffect, useId, useState } from "react";
import Link from "next/link";
import { MagnifyingGlass, Plus, Storefront } from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { OutletStatusBadge } from "@/components/ui/StatusBadge";
import {
  createAdminOutlet,
  listAdminAccounts,
  listAdminOutlets,
} from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type {
  AuthAccount,
  OutletDto,
  OutletStatus,
  PaginatedResponse,
} from "@/lib/contracts-b2";

export default function AdminOutletsPage() {
  const { ready, account } = useRoleGuard(["ADMIN"]);

  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<OutletStatus | "">("");

  const [data, setData] = useState<PaginatedResponse<OutletDto> | null>(null);
  const [dealers, setDealers] = useState<AuthAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<{
    message: string;
    detail?: string | null;
    requestId?: string | null;
  } | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [city, setCity] = useState("");
  const [region, setRegion] = useState("");
  const [dealerUserId, setDealerUserId] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const searchId = useId();
  const statusId = useId();

  const loadOutlets = useCallback(async () => {
    setLoading(true);
    setError(null);
    const res = await listAdminOutlets({
      page,
      page_size: 15,
      search: search.trim() || undefined,
      status: statusFilter,
    });
    setLoading(false);
    if (res.kind === "ok") {
      setData(res.payload);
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
  }, [page, search, statusFilter]);

  const loadDealers = useCallback(async () => {
    const res = await listAdminAccounts({
      page: 1,
      page_size: 100,
      role: "DEALER",
    });
    if (res.kind === "ok") {
      setDealers(res.payload.items.filter((d) => d.status !== "disabled"));
    }
  }, []);

  useEffect(() => {
    if (ready) {
      void loadOutlets();
      void loadDealers();
    }
  }, [loadDealers, loadOutlets, ready]);

  const handleCreateOutlet = async () => {
    if (creating) {
      return;
    }
    const normalizedCode = code.trim().toUpperCase();
    if (!normalizedCode || !name.trim()) {
      setCreateError("Outlet code and outlet name are required.");
      return;
    }

    setCreating(true);
    setCreateError(null);

    const res = await createAdminOutlet({
      code: normalizedCode,
      name: name.trim(),
      city: city.trim() || null,
      region: region.trim() || null,
      assigned_dealer_user_id: dealerUserId || null,
    });
    setCreating(false);

    if (res.kind === "ok") {
      setCreateOpen(false);
      setCode("");
      setName("");
      setCity("");
      setRegion("");
      setDealerUserId("");
      void loadOutlets();
      return;
    }

    if (res.kind === "http_error" && res.code === "DUPLICATE_OUTLET_CODE") {
      setCreateError(
        `Outlet code ${normalizedCode} already exists (DUPLICATE_OUTLET_CODE).`,
      );
      return;
    }
    setCreateError(res.message);
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying administrator session" />
      </main>
    );
  }

  const columns: DataTableColumn<OutletDto>[] = [
    {
      key: "code",
      header: "Code",
      render: (row) => (
        <Link
          href={`/admin/outlets/${encodeURIComponent(row.outlet_id)}`}
          className="font-mono text-xs font-semibold text-blue-700 hover:underline"
        >
          {row.code}
        </Link>
      ),
    },
    {
      key: "name",
      header: "Outlet",
      render: (row) => (
        <div className="min-w-[180px]">
          <Link
            href={`/admin/outlets/${encodeURIComponent(row.outlet_id)}`}
            className="font-semibold text-slate-900 hover:text-blue-700"
          >
            {row.name}
          </Link>
          <p className="text-xs text-slate-600">
            {[row.city, row.region].filter(Boolean).join(" · ") || "No location"}
          </p>
        </div>
      ),
    },
    {
      key: "dealer",
      header: "Assigned Dealer",
      render: (row) =>
        row.assigned_dealer_name || row.assigned_dealer_user_id ? (
          <div className="text-xs">
            <p className="font-medium text-slate-800">
              {row.assigned_dealer_name ?? row.assigned_dealer_user_id}
            </p>
            {row.assigned_dealer_email && (
              <p className="text-slate-500">{row.assigned_dealer_email}</p>
            )}
          </div>
        ) : (
          <span className="text-xs text-slate-500">Unassigned</span>
        ),
    },
    {
      key: "status",
      header: "Status",
      render: (row) => <OutletStatusBadge status={row.status} />,
    },
    {
      key: "actions",
      header: "Manage",
      className: "text-right",
      render: (row) => (
        <Link
          href={`/admin/outlets/${encodeURIComponent(row.outlet_id)}`}
          className="inline-flex min-h-[34px] items-center rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          View / Edit
        </Link>
      ),
    },
  ];

  return (
    <AppShell
      title="Outlets"
      subtitle="Manage retail outlets, dealer assignments, and outlet archival."
      breadcrumbs={[
        { label: "Overview", href: "/admin" },
        { label: "Outlets" },
      ]}
      actions={
        <button
          type="button"
          onClick={() => {
            setCreateError(null);
            setCreateOpen(true);
          }}
          className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
        >
          <Plus size={16} weight="bold" aria-hidden="true" />
          <span>New Outlet</span>
        </button>
      }
    >
      <section
        aria-label="Filter outlets"
        className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:grid-cols-12"
      >
        <div className="sm:col-span-8">
          <FormField id={searchId} label="Search code, name, city, region, or dealer">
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
                placeholder="Search outlets..."
                className={`${INPUT_BASE_CLASS} pl-9`}
              />
            </div>
          </FormField>
        </div>

        <div className="sm:col-span-4">
          <FormField id={statusId} label="Status">
            <select
              id={statusId}
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as OutletStatus | "");
                setPage(1);
              }}
              className={INPUT_BASE_CLASS}
            >
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="archived">Archived</option>
            </select>
          </FormField>
        </div>
      </section>

      {loading && <TableSkeleton rows={5} label="Loading outlets" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load outlets"
          message={error.message}
          detail={error.detail}
          requestId={error.requestId}
          onRetry={() => void loadOutlets()}
        />
      )}

      {!loading && !error && data && data.items.length === 0 && (
        <EmptyState
          title="No outlets found"
          description="Create your first electronics outlet to begin assigning checklists and audits."
          icon={<Storefront size={22} weight="bold" aria-hidden="true" />}
          action={
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              <Plus size={16} weight="bold" aria-hidden="true" />
              <span>Create Outlet</span>
            </button>
          }
        />
      )}

      {!loading && !error && data && data.items.length > 0 && (
        <DataTable
          rows={data.items}
          columns={columns}
          rowKey={(row) => row.outlet_id}
          caption="Retail outlets"
          page={data.page}
          totalPages={data.total_pages}
          totalItems={data.total}
          onPageChange={setPage}
        />
      )}

      <ConfirmDialog
        open={createOpen}
        title="Create electronics outlet"
        description="Outlet codes are normalized uppercase and must be unique."
        confirmLabel="Create Outlet"
        busy={creating}
        onConfirm={() => void handleCreateOutlet()}
        onCancel={() => {
          if (!creating) {
            setCreateOpen(false);
          }
        }}
      >
        <div className="space-y-3">
          {createError && (
            <ErrorAlert title="Unable to create outlet" message={createError} />
          )}
          <FormField
            id="outlet-code"
            label="Outlet code"
            required
            helper="Automatically normalized uppercase (e.g. VOL-S17)."
          >
            <input
              id="outlet-code"
              type="text"
              value={code}
              onChange={(e) => setCode(e.target.value.toUpperCase())}
              placeholder="VOL-S17"
              disabled={creating}
              className={`${INPUT_BASE_CLASS} font-mono uppercase`}
            />
          </FormField>
          <FormField id="outlet-name" label="Outlet name" required>
            <input
              id="outlet-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Voltra Electronics - Sector 17 Flagship"
              disabled={creating}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <FormField id="outlet-city" label="City">
              <input
                id="outlet-city"
                type="text"
                value={city}
                onChange={(e) => setCity(e.target.value)}
                placeholder="Chandigarh"
                disabled={creating}
                className={INPUT_BASE_CLASS}
              />
            </FormField>
            <FormField id="outlet-region" label="Region">
              <input
                id="outlet-region"
                type="text"
                value={region}
                onChange={(e) => setRegion(e.target.value)}
                placeholder="North"
                disabled={creating}
                className={INPUT_BASE_CLASS}
              />
            </FormField>
          </div>
          <FormField id="outlet-dealer" label="Assigned dealer (optional)">
            <select
              id="outlet-dealer"
              value={dealerUserId}
              onChange={(e) => setDealerUserId(e.target.value)}
              disabled={creating}
              className={INPUT_BASE_CLASS}
            >
              <option value="">Assign later</option>
              {dealers.map((d) => (
                <option key={d.user_id} value={d.user_id}>
                  {d.full_name} ({d.email})
                </option>
              ))}
            </select>
          </FormField>
        </div>
      </ConfirmDialog>
    </AppShell>
  );
}
