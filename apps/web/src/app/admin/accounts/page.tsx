"use client";

import { useCallback, useEffect, useId, useState } from "react";
import {
  Check,
  Copy,
  Key,
  MagnifyingGlass,
  Plus,
  Prohibit,
  UserCheck,
  Users,
  X,
} from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DataTable, type DataTableColumn } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  AccountStatusBadge,
  RoleBadge,
} from "@/components/ui/StatusBadge";
import {
  createAdminAccount,
  listAdminAccounts,
  listAdminOutlets,
  reissueAccountActivation,
  setAdminAccountEnabled,
  updateAdminAccount,
} from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import {
  ACCOUNT_ROLES,
  ACCOUNT_STATUSES,
  type AccountRole,
  type AccountStatus,
  type AuthAccount,
  type OutletDto,
  type PaginatedResponse,
} from "@/lib/contracts-b2";
import { formatIstDateTime } from "@/lib/datetime";

export default function AdminAccountsPage() {
  const { ready, account: currentAdmin } = useRoleGuard(["ADMIN"]);

  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [roleFilter, setRoleFilter] = useState<AccountRole | "">("");
  const [statusFilter, setStatusFilter] = useState<AccountStatus | "">("");

  const [data, setData] = useState<PaginatedResponse<AuthAccount> | null>(null);
  const [outlets, setOutlets] = useState<OutletDto[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<{
    message: string;
    detail?: string | null;
    requestId?: string | null;
  } | null>(null);

  // Provision modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [newName, setNewName] = useState("");
  const [newRole, setNewRole] = useState<AccountRole>("DEALER");
  const [newOutletId, setNewOutletId] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  // One-time activation link state (cleared from memory on dismiss)
  const [oneTimeActivation, setOneTimeActivation] = useState<{
    email: string;
    url: string;
  } | null>(null);
  const [copiedActivation, setCopiedActivation] = useState(false);

  // Detail/edit drawer
  const [selectedAccount, setSelectedAccount] = useState<AuthAccount | null>(null);
  const [editName, setEditName] = useState("");
  const [editOutletId, setEditOutletId] = useState("");
  const [editError, setEditError] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);

  // Enable/disable confirm dialog
  const [toggleTarget, setToggleTarget] = useState<{
    account: AuthAccount;
    action: "enable" | "disable";
  } | null>(null);
  const [toggleBusy, setToggleBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const searchId = useId();
  const roleFilterId = useId();
  const statusFilterId = useId();
  const emailFieldId = useId();
  const nameFieldId = useId();
  const roleFieldId = useId();
  const outletFieldId = useId();

  const loadAccounts = useCallback(async () => {
    setLoading(true);
    setError(null);
    const res = await listAdminAccounts({
      page,
      page_size: 15,
      search: search.trim() || undefined,
      role: roleFilter,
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
  }, [page, roleFilter, search, statusFilter]);

  const loadOutlets = useCallback(async () => {
    const res = await listAdminOutlets({
      page: 1,
      page_size: 100,
      status: "active",
    });
    if (res.kind === "ok") {
      setOutlets(res.payload.items);
    }
  }, []);

  useEffect(() => {
    if (ready) {
      void loadAccounts();
      void loadOutlets();
    }
  }, [loadAccounts, loadOutlets, ready]);

  const handleRoleChange = (nextRole: AccountRole) => {
    setNewRole(nextRole);
    if (nextRole !== "DEALER") {
      // Clear stale outlet selection immediately when switching away from DEALER.
      setNewOutletId("");
    }
  };

  const handleCreateAccount = async () => {
    if (creating) {
      return;
    }
    const trimmedEmail = newEmail.trim().toLowerCase();
    const trimmedName = newName.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setCreateError("Enter a valid email address.");
      return;
    }
    if (!trimmedName) {
      setCreateError("Enter the user's full name.");
      return;
    }

    setCreating(true);
    setCreateError(null);

    const res = await createAdminAccount({
      email: trimmedEmail,
      full_name: trimmedName,
      role: newRole,
      outlet_id: newRole === "DEALER" && newOutletId ? newOutletId : null,
    });
    setCreating(false);

    if (res.kind === "ok") {
      setCreateOpen(false);
      setNewEmail("");
      setNewName("");
      setNewRole("DEALER");
      setNewOutletId("");
      setCopiedActivation(false);
      setOneTimeActivation({
        email: res.payload.account.email,
        url: res.payload.activation_url,
      });
      void loadAccounts();
      return;
    }

    if (res.kind === "http_error" && res.code === "DUPLICATE_EMAIL") {
      setCreateError(
        `An account with email ${trimmedEmail} already exists (DUPLICATE_EMAIL).`,
      );
      return;
    }
    setCreateError(res.message);
  };

  const handleCopyActivation = async () => {
    if (!oneTimeActivation) {
      return;
    }
    try {
      await navigator.clipboard.writeText(oneTimeActivation.url);
      setCopiedActivation(true);
    } catch {
      setCopiedActivation(false);
    }
  };

  const handleReissueActivation = async (target: AuthAccount) => {
    setActionError(null);
    const res = await reissueAccountActivation(target.user_id);
    if (res.kind === "ok") {
      setCopiedActivation(false);
      setOneTimeActivation({
        email: target.email,
        url: res.payload.activation_url,
      });
      return;
    }
    setActionError(res.message);
  };

  const handleToggleAccess = async () => {
    if (!toggleTarget || toggleBusy) {
      return;
    }
    setToggleBusy(true);
    setActionError(null);
    const res = await setAdminAccountEnabled(
      toggleTarget.account.user_id,
      toggleTarget.action,
    );
    setToggleBusy(false);

    if (res.kind === "ok") {
      setToggleTarget(null);
      if (selectedAccount?.user_id === res.payload.user_id) {
        setSelectedAccount(res.payload);
      }
      void loadAccounts();
      return;
    }
    setActionError(res.message);
    setToggleTarget(null);
  };

  const openInspector = (acct: AuthAccount) => {
    setSelectedAccount(acct);
    setEditName(acct.full_name);
    setEditOutletId(acct.role === "DEALER" ? acct.outlet_id ?? "" : "");
    setEditError(null);
  };

  const handleSaveEdit = async () => {
    if (!selectedAccount || savingEdit) {
      return;
    }
    if (!editName.trim()) {
      setEditError("Full name is required.");
      return;
    }
    setSavingEdit(true);
    setEditError(null);
    const res = await updateAdminAccount(selectedAccount.user_id, {
      full_name: editName.trim(),
      outlet_id:
        selectedAccount.role === "DEALER" ? editOutletId || null : undefined,
    });
    setSavingEdit(false);

    if (res.kind === "ok") {
      setSelectedAccount(res.payload);
      void loadAccounts();
      return;
    }
    setEditError(res.message);
  };

  if (!ready || !currentAdmin) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying administrator session" />
      </main>
    );
  }

  const columns: DataTableColumn<AuthAccount>[] = [
    {
      key: "name",
      header: "User",
      render: (row) => (
        <div className="min-w-[180px]">
          <p className="font-semibold text-slate-900">{row.full_name}</p>
          <p className="text-xs text-slate-600">{row.email}</p>
        </div>
      ),
    },
    {
      key: "role",
      header: "Role",
      render: (row) => <RoleBadge role={row.role} />,
    },
    {
      key: "status",
      header: "Status",
      render: (row) => <AccountStatusBadge status={row.status} />,
    },
    {
      key: "outlet",
      header: "Outlet",
      render: (row) =>
        row.role === "DEALER" ? (
          <span className="text-xs text-slate-700">
            {row.outlet_name ?? row.outlet_id ?? "Unassigned"}
          </span>
        ) : (
          <span className="text-xs text-slate-400">—</span>
        ),
    },
    {
      key: "actions",
      header: "Actions",
      className: "text-right",
      render: (row) => (
        <div className="flex flex-wrap justify-end gap-1.5">
          <button
            type="button"
            onClick={() => openInspector(row)}
            className="inline-flex min-h-[34px] items-center rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Inspect
          </button>
          {row.status === "pending_activation" && (
            <button
              type="button"
              onClick={() => void handleReissueActivation(row)}
              className="inline-flex min-h-[34px] items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <Key size={13} weight="bold" aria-hidden="true" />
              <span>Reissue link</span>
            </button>
          )}
          {row.user_id !== currentAdmin.user_id &&
            (row.status === "disabled" ? (
              <button
                type="button"
                onClick={() =>
                  setToggleTarget({ account: row, action: "enable" })
                }
                className="inline-flex min-h-[34px] items-center gap-1 rounded-md border border-emerald-300 bg-white px-2.5 py-1 text-xs font-medium text-emerald-800 hover:bg-emerald-50"
              >
                <UserCheck size={13} weight="bold" aria-hidden="true" />
                <span>Enable</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={() =>
                  setToggleTarget({ account: row, action: "disable" })
                }
                className="inline-flex min-h-[34px] items-center gap-1 rounded-md border border-rose-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-800 hover:bg-rose-50"
              >
                <Prohibit size={13} weight="bold" aria-hidden="true" />
                <span>Disable</span>
              </button>
            ))}
        </div>
      ),
    },
  ];

  return (
    <AppShell
      title="Accounts"
      subtitle="Provision admin, auditor, and dealer accounts, issue single-use activation links, and manage access."
      breadcrumbs={[
        { label: "Overview", href: "/admin" },
        { label: "Accounts" },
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
          <span>Provision Account</span>
        </button>
      }
    >
      {oneTimeActivation && (
        <section
          role="region"
          aria-label="One-time activation link"
          className="space-y-3 rounded-lg border border-amber-300 bg-amber-50/80 p-4 shadow-xs"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <h2 className="text-sm font-semibold text-slate-900">
                One-time activation link for {oneTimeActivation.email}
              </h2>
              <p className="text-xs text-slate-700">
                Share this link securely with the user. It is shown once and
                will not remain visible after you dismiss this notice.
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setOneTimeActivation(null);
                setCopiedActivation(false);
              }}
              aria-label="Dismiss activation link"
              className="inline-flex min-h-[34px] items-center gap-1 rounded-md border border-amber-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-amber-100"
            >
              <X size={14} weight="bold" aria-hidden="true" />
              <span>Dismiss</span>
            </button>
          </div>

          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <input
              type="text"
              readOnly
              aria-label="One-time activation URL"
              value={oneTimeActivation.url}
              onFocus={(e) => e.currentTarget.select()}
              className={`${INPUT_BASE_CLASS} font-mono text-xs`}
            />
            <button
              type="button"
              onClick={() => void handleCopyActivation()}
              className="inline-flex min-h-[42px] shrink-0 items-center justify-center gap-1.5 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              {copiedActivation ? (
                <Check size={16} weight="bold" aria-hidden="true" />
              ) : (
                <Copy size={16} weight="bold" aria-hidden="true" />
              )}
              <span>{copiedActivation ? "Copied" : "Copy link"}</span>
            </button>
          </div>
        </section>
      )}

      {actionError && (
        <ErrorAlert
          title="Account action failed"
          message={actionError}
          onRetry={() => setActionError(null)}
          retryLabel="Dismiss"
        />
      )}

      {/* Filter toolbar */}
      <section
        aria-label="Filter accounts"
        className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:grid-cols-12"
      >
        <div className="sm:col-span-6">
          <FormField id={searchId} label="Search name or email">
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
                placeholder="Search by email or full name..."
                className={`${INPUT_BASE_CLASS} pl-9`}
              />
            </div>
          </FormField>
        </div>

        <div className="sm:col-span-3">
          <FormField id={roleFilterId} label="Role">
            <select
              id={roleFilterId}
              value={roleFilter}
              onChange={(e) => {
                setRoleFilter(e.target.value as AccountRole | "");
                setPage(1);
              }}
              className={INPUT_BASE_CLASS}
            >
              <option value="">All roles</option>
              {ACCOUNT_ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </FormField>
        </div>

        <div className="sm:col-span-3">
          <FormField id={statusFilterId} label="Account status">
            <select
              id={statusFilterId}
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as AccountStatus | "");
                setPage(1);
              }}
              className={INPUT_BASE_CLASS}
            >
              <option value="">All statuses</option>
              {ACCOUNT_STATUSES.map((st) => (
                <option key={st} value={st}>
                  {st.replace(/_/g, " ")}
                </option>
              ))}
            </select>
          </FormField>
        </div>
      </section>

      {loading && <TableSkeleton rows={5} label="Loading accounts" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load accounts"
          message={error.message}
          detail={error.detail}
          requestId={error.requestId}
          onRetry={() => void loadAccounts()}
        />
      )}

      {!loading && !error && data && data.items.length === 0 && (
        <EmptyState
          title="No matching accounts"
          description="Adjust your search or filters, or provision a new administrator, auditor, or dealer account."
          icon={<Users size={22} weight="bold" aria-hidden="true" />}
          action={
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              <Plus size={16} weight="bold" aria-hidden="true" />
              <span>Provision Account</span>
            </button>
          }
        />
      )}

      {!loading && !error && data && data.items.length > 0 && (
        <DataTable
          rows={data.items}
          columns={columns}
          rowKey={(row) => row.user_id}
          caption="Provisioned user accounts"
          page={data.page}
          totalPages={data.total_pages}
          totalItems={data.total}
          onPageChange={setPage}
        />
      )}

      {/* Account detail / edit drawer */}
      {selectedAccount && (
        <section
          aria-label="Account details"
          className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
        >
          <div className="flex items-start justify-between gap-3 border-b border-slate-200 pb-3">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold text-slate-900">
                  {selectedAccount.full_name}
                </h2>
                <RoleBadge role={selectedAccount.role} />
                <AccountStatusBadge status={selectedAccount.status} />
              </div>
              <p className="font-mono text-xs text-slate-500">
                {selectedAccount.user_id} · {selectedAccount.email}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setSelectedAccount(null)}
              aria-label="Close account details"
              className="inline-flex h-9 w-9 items-center justify-center rounded-md text-slate-500 hover:bg-slate-100"
            >
              <X size={18} weight="bold" aria-hidden="true" />
            </button>
          </div>

          <dl className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
            <div>
              <dt className="font-medium text-slate-500">Created</dt>
              <dd className="mt-0.5 text-slate-800">
                {formatIstDateTime(selectedAccount.created_at)}
              </dd>
            </div>
            <div>
              <dt className="font-medium text-slate-500">Last Updated</dt>
              <dd className="mt-0.5 text-slate-800">
                {formatIstDateTime(selectedAccount.updated_at)}
              </dd>
            </div>
            <div>
              <dt className="font-medium text-slate-500">Disabled At</dt>
              <dd className="mt-0.5 text-slate-800">
                {selectedAccount.disabled_at
                  ? formatIstDateTime(selectedAccount.disabled_at)
                  : "Active / Not disabled"}
              </dd>
            </div>
          </dl>

          {editError && (
            <ErrorAlert title="Update failed" message={editError} />
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <FormField id="edit-account-name" label="Full name" required>
              <input
                id="edit-account-name"
                type="text"
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                disabled={savingEdit}
                className={INPUT_BASE_CLASS}
              />
            </FormField>

            {selectedAccount.role === "DEALER" && (
              <FormField id="edit-account-outlet" label="Assigned outlet">
                <select
                  id="edit-account-outlet"
                  value={editOutletId}
                  onChange={(e) => setEditOutletId(e.target.value)}
                  disabled={savingEdit}
                  className={INPUT_BASE_CLASS}
                >
                  <option value="">Unassigned</option>
                  {outlets.map((o) => (
                    <option key={o.outlet_id} value={o.outlet_id}>
                      {o.code} — {o.name}
                    </option>
                  ))}
                </select>
              </FormField>
            )}
          </div>

          <div className="flex justify-end gap-2">
            <button
              type="button"
              disabled={savingEdit}
              onClick={() => void handleSaveEdit()}
              className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-60"
            >
              {savingEdit ? "Saving..." : "Save Changes"}
            </button>
          </div>
        </section>
      )}

      {/* Provision Account Dialog */}
      <ConfirmDialog
        open={createOpen}
        title="Provision new account"
        description="Accounts are created in pending activation status with a single-use activation link."
        confirmLabel="Create & Issue Link"
        busy={creating}
        onConfirm={() => void handleCreateAccount()}
        onCancel={() => {
          if (!creating) {
            setCreateOpen(false);
          }
        }}
      >
        <div className="space-y-3">
          {createError && (
            <ErrorAlert title="Unable to provision account" message={createError} />
          )}
          <FormField id={emailFieldId} label="Email address" required>
            <input
              id={emailFieldId}
              type="email"
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              placeholder="dealer@outlet.example"
              disabled={creating}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <FormField id={nameFieldId} label="Full name" required>
            <input
              id={nameFieldId}
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Asha Mehta"
              disabled={creating}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <FormField id={roleFieldId} label="Role" required>
            <select
              id={roleFieldId}
              value={newRole}
              onChange={(e) => handleRoleChange(e.target.value as AccountRole)}
              disabled={creating}
              className={INPUT_BASE_CLASS}
            >
              {ACCOUNT_ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </FormField>
          {newRole === "DEALER" && (
            <FormField
              id={outletFieldId}
              label="Assigned outlet (optional)"
              helper="Only active outlets can be linked to dealer accounts."
            >
              <select
                id={outletFieldId}
                value={newOutletId}
                onChange={(e) => setNewOutletId(e.target.value)}
                disabled={creating}
                className={INPUT_BASE_CLASS}
              >
                <option value="">Assign later</option>
                {outlets.map((o) => (
                  <option key={o.outlet_id} value={o.outlet_id}>
                    {o.code} — {o.name}
                  </option>
                ))}
              </select>
            </FormField>
          )}
        </div>
      </ConfirmDialog>

      {/* Enable / Disable confirmation */}
      <ConfirmDialog
        open={toggleTarget !== null}
        title={
          toggleTarget?.action === "disable"
            ? "Disable user account?"
            : "Enable user account?"
        }
        description={
          toggleTarget?.action === "disable"
            ? `Disabling ${toggleTarget.account.full_name} (${toggleTarget.account.email}) immediately revokes active sessions and blocks sign-in.`
            : `Re-enabling ${toggleTarget?.account.full_name ?? ""} allows them to sign in again.`
        }
        confirmLabel={
          toggleTarget?.action === "disable" ? "Disable Account" : "Enable Account"
        }
        tone={toggleTarget?.action === "disable" ? "danger" : "primary"}
        busy={toggleBusy}
        onConfirm={() => void handleToggleAccess()}
        onCancel={() => {
          if (!toggleBusy) {
            setToggleTarget(null);
          }
        }}
      />
    </AppShell>
  );
}
